import time

import pytest
from blueos.core import BlueOS
from features.vehicle import VirtualNavigator
from scenarios.vehicle.conftest import drive_forward


@pytest.mark.usefixtures("armed")
def test_motors_change_pwm_and_the_vehicle_moves(vehicle: BlueOS, simulator: VirtualNavigator) -> None:
    drive_forward(vehicle, simulator)


def mean(values: list[float]) -> float:
    return sum(values) / len(values)


def pressures(
    vehicle: BlueOS, simulator: VirtualNavigator, seconds: float, **controls: int
) -> list[tuple[float, float]]:
    """Pairs of the pressure the firmware reads from the water sensor (the first barometer measures air) and the
    simulator's own, taken at the same time"""
    samples: list[tuple[float, float]] = []
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        vehicle.mavlink.manual_control(**controls)
        samples.append((vehicle.mavlink.message("SCALED_PRESSURE2")["press_abs"], simulator.truth()["pressure"]))
        time.sleep(0.1)
    return samples


@pytest.mark.usefixtures("armed")
def test_depth_changes_when_the_vehicle_dives(vehicle: BlueOS, simulator: VirtualNavigator) -> None:
    before = pressures(vehicle, simulator, 3)
    dive = pressures(vehicle, simulator, 10, z=0)
    firmware = mean([pair[0] for pair in dive[-10:]]) - mean([pair[0] for pair in before])
    simulated = mean([pair[1] for pair in dive[-10:]]) - mean([pair[1] for pair in before])
    assert simulated > 10, dive
    assert abs(firmware / simulated - 1) < 0.1, dive
