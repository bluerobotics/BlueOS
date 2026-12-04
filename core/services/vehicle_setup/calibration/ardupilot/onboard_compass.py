"""The onboard compass calibration: the user rotates the vehicle while ArduPilot reports each compass's progress."""

from typing import Dict, List, Optional, Tuple

from calibration.ardupilot.messages import (
    ENDING_STATUS,
    Ack,
    Answer,
    MagCalProgress,
    MagCalReport,
    MavCmd,
    Message,
    unknown,
)
from calibration.typedefs import FINISHED, CalibrationStatus, Command
from pydantic import BaseModel

# https://mavlink.io/en/messages/common.html#MAG_CAL_STATUS
MAG_CAL_STATUSES = (
    "MAG_CAL_NOT_STARTED",
    "MAG_CAL_WAITING_TO_START",
    "MAG_CAL_RUNNING_STEP_ONE",
    "MAG_CAL_RUNNING_STEP_TWO",
    "MAG_CAL_SUCCESS",
    "MAG_CAL_FAILED",
    "MAG_CAL_BAD_ORIENTATION",
    "MAG_CAL_BAD_RADIUS",
)


class OnboardCompassState(BaseModel):
    compass_mask: int
    status: CalibrationStatus = CalibrationStatus.RUNNING
    percent: Dict[int, float] = {}
    fitness: Dict[int, float] = {}
    results: Dict[int, Optional[str]] = {}
    cancelling: bool = False
    reason: Optional[str] = None
    reboot_required: bool = False


def _compass_ids(mask: int) -> List[int]:
    return [compass_id for compass_id in range(mask.bit_length()) if mask & (1 << compass_id)]


def start(compass_mask: int) -> Tuple[OnboardCompassState, List[Command]]:
    # MAVLink's 0 means every compass, which would leave us not knowing which reports to wait for
    if compass_mask <= 0:
        raise ValueError("compass_mask must select at least one compass")

    # param2 0: don't retry on failure, param3 1: save the calibration once it succeeds
    command = Command(command=MavCmd.DO_START_MAG_CAL, params=[compass_mask, 0, 1])
    return OnboardCompassState(compass_mask=compass_mask), [command]


# A refused cancel keeps the calibration running, so the user can cancel again
def _on_cancel_answer(state: OnboardCompassState, ack: Ack) -> OnboardCompassState:
    match ack.answer:
        case Answer.ACCEPTED:
            return state.model_copy(update={"status": CalibrationStatus.CANCELLED, "cancelling": False, "reason": None})
        case Answer.UNKNOWN:
            return state.model_copy(
                update={"status": CalibrationStatus.UNKNOWN, "cancelling": False, "reason": ack.reason}
            )
    return state.model_copy(update={"cancelling": False, "reason": ack.reason})


# Accepting only says it started; the reports end it
def _on_start_answer(state: OnboardCompassState, ack: Ack) -> OnboardCompassState:
    if ack.answer == Answer.ACCEPTED:
        return state
    return state.model_copy(update={"status": ENDING_STATUS[ack.answer], "reason": ack.reason})


def _failure(compass_id: int, result: Optional[str]) -> str:
    answer = f"compass {compass_id} answered {result}"
    return answer if result in MAG_CAL_STATUSES else unknown(answer)


def _on_report(state: OnboardCompassState, report: MagCalReport) -> OnboardCompassState:
    compasses = _compass_ids(state.compass_mask)
    fitness = {**state.fitness, report.compass_id: report.fitness}
    results = {**state.results, report.compass_id: report.status}
    if set(results) != set(compasses):
        return state.model_copy(update={"fitness": fitness, "results": results})
    failures = [_failure(key, result) for key, result in results.items() if result != "MAG_CAL_SUCCESS"]
    if any(result not in MAG_CAL_STATUSES for result in results.values()):
        status = CalibrationStatus.UNKNOWN
    else:
        status = CalibrationStatus.FAILED if failures else CalibrationStatus.DONE

    # ArduPilot autosaves each compass that succeeds, even when another one fails
    return state.model_copy(
        update={
            "status": status,
            "fitness": fitness,
            "results": results,
            "reason": "; ".join(failures) or None,
            "reboot_required": len(failures) < len(compasses),
        }
    )


def on_message(state: OnboardCompassState, message: Message) -> Tuple[OnboardCompassState, List[Command]]:
    if state.status in FINISHED:
        return state, []

    compasses = _compass_ids(state.compass_mask)
    match message:
        case Ack(command=MavCmd.DO_CANCEL_MAG_CAL) as ack if state.cancelling:
            return _on_cancel_answer(state, ack), []
        case Ack(command=MavCmd.DO_START_MAG_CAL) as ack:
            return _on_start_answer(state, ack), []
        case MagCalReport() as report if report.compass_id in compasses:
            return _on_report(state, report), []
        case MagCalProgress(compass_id, percent) if compass_id in compasses:
            return state.model_copy(update={"percent": {**state.percent, compass_id: percent}}), []
    return state, []


def cancel(state: OnboardCompassState) -> Tuple[OnboardCompassState, List[Command]]:
    if state.status in FINISHED:
        return state, []
    return state.model_copy(update={"cancelling": True}), [Command(command=MavCmd.DO_CANCEL_MAG_CAL, params=[])]


def progress(state: OnboardCompassState) -> float:
    compasses = _compass_ids(state.compass_mask)
    return sum(
        100.0 if compass_id in state.fitness else state.percent.get(compass_id, 0.0) for compass_id in compasses
    ) / len(compasses)
