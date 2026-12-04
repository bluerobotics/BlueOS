"""Calibrations that are one command, whose ack is the result."""

from typing import List, Optional, Tuple

from calibration.ardupilot.messages import ENDING_STATUS, Ack, Answer, MavCmd, Message
from calibration.ardupilot.preflight import preflight_command
from calibration.typedefs import FINISHED, CalibrationKind, CalibrationStatus, Command
from pydantic import BaseModel

PREFLIGHT_KINDS = (
    CalibrationKind.GYROSCOPE,
    CalibrationKind.BAROMETER,
    CalibrationKind.SIMPLE_ACCELEROMETER,
    CalibrationKind.BOARD_LEVEL,
)
NEEDS_REBOOT = (CalibrationKind.BOARD_LEVEL, CalibrationKind.LARGE_VEHICLE_COMPASS)


class SingleAckState(BaseModel):
    kind: CalibrationKind
    command: str
    status: CalibrationStatus = CalibrationStatus.RUNNING
    reason: Optional[str] = None
    reboot_required: bool = False


def start_preflight(kind: CalibrationKind) -> Tuple[SingleAckState, List[Command]]:
    if kind not in PREFLIGHT_KINDS:
        raise ValueError(f"{kind.value} doesn't end with its MAV_CMD_PREFLIGHT_CALIBRATION ack")

    command = preflight_command(kind)
    return SingleAckState(kind=kind, command=command.command), [command]


def start_large_vehicle_compass(
    compass_mask: int, latitude: float, longitude: float
) -> Tuple[SingleAckState, List[Command]]:
    # param1 0: the vehicle is pointing north
    command = Command(command=MavCmd.FIXED_MAG_CAL_YAW, params=[0, compass_mask, latitude, longitude])
    return SingleAckState(kind=CalibrationKind.LARGE_VEHICLE_COMPASS, command=MavCmd.FIXED_MAG_CAL_YAW), [command]


def on_message(state: SingleAckState, message: Message) -> Tuple[SingleAckState, List[Command]]:
    if state.status in FINISHED:
        return state, []

    match message:
        case Ack() as ack if ack.command == state.command:
            accepted = ack.answer == Answer.ACCEPTED
            update = {
                "status": ENDING_STATUS[ack.answer],
                "reason": None if accepted else ack.reason,
                "reboot_required": accepted and state.kind in NEEDS_REBOOT,
            }
            return state.model_copy(update=update), []
    return state, []


# ArduPilot has no MAVLink cancel for these; they end with their ack or the job's timeout
def cancel(state: SingleAckState) -> Tuple[SingleAckState, List[Command]]:
    return state, []
