import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Optional

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from clock_sync import AutopilotSample, ClockSource, ClockSync, SystemClock

TRUE_TIME = datetime(2026, 7, 1, 12, tzinfo=timezone.utc).timestamp()
ARMED = 128


class FakeClock(SystemClock):
    def __init__(self, error: float) -> None:
        self.boot = 100.0
        self.error = error
        self.ntp = False

    def now(self) -> float:
        return TRUE_TIME + self.boot + self.error

    def time_since_boot(self) -> float:
        return self.boot

    def step(self, offset: float) -> None:
        self.error += offset

    def is_ntp_synchronized(self) -> bool:
        return self.ntp


# pylint: disable=too-many-instance-attributes
class FakeVehicle:
    """Autopilot with the right time, seen through mavlink2rest."""

    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.system_id = 1
        self.other_vehicles: Dict[str, Any] = {}
        self.online = True
        self.fix_type = "GPS_FIX_TYPE_3D_FIX"
        self.base_mode = 0
        self.autopilot_time: Optional[float] = None
        self.counter = 0
        self.step_after_receiving: Optional[float] = None

    def messages(self) -> Dict[str, Any]:
        # mavlink2rest stamps the messages with the local time zone and nanoseconds
        received_at = datetime.fromtimestamp(self.clock.now(), timezone(timedelta(hours=3)))
        status = {"time": {"counter": self.counter, "last_update": received_at.isoformat("T", "microseconds")}}
        status["time"]["last_update"] = str(status["time"]["last_update"]).replace("+03:00", "123+03:00")
        autopilot_time = TRUE_TIME + self.clock.boot if self.autopilot_time is None else self.autopilot_time
        return {
            "SYSTEM_TIME": {"message": {"time_unix_usec": int(autopilot_time * 1e6)}, "status": status},
            "GPS_RAW_INT": {"message": {"fix_type": {"type": self.fix_type}}, "status": status},
            "HEARTBEAT": {"message": {"base_mode": {"bits": self.base_mode}}, "status": status},
        }

    async def get_all_mavlink(self) -> Dict[str, Any]:
        if self.online:
            self.counter += 1
        messages = self.messages()
        if self.step_after_receiving is not None:
            self.clock.step(self.step_after_receiving)
            self.step_after_receiving = None
        return {"vehicles": {"1": {"components": {"1": {"messages": messages}}}, **self.other_vehicles}}


class Setup:
    def __init__(self, error: float) -> None:
        self.clock = FakeClock(error)
        self.vehicle = FakeVehicle(self.clock)
        self.sync = ClockSync(self.clock, self.vehicle)  # type: ignore[arg-type]

    def update(self, times: int = 1) -> None:
        for _ in range(times):
            self.clock.boot += 5
            asyncio.run(self.sync.update())


@pytest.mark.parametrize("error", [-90 * 24 * 3600.0, -30.0, 40.0])
def test_sets_the_clock_from_the_autopilot(error: float) -> None:
    setup = Setup(error)
    setup.update(5)
    status = setup.sync.status()
    assert abs(setup.clock.error) < 0.01
    assert status.source == ClockSource.AUTOPILOT
    assert status.synchronized
    assert status.steps == 1
    assert status.last_step_offset == pytest.approx(-error, abs=0.01)
    assert status.autopilot_offset == pytest.approx(0, abs=0.01)


def test_does_not_step_for_small_differences() -> None:
    setup = Setup(0.7)
    setup.update(5)
    assert setup.clock.error == 0.7
    assert setup.sync.status().source == ClockSource.AUTOPILOT
    assert setup.sync.status().steps == 0


def test_does_not_touch_the_clock_when_ntp_is_synchronized() -> None:
    setup = Setup(-30)
    setup.clock.ntp = True
    setup.update(5)
    status = setup.sync.status()
    assert setup.clock.error == -30
    assert status.source == ClockSource.NTP
    assert status.autopilot_offset == pytest.approx(30, abs=0.01)


def test_waits_for_the_vehicle_to_be_disarmed() -> None:
    setup = Setup(-30)
    setup.vehicle.base_mode = ARMED
    setup.update(5)
    assert setup.clock.error == -30
    assert not setup.sync.status().synchronized
    assert setup.sync.status().autopilot_offset == pytest.approx(30, abs=0.01)
    setup.vehicle.base_mode = 0
    setup.update()
    assert abs(setup.clock.error) < 0.01


@pytest.mark.parametrize(
    "attributes",
    [
        {"fix_type": "GPS_FIX_TYPE_NO_FIX"},
        {"fix_type": "GPS_FIX_TYPE_2D_FIX"},
        {"autopilot_time": 0.0},
        # Time relative to boot, and a GPS week rollover
        {"autopilot_time": 5000.0},
        {"autopilot_time": TRUE_TIME - 1024 * 7 * 24 * 3600},
        # Autopilot stopped, mavlink2rest keeps the last messages
        {"online": False},
    ],
)
def test_ignores_an_unreliable_autopilot_time(attributes: Dict[str, Any]) -> None:
    setup = Setup(-30)
    for name, value in attributes.items():
        setattr(setup.vehicle, name, value)
    setup.update(5)
    assert setup.clock.error == -30
    assert setup.sync.status().source == ClockSource.UNKNOWN


def test_missing_messages() -> None:
    messages = FakeVehicle(FakeClock(0)).messages()
    assert AutopilotSample.from_messages(messages) is not None
    for name in messages:
        assert AutopilotSample.from_messages({key: value for key, value in messages.items() if key != name}) is None


def test_finds_an_autopilot_with_another_system_id() -> None:
    setup = Setup(-30)
    setup.vehicle.system_id = 7
    setup.vehicle.other_vehicles = {"255": {"components": {"190": {"messages": {}}}}}
    setup.update(5)
    assert abs(setup.clock.error) < 0.01


def test_does_not_guess_between_vehicles() -> None:
    setup = Setup(-30)
    setup.vehicle.system_id = 7
    setup.vehicle.other_vehicles = {"2": {"components": {"1": {"messages": setup.vehicle.messages()}}}}
    setup.update(5)
    assert setup.clock.error == -30


def test_survives_without_mavlink2rest() -> None:
    setup = Setup(-30)
    setup.vehicle.other_vehicles = None  # type: ignore[assignment]
    setup.update(5)
    assert setup.clock.error == -30
    assert setup.sync.status().source == ClockSource.UNKNOWN


@pytest.mark.parametrize("updates_before", [0, 1])
def test_does_not_correct_twice_when_someone_else_sets_the_clock(updates_before: int) -> None:
    setup = Setup(-30)
    setup.update(updates_before)
    setup.vehicle.step_after_receiving = 30
    setup.update()
    assert setup.clock.error == 0
    setup.update(5)
    assert setup.clock.error == 0
    assert setup.sync.status().steps == 1


def test_reports_steps_made_by_others() -> None:
    setup = Setup(0)
    setup.update(3)
    setup.vehicle.online = False
    setup.clock.step(-120)
    setup.update()
    status = setup.sync.status()
    assert status.source == ClockSource.UNKNOWN
    assert status.steps == 1
    assert status.last_step_offset == pytest.approx(-120, abs=0.01)
    assert status.last_step_time_since_boot == setup.clock.boot


def test_manual_step() -> None:
    setup = Setup(-600)
    setup.vehicle.online = False
    setup.sync.expect_manual_step()
    setup.clock.step(601)
    setup.update()
    assert setup.sync.status().source == ClockSource.MANUAL
    assert not setup.sync.status().synchronized
    # The time of the GPS is better than the one from a browser
    setup.vehicle.online = True
    setup.clock.step(2)
    setup.update(4)
    assert setup.sync.status().source == ClockSource.AUTOPILOT
    assert abs(setup.clock.error) < 0.01


def test_manual_step_that_never_happened_is_forgotten() -> None:
    setup = Setup(0)
    setup.vehicle.online = False
    setup.sync.expect_manual_step()
    setup.update()
    setup.clock.step(-120)
    setup.update()
    assert setup.sync.status().source == ClockSource.UNKNOWN


def test_reads_the_kernel_clock_state() -> None:
    assert isinstance(SystemClock().is_ntp_synchronized(), bool)
    assert SystemClock().time_since_boot() > 0
