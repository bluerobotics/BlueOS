import math

import pytest
from blueos.core import BlueOS
from features.vehicle import VirtualNavigator
from scenarios.vehicle.conftest import ATTITUDE_TOLERANCE, wait_for_healthy_sensors

# The firmware has no position, so its yaw is relative to magnetic north. Measured at the SITL home: 0.2000 rad
DECLINATION = 0.2


def wrap(angle: float) -> float:
    return (angle + math.pi) % (2 * math.pi) - math.pi


def test_sensors_become_present_and_healthy(vehicle: BlueOS) -> None:
    wait_for_healthy_sensors(vehicle)


@pytest.mark.parametrize("axis", ["roll", "pitch", "yaw"])
def test_attitude_matches_the_simulator(vehicle: BlueOS, simulator: VirtualNavigator, axis: str) -> None:
    attitude, truth = vehicle.mavlink.message("ATTITUDE"), simulator.truth()
    expected = truth[axis] - (DECLINATION if axis == "yaw" else 0)
    assert abs(wrap(attitude[axis] - expected)) < ATTITUDE_TOLERANCE, (attitude, truth)


@pytest.mark.parametrize("message", ["SCALED_PRESSURE", "SCALED_PRESSURE2"])
def test_pressure_is_sane(vehicle: BlueOS, message: str) -> None:
    pressure = vehicle.mavlink.message(message)["press_abs"]
    assert 900 < pressure < 1200, pressure
