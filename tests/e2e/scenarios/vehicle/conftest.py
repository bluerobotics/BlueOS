import contextlib
import math
import os
import time
from collections.abc import Iterator

import pytest
from blueos.core import BlueOS
from features.vehicle import VirtualNavigator
from scenarios.conftest import feature_or_skip
from targets.target import Target
from utils.retry import wait_until

# ardupilot_manager can miss the first start of the firmware while BlueOS is still starting, a restart fixes it
RESTART_AFTER = 240
FIRMWARE_TIMEOUT = 480
THRUSTERS = range(8)
METERS_PER_DEGREE = 111_320
# MAV_SYS_STATUS_SENSOR_*
GYRO, ACCEL, MAG, ABSOLUTE_PRESSURE, BATTERY = 0x1, 0x2, 0x4, 0x8, 0x2000000
ATTITUDE_TOLERANCE = math.radians(3)


def wait_for_healthy_sensors(vehicle: BlueOS) -> None:
    def all_healthy() -> None:
        status = vehicle.mavlink.message("SYS_STATUS")
        present = status["onboard_control_sensors_present"]["bits"]
        health = status["onboard_control_sensors_health"]["bits"]
        sensors = {"gyro": GYRO, "accel": ACCEL, "mag": MAG, "baro": ABSOLUTE_PRESSURE, "battery": BATTERY}
        problems = {
            name: "missing" if not present & bit else "unhealthy"
            for name, bit in sensors.items()
            if not present & health & bit
        }
        assert not problems, f"{problems}, present {present:#x}, health {health:#x}"

    # The barometer needs about 15 s to calibrate
    wait_until(all_healthy, 90, interval=2, errors=(AssertionError,), description="the sensors being healthy")


def distance_m(before: dict[str, float], after: dict[str, float]) -> float:
    north = (after["lat"] - before["lat"]) * METERS_PER_DEGREE
    east = (after["lon"] - before["lon"]) * METERS_PER_DEGREE * math.cos(math.radians(before["lat"]))
    return math.hypot(north, east)


def drive_forward(vehicle: BlueOS, simulator: VirtualNavigator) -> None:
    """Drives an armed vehicle forward and checks that the motors got other pulses and the simulated vehicle moved"""
    vehicle.mavlink.hold(2)
    rest = [simulator.pwm_us(channel) for channel in THRUSTERS]
    before = simulator.truth()
    vehicle.mavlink.hold(5, x=500)
    driven = [simulator.pwm_us(channel) for channel in THRUSTERS]
    after = simulator.truth()
    assert max(abs(a - b) for a, b in zip(driven, rest)) >= 50, (rest, driven)
    assert distance_m(before, after) > 0.1, (before, after)


@pytest.fixture(name="simulator", scope="session")
def simulator_fixture(target: Target) -> VirtualNavigator:
    return feature_or_skip(target, VirtualNavigator)


@pytest.fixture(name="vehicle", scope="session")
def vehicle_fixture(simulator: VirtualNavigator, blueos: BlueOS) -> BlueOS:
    """BlueOS with the firmware running and its sensors delivering data"""
    del simulator
    restarted = False
    # Boards with newer chips need a newer firmware than the stable one BlueOS installs
    if url := os.environ.get("E2E_FIRMWARE_URL"):
        blueos.ardupilot.install_firmware_from_url(url)

    def firmware_running() -> None:
        nonlocal restarted
        try:
            # mavlink2rest keeps the last message of a firmware that stopped, so the count must grow
            count = blueos.mavlink.count("SYS_STATUS")
            time.sleep(2)
            assert blueos.mavlink.count("SYS_STATUS") > count, "SYS_STATUS does not update"
        except (AssertionError, OSError, RuntimeError):
            if not restarted and time.monotonic() - started > RESTART_AFTER:
                blueos.ardupilot.restart()
                restarted = True
            raise

    started = time.monotonic()
    wait_until(
        firmware_running, FIRMWARE_TIMEOUT, errors=(AssertionError, OSError, RuntimeError), description="the firmware"
    )
    # The simulated water is 1.024 kg/l, ArduSub assumes 1.0 for the depth
    blueos.mavlink.set_param("BARO_SPEC_GRAV", 1.024)
    return blueos


@contextlib.contextmanager
def armed_vehicle(vehicle: BlueOS) -> Iterator[None]:
    def is_armed() -> None:
        # Arming needs the pilot input to have started, and the vehicle disarms when it stops
        vehicle.mavlink.hold(1)
        vehicle.mavlink.arm()
        if not vehicle.mavlink.armed():
            # The message raises RuntimeError when the firmware sent no text yet, and that must not hide the cause
            try:
                text = vehicle.mavlink.message("STATUSTEXT")
            except (OSError, RuntimeError) as error:
                text = {"error": str(error)}
            raise AssertionError(f"not armed, last text: {text}")

    wait_until(
        is_armed, 60, interval=2, errors=(AssertionError, OSError, RuntimeError), description="the vehicle arming"
    )
    try:
        yield
    finally:
        vehicle.mavlink.disarm()


@pytest.fixture(name="armed")
def armed_fixture(vehicle: BlueOS) -> Iterator[None]:
    with armed_vehicle(vehicle):
        yield
