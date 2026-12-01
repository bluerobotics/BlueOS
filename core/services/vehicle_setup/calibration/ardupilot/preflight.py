from typing import Dict, Tuple

from calibration.ardupilot.messages import MavCmd
from calibration.typedefs import CalibrationKind, Command

# https://mavlink.io/en/messages/common.html#MAV_CMD_PREFLIGHT_CALIBRATION
PREFLIGHT_PARAMS: Dict[CalibrationKind, Tuple[float, ...]] = {
    CalibrationKind.GYROSCOPE: (1, 0, 0, 0, 0, 0, 0),
    CalibrationKind.BAROMETER: (0, 0, 1, 0, 0, 0, 0),
    CalibrationKind.ACCELEROMETER: (0, 0, 0, 0, 1, 0, 0),
    CalibrationKind.BOARD_LEVEL: (0, 0, 0, 0, 2, 0, 0),
    CalibrationKind.SIMPLE_ACCELEROMETER: (0, 0, 0, 0, 4, 0, 0),
}


def preflight_command(kind: CalibrationKind) -> Command:
    return Command(command=MavCmd.PREFLIGHT_CALIBRATION, params=list(PREFLIGHT_PARAMS[kind]))
