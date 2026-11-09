"""ArduPilot's calibrations, grouped by how ArduPilot runs them."""

from typing import Any, Dict, List, Tuple, Union

from calibration.ardupilot import full_accelerometer, onboard_compass, single_ack
from calibration.ardupilot.full_accelerometer import FullAccelerometerState
from calibration.ardupilot.messages import parse
from calibration.ardupilot.onboard_compass import OnboardCompassState
from calibration.ardupilot.single_ack import SingleAckState
from calibration.typedefs import (
    CalibrationKind,
    CalibrationSession,
    CalibrationStatus,
    Calibrator,
    Command,
    Reason,
    StartCalibration,
)

State = Union[SingleAckState, FullAccelerometerState, OnboardCompassState]

POSITION_TIMEOUT = 600.0


class ArduPilotCalibrator(Calibrator):
    def start(self, request: StartCalibration) -> Tuple[State, List[Command]]:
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

    def on_message(self, state: State, message: Dict[str, Any]) -> Tuple[State, List[Command]]:
        parsed = parse(message)
        if parsed is None:
            return state, []
        if isinstance(state, FullAccelerometerState):
            return full_accelerometer.on_message(state, parsed)
        if isinstance(state, OnboardCompassState):
            return onboard_compass.on_message(state, parsed)
        return single_ack.on_message(state, parsed)

    def confirm(self, state: State) -> Tuple[State, List[Command]]:
        if isinstance(state, FullAccelerometerState):
            return full_accelerometer.confirm(state)
        return state, []

    def cancel(self, state: State) -> Tuple[State, List[Command]]:
        if isinstance(state, FullAccelerometerState):
            return full_accelerometer.cancel(state)
        if isinstance(state, OnboardCompassState):
            return onboard_compass.cancel(state)
        return single_ack.cancel(state)

    def abandon(self, state: State, reason: Reason) -> State:
        if isinstance(state, FullAccelerometerState):
            return full_accelerometer.abandon(state, reason)
        return state.model_copy(update={"status": CalibrationStatus.FAILED, "reasons": [reason]})

    # ArduPilot never stops waiting for a position, so a page that went away would hold the vehicle until a reboot.
    # A late ack from a timed-out run can be read by the next job of the same command
    def timeout(self, kind: CalibrationKind, state: State) -> float:
        if state.status == CalibrationStatus.WAITING_FOR_POSITION:
            return POSITION_TIMEOUT
        return 60.0 if kind == CalibrationKind.COMPASS else 30.0

    def snapshot(self, job_id: str, kind: CalibrationKind, state: State) -> CalibrationSession:
        return CalibrationSession(
            job_id=job_id,
            calibration=kind,
            status=state.status,
            position=state.position if isinstance(state, FullAccelerometerState) else None,
            progress=onboard_compass.progress(state) if isinstance(state, OnboardCompassState) else None,
            fitness=state.fitness if isinstance(state, OnboardCompassState) else {},
            reasons=state.reasons,
            reboot_required=state.reboot_required,
        )
