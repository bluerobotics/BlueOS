import logging
from collections.abc import Callable, Iterator

import pytest
from blueos.core import BlueOS
from utils.retry import wait_until

PRIORITIES = [f"COMPASS_PRIO{index}_ID" for index in range(1, 4)]
logger = logging.getLogger(__name__)


def wait_sitl(blueos: BlueOS) -> None:
    def running() -> None:
        if (vehicle_type := blueos.ardupilot.vehicle_type()) != "Submarine":
            raise RuntimeError(f"vehicle type is {vehicle_type}")
        blueos.mavlink.parameter("COMPASS_PRIO1_ID", timeout=10)

    wait_until(running, 300, interval=5, errors=(OSError, RuntimeError), description="SITL vehicle")


def restart(blueos: BlueOS) -> None:
    logger.info("restarting the autopilot")
    blueos.ardupilot.restart()
    wait_sitl(blueos)


@pytest.fixture(name="sitl", scope="module", autouse=True)
def sitl_fixture(blueos: BlueOS) -> Iterator[None]:
    blueos.ardupilot.wait_ready()
    original = blueos.ardupilot.board()
    if original is None or original["name"] != "SITL":
        boards = {board["name"]: board for board in blueos.ardupilot.available_boards()}
        logger.info("changing the board from %s to SITL", original and original["name"])
        blueos.ardupilot.set_board(boards["SITL"])
    wait_sitl(blueos)
    priorities = {name: blueos.mavlink.parameter(name) for name in PRIORITIES}
    yield
    if changed := {name: value for name, value in priorities.items() if blueos.mavlink.parameter(name) != value}:
        logger.info("restoring %s", changed)
        for name, value in changed.items():
            blueos.mavlink.set_parameter(name, value)
        restart(blueos)
    if original is not None and original["name"] != "SITL":
        logger.info("restoring the %s board", original["name"])
        blueos.ardupilot.set_board(original)


@pytest.fixture(name="restart_autopilot")
def restart_autopilot_fixture(blueos: BlueOS) -> Callable[[], None]:
    return lambda: restart(blueos)
