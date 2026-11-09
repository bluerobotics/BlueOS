"""ArduPilot's calibrations, grouped by how ArduPilot runs them."""

from typing import Any, Dict, List, Tuple

from calibration.ardupilot import full_accelerometer, onboard_compass, single_ack
from calibration.ardupilot.messages import MESSAGES, parse
from calibration.ardupilot.state import ArduPilotState
from calibration.typedefs import (
    CalibrationKind,
    CalibrationSession,
    CalibrationStatus,
    Calibrator,
    Command,
    Reason,
    StartCalibration,
)

POSITION_TIMEOUT = 600.0


class ArduPilotCalibrator(Calibrator):
    messages = MESSAGES

    def start(self, request: StartCalibration) -> Tuple[ArduPilotState, List[Command]]:
        match request.calibration:
            case CalibrationKind.ACCELEROMETER:
                return full_accelerometer.start()
            # StartCalibration's validator guarantees these fields; the asserts only narrow the types
            case CalibrationKind.COMPASS:
                assert request.compass_mask is not None
                return onboard_compass.start(request.compass_mask)
            case CalibrationKind.LARGE_VEHICLE_COMPASS:
                assert (
                    request.compass_mask is not None and request.latitude is not None and request.longitude is not None
                )
                return single_ack.start_large_vehicle_compass(request.compass_mask, request.latitude, request.longitude)
            case kind:
                return single_ack.start_preflight(kind)

    def on_message(self, state: ArduPilotState, message: Dict[str, Any]) -> Tuple[ArduPilotState, List[Command]]:
        parsed = parse(message)
        return (state, []) if parsed is None else state.on_message(parsed)

    def confirm(self, state: ArduPilotState) -> Tuple[ArduPilotState, List[Command]]:
        return state.confirm()

    def cancel(self, state: ArduPilotState) -> Tuple[ArduPilotState, List[Command]]:
        return state.cancel()

    def abandon(self, state: ArduPilotState, reason: Reason) -> ArduPilotState:
        return state.abandon(reason)

    # ArduPilot never stops waiting for a position, so a page that went away would hold the vehicle until a reboot.
    # A late ack from a timed-out run can be read by the next job of the same command
    def timeout(self, kind: CalibrationKind, state: ArduPilotState) -> float:
        if state.status == CalibrationStatus.WAITING_FOR_POSITION:
            return POSITION_TIMEOUT
        return 60.0 if kind == CalibrationKind.COMPASS else 30.0

    def snapshot(self, job_id: str, kind: CalibrationKind, state: ArduPilotState) -> CalibrationSession:
        return CalibrationSession(
            job_id=job_id,
            calibration=kind,
            status=state.status,
            reasons=state.reasons,
            reboot_required=state.reboot_required,
            **state.details(),
        )
