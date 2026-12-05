import pytest
from blueos.core import BlueOS
from features.vehicle import VirtualNavigator
from scenarios.vehicle.conftest import (
    ATTITUDE_TOLERANCE,
    drive_forward,
    wait_for_healthy_sensors,
)
from utils.retry import wait_until


@pytest.fixture(name="restarted", scope="module")
def restarted_fixture(vehicle: BlueOS) -> None:
    vehicle.restart_firmware()


@pytest.mark.usefixtures("restarted")
def test_sensors_are_healthy_after_a_restart(vehicle: BlueOS) -> None:
    wait_for_healthy_sensors(vehicle)


@pytest.mark.usefixtures("restarted", "armed")
def test_simulator_drives_the_firmware_after_a_restart(vehicle: BlueOS, simulator: VirtualNavigator) -> None:
    def attitude_agrees() -> None:
        # The vehicle disarms when the pilot input stops
        vehicle.mavlink.hold(1)
        attitude, truth = vehicle.mavlink.message("ATTITUDE"), simulator.truth()
        assert abs(attitude["roll"] - truth["roll"]) < ATTITUDE_TOLERANCE, (attitude, truth)
        assert abs(attitude["pitch"] - truth["pitch"]) < ATTITUDE_TOLERANCE, (attitude, truth)

    wait_until(attitude_agrees, 60, interval=0, errors=(AssertionError,), description="the attitude")
    drive_forward(vehicle, simulator)
