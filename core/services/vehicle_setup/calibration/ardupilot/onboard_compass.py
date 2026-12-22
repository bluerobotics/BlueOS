"""The onboard compass calibration: the user rotates the vehicle while ArduPilot reports each compass's progress."""

import math
from typing import Any, Dict, List, Optional, Tuple

from calibration.ardupilot.messages import (
    ENDING_STATUS,
    Ack,
    Answer,
    MagCalProgress,
    MagCalReport,
    MavCmd,
    Message,
)
from calibration.ardupilot.state import ArduPilotState
from calibration.typedefs import CalibrationStatus, Command, Reason, ReasonCode


class OnboardCompassState(ArduPilotState):
    compass_mask: int
    percent: Dict[int, float] = {}
    fitness: Dict[int, float] = {}
    results: Dict[int, Optional[str]] = {}
    cancelling: bool = False
    # ArduPilot repeats the last run's reports a few times a second, so they only count after the start ack
    started: bool = False

    def on_message(self, message: Message) -> Tuple["OnboardCompassState", List[Command]]:
        compasses = _compass_ids(self.compass_mask)
        match message:
            case Ack(command=MavCmd.DO_CANCEL_MAG_CAL) as ack if self.cancelling:
                return _on_cancel_answer(self, ack), []
            # Once started, a DO_START_MAG_CAL ack is a late answer to an earlier command, not to this start
            case Ack(command=MavCmd.DO_START_MAG_CAL) as ack if not self.started:
                return _on_start_answer(self, ack), []
            case MagCalReport() as report if self.started and report.compass_id in compasses:
                return _on_report(self, report), []
            case MagCalProgress(compass_id, percent) if self.started and compass_id in compasses:
                return self.model_copy(update={"percent": {**self.percent, compass_id: percent}}), []
        return self, []

    def cancel(self) -> Tuple["OnboardCompassState", List[Command]]:
        return self.model_copy(update={"cancelling": True}), [Command(command=MavCmd.DO_CANCEL_MAG_CAL, params=[])]

    def details(self) -> Dict[str, Any]:
        compasses = _compass_ids(self.compass_mask)
        progress = sum(
            100.0 if compass_id in self.results else self.percent.get(compass_id, 0.0) for compass_id in compasses
        ) / len(compasses)
        return {"progress": progress, "fitness": self.fitness}


def _compass_ids(mask: int) -> List[int]:
    return [compass_id for compass_id in range(mask.bit_length()) if mask & (1 << compass_id)]


def start(compass_mask: int) -> Tuple[OnboardCompassState, List[Command]]:
    # param2 0: don't retry on failure, param3 1: save the calibration once it succeeds
    command = Command(command=MavCmd.DO_START_MAG_CAL, params=[compass_mask, 0, 1])
    return OnboardCompassState(compass_mask=compass_mask), [command]


# A refused cancel keeps the calibration running, so the user can cancel again
def _on_cancel_answer(state: OnboardCompassState, ack: Ack) -> OnboardCompassState:
    match ack.answer:
        case Answer.ACCEPTED:
            return state.model_copy(update={"status": CalibrationStatus.CANCELLED, "cancelling": False, "reasons": []})
        case Answer.UNKNOWN:
            return state.model_copy(
                update={
                    "status": CalibrationStatus.UNKNOWN,
                    "cancelling": False,
                    "reasons": [ack.reason(ReasonCode.CANCEL_REFUSED)],
                }
            )
    return state.model_copy(update={"cancelling": False, "reasons": [ack.reason(ReasonCode.CANCEL_REFUSED)]})


# Accepting only says it started; the reports end it
def _on_start_answer(state: OnboardCompassState, ack: Ack) -> OnboardCompassState:
    if ack.answer == Answer.ACCEPTED:
        return state.model_copy(update={"started": True})
    return state.model_copy(update={"status": ENDING_STATUS[ack.answer], "reasons": [ack.reason(ReasonCode.REFUSED)]})


def _failure(compass_id: int, result: Optional[str]) -> Reason:
    return Reason(code=ReasonCode.COMPASS_FAILED, params={"compass_id": compass_id, "result": str(result)})


def _on_report(state: OnboardCompassState, report: MagCalReport) -> OnboardCompassState:
    compasses = _compass_ids(state.compass_mask)
    # A failed fit isn't saved and its fitness can be NaN, which JSON can't carry
    fitness = state.fitness
    if report.status == "MAG_CAL_SUCCESS" and math.isfinite(report.fitness):
        fitness = {**fitness, report.compass_id: report.fitness}
    results = {**state.results, report.compass_id: report.status}
    # ArduPilot autosaves each compass that succeeds, so a later failure, cancel or timeout still needs a reboot
    reboot_required = state.reboot_required or report.status == "MAG_CAL_SUCCESS"
    if set(results) != set(compasses):
        return state.model_copy(update={"fitness": fitness, "results": results, "reboot_required": reboot_required})
    # ArduPilot only reports a compass once it ends, so any result but success is a failure, even a newer one
    failures = [_failure(key, result) for key, result in results.items() if result != "MAG_CAL_SUCCESS"]

    return state.model_copy(
        update={
            "status": CalibrationStatus.FAILED if failures else CalibrationStatus.DONE,
            "fitness": fitness,
            "results": results,
            "reasons": failures,
            "reboot_required": reboot_required,
        }
    )
