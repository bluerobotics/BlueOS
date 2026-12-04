from typing import Any, Dict, List

from calibration.ardupilot.messages import parse
from calibration.ardupilot.onboard_compass import (
    OnboardCompassState,
    cancel,
    on_message,
    start,
)
from calibration.typedefs import CalibrationStatus


def ack(command: str, result: str) -> Dict[str, Any]:
    return {"type": "COMMAND_ACK", "command": {"type": command}, "result": {"type": result}}


def progress(compass_id: int, completion_pct: int) -> Dict[str, Any]:
    return {
        "type": "MAG_CAL_PROGRESS",
        "compass_id": compass_id,
        "cal_mask": 0,
        "cal_status": {"type": "MAG_CAL_RUNNING_STEP_ONE"},
        "attempt": 1,
        "completion_pct": completion_pct,
    }


def report(compass_id: int, fitness: float, cal_status: str = "MAG_CAL_SUCCESS") -> Dict[str, Any]:
    return {
        "type": "MAG_CAL_REPORT",
        "compass_id": compass_id,
        "cal_mask": 0,
        "cal_status": {"type": cal_status},
        "autosaved": 1,
        "fitness": fitness,
    }


def replay(state: OnboardCompassState, messages: List[Dict[str, Any]]) -> OnboardCompassState:
    for message in messages:
        parsed = parse(message)
        if parsed is not None:
            state, commands = on_message(state, parsed)
            assert not commands
    return state


def started(compass_mask: int) -> OnboardCompassState:
    state, commands = start(compass_mask)
    assert [(command.command, command.params) for command in commands] == [
        ("MAV_CMD_DO_START_MAG_CAL", [compass_mask, 0, 1])
    ]
    return replay(state, [ack("MAV_CMD_DO_START_MAG_CAL", "MAV_RESULT_ACCEPTED")])


def test_onboard_happy_path() -> None:
    state = started(0b101)
    assert state.status == CalibrationStatus.RUNNING
    state = replay(state, [progress(0, 40), progress(2, 30), progress(0, 80), report(0, 12.5)])
    assert state.percent == {0: 80, 2: 30}
    assert state.fitness == {0: 12.5}
    assert state.status == CalibrationStatus.RUNNING
    assert not state.reboot_required
    state = replay(state, [progress(2, 100), report(2, 20.0)])
    assert state.fitness == {0: 12.5, 2: 20.0}
    assert state.status == CalibrationStatus.DONE
    assert state.reboot_required


def test_onboard_ignores_compasses_outside_the_mask() -> None:
    state = started(0b010)
    state = replay(state, [progress(0, 50), report(0, 10.0)])
    assert (state.percent, state.fitness, state.status) == ({}, {}, CalibrationStatus.RUNNING)
    state = replay(state, [report(1, 8.0)])
    assert state.status == CalibrationStatus.DONE


def test_onboard_failed_report_fails_once_every_compass_reports() -> None:
    state = started(0b011)
    state = replay(state, [report(1, 900.0, "MAG_CAL_BAD_RADIUS"), report(1, 900.0, "MAG_CAL_BAD_RADIUS")])
    assert state.status == CalibrationStatus.RUNNING
    state = replay(state, [report(0, 10.0)])
    assert state.status == CalibrationStatus.FAILED
    assert state.reason == "compass 1 answered MAG_CAL_BAD_RADIUS"
    assert state.fitness == {0: 10.0, 1: 900.0}
    assert state.reboot_required
    assert replay(state, [report(1, 5.0)]).status == CalibrationStatus.FAILED


def test_onboard_every_compass_failing_needs_no_reboot() -> None:
    state = replay(started(0b011), [report(0, 900.0, "MAG_CAL_FAILED"), report(1, 900.0, "MAG_CAL_BAD_RADIUS")])
    assert state.status == CalibrationStatus.FAILED
    assert state.reason == "compass 0 answered MAG_CAL_FAILED; compass 1 answered MAG_CAL_BAD_RADIUS"
    assert not state.reboot_required


def test_onboard_an_unknown_report_ends_it_as_unknown() -> None:
    state = replay(started(0b011), [report(0, 10.0), report(1, 900.0, "MAG_CAL_NEW")])
    assert state.status == CalibrationStatus.UNKNOWN
    assert state.reason == "compass 1 answered MAG_CAL_NEW, which this version of BlueOS doesn't know"
    # Compass 0 succeeded and was autosaved
    assert state.reboot_required


def test_onboard_an_unknown_cancel_answer_ends_it_as_unknown() -> None:
    state, _ = cancel(started(0b001))
    state = replay(state, [ack("MAV_CMD_DO_CANCEL_MAG_CAL", "MAV_RESULT_NEW")])
    assert (state.status, state.cancelling) == (CalibrationStatus.UNKNOWN, False)


def test_onboard_start_refused() -> None:
    state, _ = start(0b001)
    state = replay(state, [ack("MAV_CMD_DO_START_MAG_CAL", "MAV_RESULT_IN_PROGRESS")])
    assert state.status == CalibrationStatus.RUNNING
    state = replay(state, [ack("MAV_CMD_DO_START_MAG_CAL", "MAV_RESULT_DENIED")])
    assert state.status == CalibrationStatus.FAILED
    assert replay(state, [report(0, 10.0)]).fitness == {}


def test_onboard_ignores_unrelated_messages() -> None:
    state = started(0b001)
    state = replay(
        state,
        [
            ack("MAV_CMD_PREFLIGHT_CALIBRATION", "MAV_RESULT_FAILED"),
            ack("MAV_CMD_DO_CANCEL_MAG_CAL", "MAV_RESULT_ACCEPTED"),
            {"type": "STATUSTEXT", "severity": {"type": "MAV_SEVERITY_INFO"}, "text": []},
        ],
    )
    assert state.status == CalibrationStatus.RUNNING


def test_a_refused_cancel_keeps_running_until_one_is_accepted() -> None:
    state, commands = cancel(started(0b001))
    assert [command.command for command in commands] == ["MAV_CMD_DO_CANCEL_MAG_CAL"]
    state = replay(state, [ack("MAV_CMD_DO_CANCEL_MAG_CAL", "MAV_RESULT_DENIED")])
    assert state.status == CalibrationStatus.RUNNING
    assert state.reason is not None and "MAV_RESULT_DENIED" in state.reason
    state, _ = cancel(state)
    state = replay(state, [ack("MAV_CMD_DO_CANCEL_MAG_CAL", "MAV_RESULT_ACCEPTED")])
    assert (state.status, state.reason, state.reboot_required) == (CalibrationStatus.CANCELLED, None, False)
