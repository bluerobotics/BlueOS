import asyncio
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from functools import partial
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from calibration.ardupilot.calibrator import ArduPilotCalibrator
from calibration.typedefs import (
    FINISHED,
    CalibrationKind,
    Calibrator,
    Command,
    ConfirmPosition,
    Reason,
    ReasonCode,
    StartCalibration,
)
from commonwealth.jobs.job import (
    Cancel,
    Deadline,
    Done,
    Effect,
    Failure,
    IoFailed,
    IoRequest,
    JobKind,
    PerformIo,
    Publish,
    Refused,
    TimedOut,
)
from loguru import logger


# IO requests and what the autopilot link delivers, run by clients/mavlink.py
@dataclass(frozen=True)
class Send(IoRequest):
    command: Command
    system_id: int


@dataclass(frozen=True)
class Heard:
    message: Dict[str, Any]
    system_id: int


CALIBRATORS: Dict[str, Calibrator] = {"MAV_AUTOPILOT_ARDUPILOTMEGA": ArduPilotCalibrator()}
# The link opens per job kind, not per calibrator, so it subscribes to what any calibrator reads
LINK_MESSAGES = tuple(dict.fromkeys(name for calibrator in CALIBRATORS.values() for name in calibrator.messages))

# Opens the autopilot link subscribed to the given messages, delivering them to the job
OpenLink = Callable[[Tuple[str, ...], Callable[[Any], None]], AbstractAsyncContextManager[PerformIo]]

FAILURE_REASONS = {
    Failure.STOPPED: ReasonCode.SERVICE_STOPPED,
    Failure.UNREACHABLE: ReasonCode.UNREACHABLE,
    Failure.INTERNAL_ERROR: ReasonCode.INTERNAL_ERROR,
}


def state_topic(kind: CalibrationKind) -> str:
    return f"calibration/{kind.value}"


class CalibrationJob:
    def __init__(self, job_id: str, request: StartCalibration, calibrator: Calibrator, system_id: int) -> None:
        self.job_id = job_id
        self.calibrator = calibrator
        self.system_id = system_id
        self.kind = request.calibration
        self.state, self.commands = calibrator.start(request)

    def start(self) -> List[Effect]:
        commands, self.commands = self.commands, []
        return self.effects(self.state, commands, rearm=True)

    def handle(self, event: Any) -> List[Effect]:
        state = self.state

        if state.status in FINISHED:
            return []

        commands: List[Command] = []
        match event:
            case Heard(message, system_id) if system_id == self.system_id:
                return self.effects(*self.calibrator.on_message(state, message))
            # The link hears every vehicle, and only the one read at the start is this job's
            case Heard():
                return []
            case ConfirmPosition():
                state, commands = self.calibrator.confirm(state)
            case Cancel():
                state, commands = self.calibrator.cancel(state)
            case TimedOut():
                state = self.calibrator.abandon(state, Reason(code=ReasonCode.TIMED_OUT))
            case IoFailed(error=error):
                state = self.calibrator.abandon(
                    state, Reason(code=ReasonCode.UNREACHABLE, params={"detail": str(error)})
                )
        return self.effects(state, commands)

    def failed(self, failure: Failure, detail: str) -> List[Publish]:
        reason = Reason(code=FAILURE_REASONS[failure], params={"detail": detail} if detail else {})
        return [self.publish(self.calibrator.abandon(self.state, reason))]

    def publish(self, state: Any) -> Publish:
        return Publish(self.calibrator.snapshot(self.job_id, self.kind, state), topic=state_topic(self.kind))

    # The timeout restarts on start and on any state change, so it only fires once the calibration stops moving.
    # Unrelated traffic on the vehicle doesn't count, or it would keep a lost command waiting forever
    def effects(self, state: Any, commands: List[Command], rearm: bool = False) -> List[Effect]:
        changed = state != self.state
        self.state = state
        effects: List[Effect] = [Send(command, self.system_id) for command in commands]
        effects.append(self.publish(state))

        if state.status in FINISHED:
            effects.append(Done())
        elif rearm or changed:
            effects.append(Deadline(self.calibrator.timeout(self.kind, state)))

        return effects


def calibrate(
    open_link: OpenLink,
    read_vehicle: Callable[[], Awaitable[Tuple[int, bool, Optional[str]]]],
    vehicle_lock: asyncio.Lock,
) -> JobKind[StartCalibration]:
    # The vehicle is read once, before the job exists, so its system and board can't change under a running calibration
    async def create(job_id: str, request: StartCalibration) -> CalibrationJob:
        try:
            system_id, armed, autopilot = await read_vehicle()
        except Exception as error:
            logger.warning(f"Could not read the vehicle's state: {error!r}")
            raise Refused("vehicle_unreadable", {"detail": str(error)}) from error

        if armed:
            raise Refused("armed")

        calibrator = CALIBRATORS.get(autopilot or "")
        if calibrator is None:
            raise Refused("unsupported_autopilot", {"autopilot": autopilot or ""})

        return CalibrationJob(job_id, request, calibrator, system_id)

    return JobKind(
        name="Calibrate",
        create=create,
        open_io=partial(open_link, LINK_MESSAGES),
        topics=[state_topic(kind) for kind in CalibrationKind],
        lock=vehicle_lock,
    )
