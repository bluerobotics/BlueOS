from typing import Any, Dict, Optional

import pytest
from calibration.ardupilot.messages import (
    Ack,
    Answer,
    MagCalProgress,
    MagCalReport,
    Message,
    PositionRequest,
    parse,
)


def ack(command: str, result: str) -> Dict[str, Any]:
    return {"type": "COMMAND_ACK", "command": {"type": command}, "result": {"type": result}}


@pytest.mark.parametrize(
    "message, expected",
    [
        (
            ack("MAV_CMD_PREFLIGHT_CALIBRATION", "MAV_RESULT_ACCEPTED"),
            Ack("MAV_CMD_PREFLIGHT_CALIBRATION", Answer.ACCEPTED, "MAV_RESULT_ACCEPTED"),
        ),
        (
            ack("MAV_CMD_DO_START_MAG_CAL", "MAV_RESULT_DENIED"),
            Ack("MAV_CMD_DO_START_MAG_CAL", Answer.REFUSED, "MAV_RESULT_DENIED"),
        ),
        (
            ack("MAV_CMD_DO_START_MAG_CAL", "MAV_RESULT_NEW"),
            Ack("MAV_CMD_DO_START_MAG_CAL", Answer.UNKNOWN, "MAV_RESULT_NEW"),
        ),
        (ack("MAV_CMD_PREFLIGHT_CALIBRATION", "MAV_RESULT_IN_PROGRESS"), None),
        (
            {"type": "COMMAND_LONG", "command": {"type": "MAV_CMD_ACCELCAL_VEHICLE_POS"}, "param1": 3.0},
            PositionRequest(3),
        ),
        ({"type": "COMMAND_LONG", "command": {"type": "MAV_CMD_DO_SET_MODE"}, "param1": 3.0}, None),
        ({"type": "MAG_CAL_PROGRESS", "compass_id": 1, "completion_pct": 40}, MagCalProgress(1, 40.0)),
        (
            {"type": "MAG_CAL_REPORT", "compass_id": 0, "cal_status": {"type": "MAG_CAL_SUCCESS"}, "fitness": 9.5},
            MagCalReport(0, "MAG_CAL_SUCCESS", 9.5),
        ),
        ({"type": "MAG_CAL_REPORT", "compass_id": "0", "fitness": 9.5}, None),
        ({"type": "COMMAND_ACK", "command": "MAV_CMD_PREFLIGHT_CALIBRATION"}, None),
        ({"type": "HEARTBEAT"}, None),
    ],
)
def test_parse(message: Dict[str, Any], expected: Optional[Message]) -> None:
    assert parse(message) == expected


def test_an_unknown_answer_says_so() -> None:
    assert Ack("MAV_CMD_X", Answer.REFUSED, "MAV_RESULT_DENIED").reason == "MAV_CMD_X answered MAV_RESULT_DENIED"
    assert Ack("MAV_CMD_X", Answer.UNKNOWN, "MAV_RESULT_NEW").reason.endswith(
        "which this version of BlueOS doesn't know"
    )
