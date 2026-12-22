"""Calibrations that are one command, whose ack is the result."""

from typing import List, Tuple

from calibration.ardupilot.messages import ENDING_STATUS, Ack, Answer, MavCmd, Message
from calibration.ardupilot.preflight import preflight_command
from calibration.ardupilot.state import ArduPilotState
from calibration.typedefs import CalibrationKind, Command, ReasonCode

NEEDS_REBOOT = (CalibrationKind.BOARD_LEVEL, CalibrationKind.LARGE_VEHICLE_COMPASS)


class SingleAckState(ArduPilotState):
    kind: CalibrationKind
    command: str

    def on_message(self, message: Message) -> Tuple["SingleAckState", List[Command]]:
        match message:
            case Ack() as ack if ack.command == self.command:
                accepted = ack.answer == Answer.ACCEPTED
                update = {
                    "status": ENDING_STATUS[ack.answer],
                    "reasons": [] if accepted else [ack.reason(ReasonCode.REFUSED)],
                    "reboot_required": accepted and self.kind in NEEDS_REBOOT,
                }
                return self.model_copy(update=update), []
        return self, []


def start_preflight(kind: CalibrationKind) -> Tuple[SingleAckState, List[Command]]:
    command = preflight_command(kind)
    return SingleAckState(kind=kind, command=command.command), [command]


def start_large_vehicle_compass(
    compass_mask: int, latitude: float, longitude: float
) -> Tuple[SingleAckState, List[Command]]:
    # param1 0: the vehicle is pointing north
    command = Command(command=MavCmd.FIXED_MAG_CAL_YAW, params=[0, compass_mask, latitude, longitude])
    return SingleAckState(kind=CalibrationKind.LARGE_VEHICLE_COMPASS, command=MavCmd.FIXED_MAG_CAL_YAW), [command]
