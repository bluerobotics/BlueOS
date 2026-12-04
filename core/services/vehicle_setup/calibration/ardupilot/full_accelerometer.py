"""The full accelerometer calibration: ArduPilot asks for six positions in turn, and the user confirms each one."""

from typing import Any, Dict, List, Optional, Tuple

from calibration.ardupilot.messages import (
    ENDING_STATUS,
    Ack,
    Answer,
    MavCmd,
    Message,
    PositionRequest,
    unknown,
)
from calibration.ardupilot.preflight import preflight_command
from calibration.typedefs import (
    FINISHED,
    CalibrationKind,
    CalibrationStatus,
    Command,
    PoseKey,
)
from pydantic import BaseModel

ACCELCAL_VEHICLE_POS_SUCCESS = 16777215
ACCELCAL_VEHICLE_POS_FAILED = 16777216
POSES = tuple(PoseKey)


class FullAccelerometerState(BaseModel):
    status: CalibrationStatus = CalibrationStatus.RUNNING
    position: Optional[PoseKey] = None
    reason: Optional[str] = None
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
    update = {
        "status": ENDING_STATUS[ack.answer],
        "position": None,
        "reason": ack.reason,
        "reboot_required": ack.answer == Answer.UNKNOWN,
    }
    return state.model_copy(update=update)


def _unknown(state: FullAccelerometerState, reason: str) -> FullAccelerometerState:
    reason = f"{reason}; ArduPilot keeps waiting for a position until the autopilot reboots"
    update = {"status": CalibrationStatus.UNKNOWN, "position": None, "reason": reason, "reboot_required": True}
    return state.model_copy(update=update)


# The autopilot refuses a confirmation it wasn't waiting for; let the user confirm again
def _on_confirmation_answer(state: FullAccelerometerState, ack: Ack) -> FullAccelerometerState:
    if ack.answer == Answer.UNKNOWN:
        return _unknown(state, ack.reason)
    if ack.answer == Answer.REFUSED and state.position is not None:
        return state.model_copy(update={"status": CalibrationStatus.WAITING_FOR_POSITION, "reason": ack.reason})
    return state


def _on_position_request(state: FullAccelerometerState, position: int) -> FullAccelerometerState:
    if position == ACCELCAL_VEHICLE_POS_SUCCESS:
        return state.model_copy(update={"status": CalibrationStatus.DONE, "position": None, "reason": None})

    if position == ACCELCAL_VEHICLE_POS_FAILED:
        return state.model_copy(
            update={"status": CalibrationStatus.FAILED, "position": None, "reason": "autopilot reported failure"}
        )

    if not 1 <= position <= len(POSES):
        return _unknown(state, unknown(f"the autopilot asked for position {position}"))
    pose = POSES[position - 1]

    # ArduPilot repeats the request every second until it starts sampling the confirmed position
    if state.status == CalibrationStatus.RUNNING and state.position == pose:
        if not state.repeat_ignored:
            return state.model_copy(update={"repeat_ignored": True})
        lost = "the autopilot didn't receive the confirmation"
        return state.model_copy(update={"status": CalibrationStatus.WAITING_FOR_POSITION, "reason": lost})

    reason = state.reason if state.position == pose else None
    return state.model_copy(
        update={"status": CalibrationStatus.WAITING_FOR_POSITION, "position": pose, "reason": reason}
    )


def on_message(state: FullAccelerometerState, message: Message) -> Tuple[FullAccelerometerState, List[Command]]:
    if state.status in FINISHED:
        return state, []

    match message:
        case Ack(command=MavCmd.PREFLIGHT_CALIBRATION) as ack:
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
    confirmed = state.model_copy(update={"status": CalibrationStatus.RUNNING, "reason": None, "repeat_ignored": False})
    return confirmed, [command]


# ArduPilot has no MAVLink cancel for the full calibration (AP_AccelCal::cancel only runs on arming): it keeps
# waiting for a position until rebooted, so this only ends our job
def cancel(state: FullAccelerometerState) -> Tuple[FullAccelerometerState, List[Command]]:
    if state.status in FINISHED:
        return state, []

    reason = "ArduPilot can't cancel this calibration: it keeps waiting for a position until the autopilot reboots"
    update = {"status": CalibrationStatus.CANCELLED, "position": None, "reason": reason, "reboot_required": True}
    return state.model_copy(update=update), []


# Ending a run on our side (timeout, unreachable autopilot, internal error) leaves a started calibration open
def abandon(state: FullAccelerometerState, reason: str) -> FullAccelerometerState:
    update: Dict[str, Any] = {"status": CalibrationStatus.FAILED, "reason": reason}
    if state.started:
        update["reason"] = f"{reason}; ArduPilot keeps waiting for a position until the autopilot reboots"
        update["reboot_required"] = True

    return state.model_copy(update=update)
