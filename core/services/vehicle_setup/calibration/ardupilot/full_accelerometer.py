"""The full accelerometer calibration: ArduPilot asks for six positions in turn, and the user confirms each one."""

from typing import Any, Dict, List, Optional, Tuple

from calibration.ardupilot.messages import (
    ENDING_STATUS,
    Ack,
    Answer,
    MavCmd,
    Message,
    PositionRequest,
)
from calibration.ardupilot.preflight import preflight_command
from calibration.typedefs import (
    CalibrationKind,
    CalibrationStatus,
    Command,
    PoseKey,
    Reason,
    ReasonCode,
)
from pydantic import BaseModel

ACCELCAL_VEHICLE_POS_SUCCESS = 16777215
ACCELCAL_VEHICLE_POS_FAILED = 16777216
POSES = tuple(PoseKey)
STUCK = Reason(code=ReasonCode.WAITING_UNTIL_REBOOT)


class FullAccelerometerState(BaseModel):
    status: CalibrationStatus = CalibrationStatus.RUNNING
    position: Optional[PoseKey] = None
    reasons: List[Reason] = []
    reboot_required: bool = False
    # ArduPilot rebroadcasts the last run's result every second, so positions only count after the start ack
    started: bool = False
    # At most one repeat of the confirmed position can be in flight, given ArduPilot's 1 s request interval
    repeat_ignored: bool = False


def start() -> Tuple[FullAccelerometerState, List[Command]]:
    return FullAccelerometerState(), [preflight_command(CalibrationKind.ACCELEROMETER)]


# Accepting only says it started; ArduPilot ends it with a PositionRequest of its result
def _on_start_answer(state: FullAccelerometerState, ack: Ack) -> FullAccelerometerState:
    if ack.answer == Answer.ACCEPTED:
        return state.model_copy(update={"started": True})
    # An unknown answer may still have started it
    if ack.answer == Answer.UNKNOWN:
        return _stuck(state, CalibrationStatus.UNKNOWN, ack.reason(ReasonCode.REFUSED))
    return state.model_copy(update={"status": ENDING_STATUS[ack.answer], "reasons": [ack.reason(ReasonCode.REFUSED)]})


def _stuck(state: FullAccelerometerState, status: CalibrationStatus, *reasons: Reason) -> FullAccelerometerState:
    update = {"status": status, "position": None, "reasons": [*reasons, STUCK], "reboot_required": True}
    return state.model_copy(update=update)


# The autopilot refuses a confirmation it wasn't waiting for; let the user confirm again
def _on_confirmation_answer(state: FullAccelerometerState, ack: Ack) -> FullAccelerometerState:
    if ack.answer == Answer.UNKNOWN:
        return _stuck(state, CalibrationStatus.UNKNOWN, ack.reason(ReasonCode.CONFIRMATION_REFUSED))
    if ack.answer == Answer.REFUSED and state.position is not None:
        reasons = [ack.reason(ReasonCode.CONFIRMATION_REFUSED)]
        return state.model_copy(update={"status": CalibrationStatus.WAITING_FOR_POSITION, "reasons": reasons})
    return state


def _on_position_request(state: FullAccelerometerState, position: int) -> FullAccelerometerState:
    if position == ACCELCAL_VEHICLE_POS_SUCCESS:
        return state.model_copy(update={"status": CalibrationStatus.DONE, "position": None, "reasons": []})

    if position == ACCELCAL_VEHICLE_POS_FAILED:
        reasons = [Reason(code=ReasonCode.AUTOPILOT_FAILED)]
        return state.model_copy(update={"status": CalibrationStatus.FAILED, "position": None, "reasons": reasons})

    if not 1 <= position <= len(POSES):
        unknown_position = Reason(code=ReasonCode.UNKNOWN_POSITION, params={"position": position})
        return _stuck(state, CalibrationStatus.UNKNOWN, unknown_position)
    pose = POSES[position - 1]

    # ArduPilot repeats the request every second until it starts sampling the confirmed position
    if state.status == CalibrationStatus.RUNNING and state.position == pose:
        if not state.repeat_ignored:
            return state.model_copy(update={"repeat_ignored": True})
        lost = [Reason(code=ReasonCode.CONFIRMATION_LOST)]
        return state.model_copy(update={"status": CalibrationStatus.WAITING_FOR_POSITION, "reasons": lost})

    reasons = state.reasons if state.position == pose else []
    return state.model_copy(
        update={"status": CalibrationStatus.WAITING_FOR_POSITION, "position": pose, "reasons": reasons}
    )


def on_message(state: FullAccelerometerState, message: Message) -> Tuple[FullAccelerometerState, List[Command]]:
    match message:
        # Once started, a PREFLIGHT_CALIBRATION ack is a late answer to an earlier command, not to this start
        case Ack(command=MavCmd.PREFLIGHT_CALIBRATION) as ack if not state.started:
            return _on_start_answer(state, ack), []
        case Ack(command=MavCmd.ACCELCAL_VEHICLE_POS) as ack:
            return _on_confirmation_answer(state, ack), []
        case PositionRequest(position) if state.started:
            return _on_position_request(state, position), []
    return state, []


def confirm(state: FullAccelerometerState) -> Tuple[FullAccelerometerState, List[Command]]:
    if state.status != CalibrationStatus.WAITING_FOR_POSITION or state.position is None:
        return state, []

    command = Command(command=MavCmd.ACCELCAL_VEHICLE_POS, params=[POSES.index(state.position) + 1])
    confirmed = state.model_copy(update={"status": CalibrationStatus.RUNNING, "reasons": [], "repeat_ignored": False})
    return confirmed, [command]


# ArduPilot has no MAVLink cancel for the full calibration (AP_AccelCal::cancel only runs on arming): it keeps
# waiting for a position until rebooted, so this only ends our job
def cancel(state: FullAccelerometerState) -> Tuple[FullAccelerometerState, List[Command]]:
    return _stuck(state, CalibrationStatus.CANCELLED), []


# Ending a run on our side (timeout, unreachable autopilot, internal error) leaves a started calibration open
def abandon(state: FullAccelerometerState, reason: Reason) -> FullAccelerometerState:
    update: Dict[str, Any] = {"status": CalibrationStatus.FAILED, "reasons": [reason]}
    if state.started:
        update["reasons"] = [reason, STUCK]
        update["reboot_required"] = True

    return state.model_copy(update=update)
