from typing import Any, Dict, List

import pytest
from calibration.ardupilot.calibrator import ArduPilotCalibrator
from calibration.ardupilot.messages import parse
from calibration.ardupilot.single_ack import SingleAckState, start_preflight
from calibration.typedefs import (
    CalibrationKind,
    CalibrationStatus,
    Reason,
    ReasonCode,
    StartCalibration,
)

CALIBRATOR = ArduPilotCalibrator()


def ack(result: str, command: str = "MAV_CMD_PREFLIGHT_CALIBRATION") -> Dict[str, Any]:
    return {"type": "COMMAND_ACK", "command": {"type": command}, "result": {"type": result}}


def replay(state: SingleAckState, messages: List[Dict[str, Any]]) -> SingleAckState:
    for message in messages:
        parsed = parse(message)
        if parsed is not None:
            state, commands = state.on_message(parsed)
            assert not commands
    return state


@pytest.mark.parametrize(
    "kind",
    [
        CalibrationKind.GYROSCOPE,
        CalibrationKind.BAROMETER,
        CalibrationKind.SIMPLE_ACCELEROMETER,
        CalibrationKind.BOARD_LEVEL,
    ],
)
def test_one_command_one_ack(kind: CalibrationKind) -> None:
    state, commands = start_preflight(kind)
    assert [command.command for command in commands] == ["MAV_CMD_PREFLIGHT_CALIBRATION"]
    assert state.status == CalibrationStatus.RUNNING
    state = replay(state, [ack("MAV_RESULT_ACCEPTED")])
    assert state.status == CalibrationStatus.DONE
    assert not state.reasons
    assert state.reboot_required == (kind == CalibrationKind.BOARD_LEVEL)


# Even the board level only needs a reboot once the autopilot accepted it
@pytest.mark.parametrize(
    "result, status", [("MAV_RESULT_DENIED", CalibrationStatus.FAILED), ("MAV_RESULT_NEW", CalibrationStatus.UNKNOWN)]
)
def test_any_other_answer_ends_it_without_a_reboot(result: str, status: CalibrationStatus) -> None:
    state, _ = start_preflight(CalibrationKind.BOARD_LEVEL)
    state = replay(state, [ack(result)])
    assert (state.status, state.reboot_required) == (status, False)
    assert state.reasons == [Reason(code=ReasonCode.REFUSED, params={"result": result})]


def test_only_its_own_final_ack_ends_it() -> None:
    state, _ = start_preflight(CalibrationKind.SIMPLE_ACCELEROMETER)
    state = replay(
        state,
        [
            ack("MAV_RESULT_IN_PROGRESS"),
            ack("MAV_RESULT_FAILED", "MAV_CMD_REQUEST_MESSAGE"),
            ack("MAV_RESULT_ACCEPTED", "MAV_CMD_DO_START_MAG_CAL"),
            {"type": "HEARTBEAT", "mavtype": {"type": "MAV_TYPE_SUBMARINE"}},
            {"type": "COMMAND_LONG", "command": {"type": "MAV_CMD_ACCELCAL_VEHICLE_POS"}, "param1": 1.0},
        ],
    )
    assert state.status == CalibrationStatus.RUNNING
    assert replay(state, [ack("MAV_RESULT_FAILED")]).status == CalibrationStatus.FAILED


def test_large_vehicle_compass_keeps_coordinate_decimals_and_ends_with_its_own_ack() -> None:
    request = StartCalibration(
        calibration=CalibrationKind.LARGE_VEHICLE_COMPASS, compass_mask=0b011, latitude=-27.5935, longitude=-48.5585
    )
    state, commands = CALIBRATOR.start(request)
    assert isinstance(state, SingleAckState)
    assert [(command.command, command.params) for command in commands] == [
        ("MAV_CMD_FIXED_MAG_CAL_YAW", [0, 0b011, -27.5935, -48.5585])
    ]
    report = {"type": "MAG_CAL_REPORT", "compass_id": 0, "cal_status": {"type": "MAG_CAL_SUCCESS"}, "fitness": 10.0}
    state = replay(
        state,
        [
            ack("MAV_RESULT_FAILED", "MAV_CMD_DO_START_MAG_CAL"),
            report,
            ack("MAV_RESULT_IN_PROGRESS", "MAV_CMD_FIXED_MAG_CAL_YAW"),
        ],
    )
    assert state.status == CalibrationStatus.RUNNING
    state = replay(state, [ack("MAV_RESULT_ACCEPTED", "MAV_CMD_FIXED_MAG_CAL_YAW")])
    assert state.status == CalibrationStatus.DONE
    assert state.reboot_required
