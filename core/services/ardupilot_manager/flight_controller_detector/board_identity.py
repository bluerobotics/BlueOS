from typing import Optional, Sequence

from flight_controller_detector.Detector import Detector as BoardDetector
from flight_controller_detector.serial_identification import GENERIC_SERIAL_PLATFORM
from typedefs import FlightController, PlatformType


def board_matches_preferred(preferred: FlightController, detected: FlightController) -> bool:
    """Check if a detected board is the saved one. Path, flags and USB strings can change between sessions."""
    if preferred.type != detected.type:
        return False
    if (
        preferred.ardupilot_board_id is not None
        and detected.ardupilot_board_id is not None
        and preferred.ardupilot_board_id != detected.ardupilot_board_id
    ):
        return False
    # Serial boards saved before board ids existed may only be known by their USB product name, and their saved
    # platform may not be the manifest one (e.g. "CubeOrange" for a "CubeOrange+"). The v1 API reports serial boards
    # it has no legacy platform for as "GenericSerial", with their board id.
    if preferred.type == PlatformType.Serial and (
        preferred.ardupilot_board_id is None or preferred.platform.name == GENERIC_SERIAL_PLATFORM
    ):
        if preferred.name == detected.name:
            return True
        if preferred.platform.name == GENERIC_SERIAL_PLATFORM:
            return False
    return preferred.platform.name.lower() == detected.platform.name.lower()


def is_same_hardware(board: FlightController, other: FlightController) -> bool:
    """Check if two serial boards are the same hardware, flashing another build renames a board and its platform
    (e.g. "MatekH743" -> "MatekH743-bdshot")."""
    if (
        board.type != PlatformType.Serial
        or other.type != PlatformType.Serial
        or board.ardupilot_board_id is None
        or board.ardupilot_board_id != other.ardupilot_board_id
    ):
        return False
    if board.path is not None and board.path == other.path:
        return True
    serial_number = BoardDetector.usb_serial_number(board.path)
    return serial_number is not None and serial_number == BoardDetector.usb_serial_number(other.path)


def find_detected_board(board: FlightController, detected: Sequence[FlightController]) -> Optional[FlightController]:
    return next((d for d in detected if board_matches_preferred(board, d)), None) or next(
        (d for d in detected if is_same_hardware(board, d)), None
    )
