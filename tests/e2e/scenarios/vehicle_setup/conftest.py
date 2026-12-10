import logging
from collections.abc import Callable, Iterator

import pytest
from blueos.core import BlueOS
from blueos.mavlink import COMPASS_PRIORITIES
from utils.retry import wait_until

SITL_BOOT_TIMEOUT_S = 300
SITL_POLL_INTERVAL_S = 5
# BlueOS's SITL runs ArduSub
SITL_VEHICLE_TYPE = "Submarine"
logger = logging.getLogger(__name__)


def wait_sitl(blueos: BlueOS) -> None:
    def running() -> None:
        if (vehicle_type := blueos.ardupilot.vehicle_type()) != SITL_VEHICLE_TYPE:
            raise RuntimeError(f"vehicle type is {vehicle_type}")
        blueos.mavlink.parameter("COMPASS_PRIO1_ID", timeout=10)

    wait_until(
        running,
        SITL_BOOT_TIMEOUT_S,
        interval=SITL_POLL_INTERVAL_S,
        errors=(OSError, RuntimeError),
        description="SITL vehicle",
    )


def restart(blueos: BlueOS) -> None:
    logger.info("restarting the autopilot")
    blueos.ardupilot.restart()
    wait_sitl(blueos)


@pytest.fixture(name="sitl", scope="module", autouse=True)
def sitl_fixture(blueos: BlueOS) -> Iterator[None]:
    blueos.ardupilot.wait_ready()
    original = blueos.ardupilot.board()
    try:
        if original is None or original["name"] != "SITL":
            boards = {board["name"]: board for board in blueos.ardupilot.available_boards()}
            logger.info("changing the board from %s to SITL", original and original["name"])
            blueos.ardupilot.set_board(boards["SITL"])
        wait_sitl(blueos)
        priorities = {name: blueos.mavlink.parameter(name) for name in COMPASS_PRIORITIES}
        yield
        if changed := {name: value for name, value in priorities.items() if blueos.mavlink.parameter(name) != value}:
            logger.info("restoring %s", changed)
            for name, value in changed.items():
                blueos.mavlink.set_parameter(name, value)
            restart(blueos)
    finally:
        if original is None:
            # Keeps SITL from running for the rest of the session, and from starting again with the core
            logger.info("stopping the autopilot, no board was running")
            blueos.ardupilot.stop()
        elif original["name"] != "SITL":
            logger.info("restoring the %s board", original["name"])
            blueos.ardupilot.set_board(original)


@pytest.fixture(name="restart_autopilot")
def restart_autopilot_fixture(blueos: BlueOS) -> Callable[[], None]:
    return lambda: restart(blueos)
