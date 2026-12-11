import math
from typing import Any, Dict, List

from calibration.ardupilot.calibrator import ArduPilotCalibrator
from calibration.ardupilot.messages import parse
from calibration.ardupilot.onboard_compass import (
    OnboardCompassState,
    cancel,
    on_message,
    start,
)
from calibration.typedefs import (
    CalibrationKind,
    CalibrationStatus,
    Reason,
    ReasonCode,
    StartCalibration,
)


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


def compass_failed(compass_id: int, result: str) -> Reason:
    return Reason(code=ReasonCode.COMPASS_FAILED, params={"compass_id": compass_id, "result": result})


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
    # Compass 1 is outside the mask, and the rest isn't about this calibration
    ignored = [
        progress(1, 50),
        report(1, 8.0),
        ack("MAV_CMD_PREFLIGHT_CALIBRATION", "MAV_RESULT_FAILED"),
        ack("MAV_CMD_DO_CANCEL_MAG_CAL", "MAV_RESULT_ACCEPTED"),
        {"type": "STATUSTEXT", "severity": {"type": "MAV_SEVERITY_INFO"}, "text": []},
    ]
    state = replay(state, [progress(0, 40), *ignored, progress(2, 30), progress(0, 80), report(0, 12.5)])
    assert state.percent == {0: 80, 2: 30}
    assert state.fitness == {0: 12.5}
    assert state.status == CalibrationStatus.RUNNING
    assert not state.reboot_required
    state = replay(state, [progress(2, 100), report(2, 20.0)])
    assert state.fitness == {0: 12.5, 2: 20.0}
    assert state.status == CalibrationStatus.DONE
    assert state.reboot_required


def test_onboard_failed_report_fails_once_every_compass_reports() -> None:
    state = started(0b011)
    state = replay(state, [report(1, 900.0, "MAG_CAL_BAD_RADIUS"), report(1, 900.0, "MAG_CAL_BAD_RADIUS")])
    assert state.status == CalibrationStatus.RUNNING
    state = replay(state, [report(0, 10.0)])
    assert state.status == CalibrationStatus.FAILED
    assert state.reasons == [compass_failed(1, "MAG_CAL_BAD_RADIUS")]
    assert state.fitness == {0: 10.0}
    assert state.reboot_required


def test_onboard_every_compass_failing_needs_no_reboot() -> None:
    state = replay(started(0b011), [report(0, 900.0, "MAG_CAL_FAILED"), report(1, 900.0, "MAG_CAL_BAD_RADIUS")])
    assert state.status == CalibrationStatus.FAILED
    assert state.reasons == [compass_failed(0, "MAG_CAL_FAILED"), compass_failed(1, "MAG_CAL_BAD_RADIUS")]
    assert not state.reboot_required


def test_onboard_an_unknown_report_ends_it_as_unknown() -> None:
    state = replay(started(0b011), [report(0, 10.0), report(1, 900.0, "MAG_CAL_NEW")])
    assert state.status == CalibrationStatus.UNKNOWN
    assert state.reasons == [compass_failed(1, "MAG_CAL_NEW")]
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


def test_a_refused_cancel_keeps_running_until_one_is_accepted() -> None:
    state, commands = cancel(started(0b001))
    assert [command.command for command in commands] == ["MAV_CMD_DO_CANCEL_MAG_CAL"]
    state = replay(state, [ack("MAV_CMD_DO_CANCEL_MAG_CAL", "MAV_RESULT_DENIED")])
    assert state.status == CalibrationStatus.RUNNING
    assert state.reasons == [Reason(code=ReasonCode.CANCEL_REFUSED, params={"result": "MAV_RESULT_DENIED"})]
    state, _ = cancel(state)
    state = replay(state, [ack("MAV_CMD_DO_CANCEL_MAG_CAL", "MAV_RESULT_ACCEPTED")])
    assert (state.status, state.reasons, state.reboot_required) == (CalibrationStatus.CANCELLED, [], False)


def test_snapshot_shows_progress_and_fitness() -> None:
    calibrator = ArduPilotCalibrator()
    state, _ = calibrator.start(StartCalibration(calibration=CalibrationKind.COMPASS, compass_mask=0b11))
    assert calibrator.snapshot("1", CalibrationKind.COMPASS, state).progress == 0
    for message in (progress(0, 40), progress(1, 20)):
        state, _ = calibrator.on_message(state, message)
    assert calibrator.snapshot("1", CalibrationKind.COMPASS, state).progress == 30
    state, _ = calibrator.on_message(state, report(0, 12.5))
    current = calibrator.snapshot("1", CalibrationKind.COMPASS, state)
    assert (current.job_id, current.progress, current.fitness, current.position) == ("1", 60, {0: 12.5}, None)
    # A failed compass is finished too, and its NaN fitness isn't shown
    state, _ = calibrator.on_message(state, report(1, math.nan, "MAG_CAL_BAD_RADIUS"))
    current = calibrator.snapshot("1", CalibrationKind.COMPASS, state)
    assert (current.progress, current.fitness) == (100, {0: 12.5})
