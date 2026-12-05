import json
import logging
from pathlib import Path

import pytest
from blueos.core import BlueOS
from blueos.dataflash import health_stats, loop_stats
from features.vehicle import VirtualNavigator
from scenarios.vehicle.conftest import armed_vehicle

ARMED_SECONDS = 45
NOMINAL_LOOP_RATE_HZ = 200
# The loop numbers measure the rig and the runner more than BlueOS, so only the errors are a hard limit and the rate
# has a loose floor that shows the rig works. The other numbers are logged and written to loop-stats.json as data
MIN_LOOP_RATE_FRACTION = 0.5
logger = logging.getLogger(__name__)


@pytest.fixture(name="flight_log", scope="module")
def flight_log_fixture(vehicle: BlueOS, simulator: VirtualNavigator, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The dataflash log of one armed flight, which the timing and the health tests read"""
    before = {log.name for log in simulator.copy_firmware_logs(tmp_path_factory.mktemp("firmware-logs-before"))}
    with armed_vehicle(vehicle):
        vehicle.mavlink.hold(ARMED_SECONDS)
    vehicle.mavlink.hold(3)
    logs = simulator.copy_firmware_logs(tmp_path_factory.mktemp("firmware-logs"))
    new = [log for log in logs if log.name not in before]
    assert new, f"the flight wrote no new log, there are {[log.name for log in logs]}"
    return new[-1]


def test_firmware_loop_runs_without_errors(flight_log: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    stats = loop_stats(flight_log)
    (tmp_path_factory.getbasetemp() / "loop-stats.json").write_text(json.dumps(stats, indent=2))
    logger.info("loop stats: %s", json.dumps(stats))
    assert stats["errors"] == 0, stats
    assert stats["loop_rate_hz_min"] >= NOMINAL_LOOP_RATE_HZ * MIN_LOOP_RATE_FRACTION, stats


def test_barometers_stay_healthy(flight_log: Path) -> None:
    stats = health_stats(flight_log)
    logger.info("health stats: %s", json.dumps(stats))
    assert stats["baro_errors"] == 0, stats
    assert not any(stats["unhealthy_baro_records"].values()), stats
