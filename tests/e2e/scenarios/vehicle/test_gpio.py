import time
from collections.abc import Iterator

import pytest
from blueos.core import BlueOS
from features.vehicle import VirtualNavigator
from utils.retry import wait_until

OUTPUT_ENABLE_PIN = 26
LEAK_PIN = 27
LEAK_COOLDOWN_S = 3
LEAK_WARNING_INTERVAL_S = 20
FIRST_WARNING_MS = 21_000


def test_firmware_enables_the_pca9685_outputs(vehicle: BlueOS, simulator: VirtualNavigator) -> None:
    """The firmware drives the output enable pin low once at start and never disables the outputs afterwards, so
    the target has no thrust cut to model"""
    del vehicle
    output = simulator.gpio_output(OUTPUT_ENABLE_PIN)
    assert output == {"output": True, "set": False, "clear": True}, output


@pytest.fixture(name="leak_sensor", scope="module")
def leak_sensor_fixture(vehicle: BlueOS, simulator: VirtualNavigator) -> Iterator[None]:
    """The leak input is off in the firmware until a pin is set, and it reads the pin at start"""
    simulator.set_gpio_input(LEAK_PIN, False)
    original = vehicle.mavlink.param("LEAK1_PIN")
    try:
        vehicle.mavlink.set_param("LEAK1_PIN", LEAK_PIN)
        vehicle.restart_firmware()
        yield
    finally:
        simulator.set_gpio_input(LEAK_PIN, False)
        # The firmware reads the pin at its next start
        vehicle.mavlink.set_param("LEAK1_PIN", original)


def leak_warning_within(vehicle: BlueOS, seconds: float) -> bool:
    """Whether a new status text, the leak warning, arrives within the time"""
    deadline = time.monotonic() + seconds
    count = vehicle.mavlink.count("STATUSTEXT")
    while time.monotonic() < deadline:
        time.sleep(0.2)
        if (now := vehicle.mavlink.count("STATUSTEXT")) != count:
            count = now
            if "leak" in "".join(vehicle.mavlink.message("STATUSTEXT")["text"]).lower():
                return True
    return False


@pytest.mark.usefixtures("leak_sensor")
def test_leak_input_is_reported(vehicle: BlueOS, simulator: VirtualNavigator) -> None:
    def uptime_ms() -> int:
        uptime: int = vehicle.mavlink.message("SYSTEM_TIME")["time_boot_ms"]
        return uptime

    # The firmware warns at most every 20 s, counted from its start, and that holds for a dry input too
    def old_enough() -> None:
        assert uptime_ms() > FIRST_WARNING_MS

    wait_until(old_enough, 60, interval=1, errors=(AssertionError,), description="uptime")
    assert not leak_warning_within(vehicle, LEAK_WARNING_INTERVAL_S + 2), "the dry input was reported as a leak"

    simulator.set_gpio_input(LEAK_PIN, True)
    assert leak_warning_within(vehicle, LEAK_WARNING_INTERVAL_S + 5), "the leak was not reported"

    # The warning repeats every 20 s while the input is high, and the firmware keeps the leak 3 s after it ends
    simulator.set_gpio_input(LEAK_PIN, False)
    time.sleep(LEAK_COOLDOWN_S + 1)
    assert not leak_warning_within(vehicle, LEAK_WARNING_INTERVAL_S + 2), "the leak was reported after it ended"

    simulator.set_gpio_input(LEAK_PIN, True)
    assert leak_warning_within(vehicle, LEAK_WARNING_INTERVAL_S + 5), "the second leak was not reported"
