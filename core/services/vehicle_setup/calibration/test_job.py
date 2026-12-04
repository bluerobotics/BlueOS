"""The pure parts with plain values, then calibration jobs run by the kernel with a stub autopilot link.

The stubs can't verify mavlink-server's real zenoh topics (what they carry when the autopilot reboots or zenohd
restarts), the armed check and system id lookup, or how ArduPilot answers; that needs a SITL or vehicle check.
"""

import asyncio
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Tuple, Union

import pytest
from calibration.ardupilot.calibrator import ArduPilotCalibrator
from calibration.job import CalibrationJob, Heard, Send, calibrate
from calibration.typedefs import (
    CalibrationKind,
    CalibrationStatus,
    ConfirmPosition,
    PoseKey,
    StartCalibration,
)
from commonwealth.jobs.job import Cancel, Deadline, PerformIo, Refused, TimedOut
from commonwealth.jobs.kernel import Kernel, UnknownJob
from pydantic import ValidationError

CALIBRATOR = ArduPilotCalibrator()
SYSTEM_ID = 1


def ack(command: str, result: str) -> Dict[str, Any]:
    return {"type": "COMMAND_ACK", "command": {"type": command}, "result": {"type": result}}


def vehicle_pos(param1: float) -> Dict[str, Any]:
    return {"type": "COMMAND_LONG", "command": {"type": "MAV_CMD_ACCELCAL_VEHICLE_POS"}, "param1": param1}


@pytest.mark.parametrize(
    "body",
    [
        {"calibration": "compass"},
        {"calibration": "compass", "compass_mask": 0},
        {"calibration": "large_vehicle_compass", "compass_mask": 1, "latitude": -27.6},
        {"calibration": "large_vehicle_compass", "compass_mask": 1, "latitude": 91, "longitude": 0},
    ],
)
def test_bad_start_requests(body: Dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        StartCalibration(**body)


def test_a_finished_job_ignores_late_events() -> None:
    job = CalibrationJob("1", StartCalibration(calibration=CalibrationKind.GYROSCOPE), CALIBRATOR, SYSTEM_ID)
    job.handle(Heard(ack("MAV_CMD_PREFLIGHT_CALIBRATION", "MAV_RESULT_ACCEPTED"), SYSTEM_ID))
    assert job.state.status == CalibrationStatus.DONE
    late = [Heard(ack("MAV_CMD_PREFLIGHT_CALIBRATION", "MAV_RESULT_FAILED"), SYSTEM_ID), Cancel(job_id="1"), TimedOut()]
    assert [job.handle(event) for event in late] == [[], [], []]
    assert job.state.status == CalibrationStatus.DONE


def test_the_job_follows_only_the_vehicle_it_read() -> None:
    job = CalibrationJob("1", StartCalibration(calibration=CalibrationKind.GYROSCOPE), CALIBRATOR, SYSTEM_ID)
    assert [effect.system_id for effect in job.start() if isinstance(effect, Send)] == [SYSTEM_ID]
    assert job.handle(Heard(ack("MAV_CMD_PREFLIGHT_CALIBRATION", "MAV_RESULT_ACCEPTED"), 2)) == []
    assert job.state.status == CalibrationStatus.RUNNING


def test_the_timeout_follows_the_state() -> None:
    job = CalibrationJob("1", StartCalibration(calibration=CalibrationKind.ACCELEROMETER), CALIBRATOR, SYSTEM_ID)
    assert Deadline(30.0) in job.start()
    ignored = job.handle(Heard(ack("MAV_CMD_DO_START_MAG_CAL", "MAV_RESULT_ACCEPTED"), SYSTEM_ID))
    assert not any(isinstance(effect, Deadline) for effect in ignored)
    assert Deadline(30.0) in job.handle(Heard(ack("MAV_CMD_PREFLIGHT_CALIBRATION", "MAV_RESULT_ACCEPTED"), SYSTEM_ID))
    assert Deadline(600.0) in job.handle(Heard(vehicle_pos(1.0), SYSTEM_ID))
    assert Deadline(30.0) in job.handle(ConfirmPosition(job_id="1"))
    job.handle(Heard(vehicle_pos(2.0), SYSTEM_ID))
    job.handle(TimedOut())
    assert (job.state.status, job.state.reboot_required) == (CalibrationStatus.FAILED, True)


class StubLink:
    def __init__(self, failing_open: bool = False, failing_send: bool = False) -> None:
        self.failing_open = failing_open
        self.failing_send = failing_send
        self.requests: List[Any] = []
        self.deliver: Optional[Callable[[Any], None]] = None
        self.messages: Tuple[str, ...] = ()
        self.open = False

    @asynccontextmanager
    async def open_io(self, messages: Tuple[str, ...], deliver: Callable[[Any], None]) -> AsyncIterator[PerformIo]:
        if self.failing_open:
            raise ConnectionError("mavlink-server is down")
        self.messages, self.deliver, self.open = messages, deliver, True
        try:
            yield self.perform
        finally:
            self.open = False

    async def perform(self, request: Any) -> Any:
        if self.failing_send:
            raise ConnectionError("mavlink-server is down")
        self.requests.append(request)
        return None

    def sent(self) -> List[str]:
        return [request.command.command for request in self.requests if isinstance(request, Send)]


class FakeBus:
    def __init__(self) -> None:
        self.published: List[Tuple[str, Any]] = []

    def publish(self, topic: str, payload: Any) -> None:
        if topic != "jobs":
            self.published.append((topic, payload))

    @property
    def calibrations(self) -> List[Dict[str, Any]]:
        return [payload for _, payload in self.published if payload is not None]


async def settle() -> None:
    for _ in range(20):
        await asyncio.sleep(0)


ARDUPILOT = "MAV_AUTOPILOT_ARDUPILOTMEGA"


class Vehicle:
    def __init__(
        self,
        armed: Union[bool, Exception] = False,
        link: Optional[StubLink] = None,
        autopilot: str = ARDUPILOT,
        lock: Optional[asyncio.Lock] = None,
    ) -> None:
        self.armed = armed
        self.autopilot = autopilot
        self.link = link or StubLink()
        self.bus = FakeBus()
        self.kind = calibrate(self.link.open_io, self.read_vehicle, lock or asyncio.Lock())
        self.kernel = Kernel(self.bus, [self.kind])
        self.kernel.announce()
        self.job_id = ""

    async def read_vehicle(self) -> Tuple[int, bool, Optional[str]]:
        if isinstance(self.armed, Exception):
            raise self.armed
        return SYSTEM_ID, self.armed, self.autopilot

    async def start(self, **request: Any) -> None:
        self.job_id = (await self.kernel.submit(self.kind, StartCalibration(**request))).job_id
        await settle()

    async def feed(self, message: Dict[str, Any]) -> None:
        assert self.link.deliver is not None and self.link.open, "not connected"
        self.link.deliver(Heard(message, SYSTEM_ID))
        await settle()

    async def signal(self, signal: Any) -> None:
        self.kernel.signal(signal)
        await settle()

    async def expire(self) -> None:
        assert self.link.deliver is not None
        self.link.deliver(TimedOut())
        await settle()

    def last(self) -> Dict[str, Any]:
        return self.bus.calibrations[-1]

    def statuses(self) -> List[str]:
        return [calibration["status"] for calibration in self.bus.calibrations]

    @property
    def lock(self) -> asyncio.Lock:
        assert self.kind.lock is not None
        return self.kind.lock

    def released(self) -> bool:
        return not self.lock.locked() and not self.link.open and not self.kernel.active


@pytest.mark.asyncio
async def test_gyro() -> None:
    lock = asyncio.Lock()
    vehicle = Vehicle(lock=lock)
    assert vehicle.bus.published == [(f"calibration/{kind.value}", None) for kind in CalibrationKind]
    await vehicle.start(calibration="gyroscope")
    assert vehicle.bus.published[-1][0] == "calibration/gyroscope"
    assert vehicle.link.sent() == ["MAV_CMD_PREFLIGHT_CALIBRATION"]
    assert vehicle.link.messages == CALIBRATOR.messages
    assert vehicle.statuses() == ["running"] and vehicle.last()["job_id"] == vehicle.job_id
    assert lock.locked()

    await vehicle.feed(ack("MAV_CMD_PREFLIGHT_CALIBRATION", "MAV_RESULT_IN_PROGRESS"))
    assert vehicle.statuses() == ["running"]
    await vehicle.feed(ack("MAV_CMD_PREFLIGHT_CALIBRATION", "MAV_RESULT_ACCEPTED"))
    assert vehicle.statuses() == ["running", "done"]
    assert vehicle.released()
    with pytest.raises(UnknownJob):
        vehicle.kernel.signal(ConfirmPosition(job_id=vehicle.job_id))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "armed, autopilot, code, params",
    [
        (True, ARDUPILOT, "armed", {}),
        (
            ConnectionError("mavlink-server is down"),
            ARDUPILOT,
            "vehicle_unreadable",
            {"detail": "mavlink-server is down"},
        ),
        (False, "MAV_AUTOPILOT_PX4", "unsupported_autopilot", {"autopilot": "MAV_AUTOPILOT_PX4"}),
    ],
)
async def test_a_vehicle_that_cant_calibrate_is_refused(
    armed: Union[bool, Exception], autopilot: str, code: str, params: Dict[str, str]
) -> None:
    vehicle = Vehicle(armed, autopilot=autopilot)
    with pytest.raises(Refused) as refused:
        await vehicle.start(calibration="gyroscope")
    assert (refused.value.code, refused.value.params) == (code, params)
    assert not vehicle.link.requests and vehicle.bus.calibrations == [] and vehicle.released()


@pytest.mark.asyncio
async def test_timeout_fails_the_job() -> None:
    vehicle = Vehicle()
    await vehicle.start(calibration="gyroscope")
    await vehicle.signal(Cancel(job_id=vehicle.job_id))
    assert vehicle.statuses() == ["running"] and vehicle.lock.locked()
    await vehicle.expire()
    assert (vehicle.last()["status"], vehicle.last()["reasons"], vehicle.last()["reboot_required"]) == (
        "failed",
        [{"code": "timed_out", "params": {}}],
        False,
    )
    assert vehicle.released()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "link, statuses",
    [(StubLink(failing_open=True), ["failed"]), (StubLink(failing_send=True), ["running", "failed"])],
)
async def test_an_unreachable_autopilot_fails_the_job(link: StubLink, statuses: List[str]) -> None:
    vehicle = Vehicle(link=link)
    await vehicle.start(calibration="gyroscope")
    assert vehicle.statuses() == statuses
    assert vehicle.last()["reasons"] == [{"code": "unreachable", "params": {"detail": "mavlink-server is down"}}]
    assert vehicle.released()


@pytest.mark.asyncio
async def test_accelerometer_confirm_and_cancel() -> None:
    vehicle = Vehicle()
    await vehicle.start(calibration="accelerometer")
    await vehicle.feed(ack("MAV_CMD_PREFLIGHT_CALIBRATION", "MAV_RESULT_ACCEPTED"))
    await vehicle.feed(vehicle_pos(2.0))
    assert (vehicle.last()["status"], vehicle.last()["position"]) == ("waiting_for_position", PoseKey.LEFT.value)

    await vehicle.signal(ConfirmPosition(job_id=vehicle.job_id))
    await vehicle.signal(ConfirmPosition(job_id=vehicle.job_id))
    assert vehicle.last()["status"] == "running"
    assert vehicle.link.sent()[1:] == ["MAV_CMD_ACCELCAL_VEHICLE_POS"]
    sent = vehicle.link.requests[-1]
    assert isinstance(sent, Send) and sent.command.params == [2]

    await vehicle.signal(Cancel(job_id=vehicle.job_id))
    assert vehicle.last()["status"] == "cancelled"
    assert vehicle.last()["reasons"] == [{"code": "waiting_until_reboot", "params": {}}]
    assert vehicle.last()["reboot_required"]
    assert vehicle.released()


@pytest.mark.asyncio
async def test_a_raising_job_ends_failed() -> None:
    vehicle = Vehicle()
    await vehicle.start(calibration="accelerometer")
    await vehicle.feed(ack("MAV_CMD_PREFLIGHT_CALIBRATION", "MAV_RESULT_ACCEPTED"))
    await vehicle.feed(vehicle_pos(1.0))
    await vehicle.feed({**vehicle_pos(2.0), "param1": "x"})  # a malformed message the parsing trips on
    assert vehicle.bus.published[-1][0] == "calibration/accelerometer"
    assert vehicle.last()["status"] == "failed" and vehicle.last()["position"] == PoseKey.LEVEL.value
    assert [reason["code"] for reason in vehicle.last()["reasons"]] == ["internal_error", "waiting_until_reboot"]
    assert vehicle.last()["job_id"] == vehicle.job_id
    assert vehicle.released()
