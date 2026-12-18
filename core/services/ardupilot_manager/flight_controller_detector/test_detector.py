import asyncio
import errno
import os
import shutil
import time
from pathlib import Path
from types import SimpleNamespace
from typing import List, Optional

import flight_controller_detector.Detector as detector_module
import pytest
import serial
from conftest import FakePort, FakeProbes, open_by_process
from flight_controller_detector import mavlink_board_id, serial_identification
from flight_controller_detector.Detector import Detector
from flight_controller_detector.serial_identification import (
    SerialPortBusy,
    is_bootloader_product,
    is_plausible_autopilot,
    port_holder_pid,
    serial_platform_name,
)
from typedefs import FlightController, FlightControllerFlags, Platform, PlatformType

pytestmark = pytest.mark.asyncio

REAL_ASK_BOOTLOADER = Detector._ask_bootloader_for_board_id_sync
# Stands in for the port's tty, the holder scan matches the character device an open fd points to
CHARACTER_DEVICE = "/dev/null"


async def detect(*known_boards: FlightController) -> List[FlightController]:
    Detector.invalidate_caches()
    boards: List[FlightController] = await Detector.detect_serial_flight_controllers(tuple(known_boards))
    return boards


async def test_non_usb_ports_are_never_probed(probes: FakeProbes) -> None:
    probes.ports = [
        FakePort("/dev/ttyAMA0", vid=None, pid=None, usb_device_path=None, serial_number=None, location=None),
        FakePort("/dev/ttyS0", vid=None, pid=None, usb_device_path=None, serial_number=None, location=None),
        FakePort("/dev/rfcomm0", vid=None, pid=None, usb_device_path=None, serial_number=None, location=None),
    ]
    probes.mavlink = {port.device: 1 for port in probes.ports}
    assert not await detect()
    assert not probes.probed


async def test_unrelated_usb_devices_are_not_probed(probes: FakeProbes) -> None:
    probes.ports = [
        FakePort("/dev/ttyUSB0", product="FT232R USB UART", manufacturer="FTDI", vid=0x0403, pid=0x6001),
        FakePort(
            "/dev/ttyACM1",
            product="Arduino Uno",
            manufacturer="Arduino (www.arduino.cc)",
            vid=0x2341,
            pid=0x0043,
            usb_device_path="/sys/devices/usb1/1-3",
        ),
        FakePort(
            "/dev/ttyACM0",
            product="CUAV CAN Babel",
            manufacturer="CUAV",
            vid=0x0483,
            usb_device_path="/sys/devices/usb1/1-2",
        ),
    ]
    probes.mavlink = {port.device: 1 for port in probes.ports}
    assert not await detect()
    assert not probes.probed


async def test_composite_device_is_probed_once(probes: FakeProbes) -> None:
    probes.ports = [
        FakePort("/dev/ttyACM1", product="CubeOrange", location="1-1:1.2"),
        FakePort("/dev/ttyACM0", product="CubeOrange", location="1-1:1.0"),
    ]
    probes.mavlink = {"/dev/ttyACM0": 140, "/dev/ttyACM1": 140}
    boards = await detect()
    assert [board.path for board in boards] == ["/dev/ttyACM0"]
    assert probes.probed == ["/dev/ttyACM0"]


async def test_composite_device_tries_next_interface(probes: FakeProbes) -> None:
    probes.ports = [
        FakePort("/dev/ttyACM0", product="CubeOrange", location="1-1:1.0"),
        FakePort("/dev/ttyACM1", product="CubeOrange", location="1-1:1.2"),
    ]
    probes.mavlink = {"/dev/ttyACM1": 140}
    boards = await detect()
    assert [board.path for board in boards] == ["/dev/ttyACM1"]
    assert probes.probed == ["/dev/ttyACM0", "/dev/ttyACM1"]


async def test_known_running_board_is_reused_without_probing(probes: FakeProbes) -> None:
    running = FlightController(
        name="CubeOrange",
        platform=Platform(name="CubeOrange", platform_type=PlatformType.Serial),
        path="/dev/ttyACM0",
        ardupilot_board_id=140,
    )
    probes.ports = [FakePort("/dev/ttyACM0", product="CubeOrange")]
    assert await detect(running) == [running]
    assert not probes.probed


async def test_known_board_is_reused_while_the_same_device_is_on_its_path(probes: FakeProbes) -> None:
    probes.ports = [FakePort("/dev/ttyACM0", product="CubeOrange")]
    probes.mavlink = {"/dev/ttyACM0": 140}
    (running,) = await detect()
    probes.probed.clear()

    # The router now holds the port, the identity recorded by the first probe must survive cache invalidation
    probes.mavlink = {}
    assert await detect(running) == [running]
    assert not probes.probed


async def test_known_board_is_not_reused_for_another_device_on_its_path(probes: FakeProbes) -> None:
    probes.ports = [FakePort("/dev/ttyACM0", product="CubeOrange")]
    probes.mavlink = {"/dev/ttyACM0": 140}
    (running,) = await detect()
    probes.probed.clear()

    probes.ports = [
        FakePort(
            "/dev/ttyACM0", product="MatekH743", vid=0x1209, pid=0x5740, serial_number="9999", manufacturer="ArduPilot"
        )
    ]
    probes.mavlink = {"/dev/ttyACM0": 1013}
    (board,) = await detect(running)
    assert board.ardupilot_board_id == 1013
    assert board.platform.name == "MatekH743"
    assert probes.probed == ["/dev/ttyACM0"]


async def test_known_board_is_probed_again_after_flashing_another_build(probes: FakeProbes) -> None:
    probes.ports = [FakePort("/dev/ttyACM0", product="Pixhawk1", manufacturer="ArduPilot")]
    probes.mavlink = {"/dev/ttyACM0": 9}
    (running,) = await detect()
    probes.probed.clear()

    # Same hardware, VID/PID and MCU serial number, only the USB strings of the build change
    probes.ports = [FakePort("/dev/ttyACM0", product="fmuv3", manufacturer="ArduPilot")]
    (board,) = await detect(running)
    assert board.platform.name == "fmuv3"
    assert probes.probed == ["/dev/ttyACM0"]


async def test_paused_probing_reuses_last_detection(probes: FakeProbes) -> None:
    probes.ports = [
        FakePort("/dev/ttyACM0", product="CubeOrange"),
        FakePort("/dev/ttyACM1", product="MatekH743-BL", usb_device_path="/sys/devices/usb1/1-2"),
    ]
    probes.mavlink = {"/dev/ttyACM0": 140}
    probes.bootloader = {"/dev/ttyACM1": 1013}
    boards = await detect()
    assert len(boards) == 2
    probes.probed.clear()

    with Detector.pause_probing():
        assert Detector.is_probing_paused()
        assert await detect() == boards
    assert not probes.probed
    assert not Detector.is_probing_paused()

    await detect()
    assert sorted(probes.probed) == ["/dev/ttyACM0", "/dev/ttyACM1"]


async def test_paused_probing_without_previous_detection(probes: FakeProbes) -> None:
    probes.ports = [FakePort("/dev/ttyACM0", product="CubeOrange-BL")]
    probes.bootloader = {"/dev/ttyACM0": 140}
    with Detector.pause_probing():
        assert not await detect()
    assert not probes.probed


async def test_pause_stops_probe_pass_in_flight(probes: FakeProbes, monkeypatch: pytest.MonkeyPatch) -> None:
    probes.ports = [
        FakePort("/dev/ttyACM0", product="CubeOrange"),
        FakePort("/dev/ttyACM1", product="MatekH743", usb_device_path="/sys/devices/usb1/1-2"),
    ]
    probes.mavlink = {"/dev/ttyACM0": 140, "/dev/ttyACM1": 1013}
    previous = await detect()
    probes.probed.clear()

    first_probe_started = asyncio.Event()
    release_first_probe = asyncio.Event()
    get_board_id = probes.get_board_id

    async def slow_get_board_id(device: str) -> Optional[int]:
        first_probe_started.set()
        await release_first_probe.wait()
        return await get_board_id(device)

    monkeypatch.setattr(detector_module, "get_board_id", slow_get_board_id)
    detection = asyncio.create_task(detect())
    await first_probe_started.wait()

    with Detector.pause_probing():
        idle = asyncio.create_task(Detector.wait_for_idle())
        await asyncio.sleep(0.01)
        assert not idle.done(), "the probe in flight still holds the port"
        release_first_probe.set()
        await idle
        assert await detection == previous
        assert probes.probed == ["/dev/ttyACM0"], "no port must be opened once paused"


async def test_wait_for_idle_returns_when_not_probing(probes: FakeProbes) -> None:
    with Detector.pause_probing():
        await asyncio.wait_for(Detector.wait_for_idle(), timeout=1)
    assert not probes.probed


async def test_probing_pause_is_released_on_errors(probes: FakeProbes) -> None:
    with pytest.raises(RuntimeError):
        with Detector.pause_probing():
            with Detector.pause_probing():
                raise RuntimeError("flash failed")
    assert not Detector.is_probing_paused()
    assert not probes.probed


async def test_known_board_is_not_reported_when_port_disappears(probes: FakeProbes) -> None:
    running = FlightController(
        name="CubeOrange",
        platform=Platform(name="CubeOrange", platform_type=PlatformType.Serial),
        path="/dev/ttyACM0",
        ardupilot_board_id=140,
    )
    probes.ports = [FakePort("/dev/ttyACM1", product="Other", vid=0x1234)]
    assert not await detect(running)
    assert not probes.probed


async def test_failing_probe_does_not_break_detection(probes: FakeProbes, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken_serial(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("not a bootloader")

    monkeypatch.setattr(Detector, "_ask_bootloader_for_board_id_sync", REAL_ASK_BOOTLOADER)
    monkeypatch.setattr(serial, "Serial", broken_serial)
    probes.ports = [
        FakePort("/dev/ttyACM0", product="Weird-BL"),
        FakePort("/dev/ttyACM1", product="MatekH743", usb_device_path="/sys/devices/usb1/1-2"),
    ]
    probes.mavlink = {"/dev/ttyACM1": 1013}
    boards = await detect()
    assert [board.path for board in boards] == ["/dev/ttyACM1"]


async def test_bootloader_port_uses_manifest_platform(probes: FakeProbes) -> None:
    probes.ports = [FakePort("/dev/ttyACM0", product="MatekH743-BL", manufacturer="ArduPilot")]
    probes.bootloader = {"/dev/ttyACM0": 1013}
    (board,) = await detect()
    assert board.name == "MatekH743-BL"
    assert board.platform == Platform(name="MatekH743", platform_type=PlatformType.Serial)
    assert board.ardupilot_board_id == 1013
    assert board.flags == [FlightControllerFlags.is_bootloader]


async def test_legacy_px4_products_use_legacy_platform(probes: FakeProbes) -> None:
    probes.ports = [
        FakePort("/dev/ttyACM0", product="PX4 FMU v2.x", manufacturer="3D Robotics", vid=0x26AC),
        FakePort("/dev/ttyACM1", product="PX4 BL FMU v2.x", vid=0x26AC, usb_device_path="/sys/devices/usb1/1-2"),
    ]
    probes.mavlink = {"/dev/ttyACM0": 9}
    probes.bootloader = {"/dev/ttyACM1": 255}
    app, bootloader = await detect()
    assert app.platform == Platform(name="Pixhawk1", platform_type=PlatformType.Serial)
    assert bootloader.platform == app.platform
    assert bootloader.ardupilot_board_id == 9
    assert FlightControllerFlags.is_bootloader in bootloader.flags


async def test_px4_firmware_has_no_ardupilot_board_id(probes: FakeProbes) -> None:
    probes.ports = [FakePort("/dev/ttyACM0", product="PX4 FMU v6C.x", manufacturer="Auterion", vid=0x3185)]
    probes.mavlink = {"/dev/ttyACM0": 0}
    (board,) = await detect()
    assert board.platform == Platform(name="Pixhawk6C", platform_type=PlatformType.Serial)
    assert board.ardupilot_board_id is None


async def test_port_without_board_id_is_skipped(probes: FakeProbes) -> None:
    probes.ports = [FakePort("/dev/ttyACM0", product="CubeOrange")]
    assert not await detect()
    assert probes.probed == ["/dev/ttyACM0"]


async def redetect() -> List[FlightController]:
    """Detect again, dropping only the detection list cache."""
    Detector.invalidate_detection()
    boards: List[FlightController] = await Detector.detect_serial_flight_controllers(())
    return boards


def age_ports() -> None:
    for key in Detector._first_seen:
        Detector._first_seen[key] -= detector_module.NEW_PORT_SECONDS + 1


async def test_ports_without_board_are_not_probed_again(probes: FakeProbes) -> None:
    probes.ports = [FakePort("/dev/ttyACM0", product="CubeOrange")]
    assert not await redetect()
    age_ports()
    assert not await redetect()
    assert not await redetect()
    assert probes.probed == ["/dev/ttyACM0"] * 2

    Detector.invalidate_caches()
    assert not await redetect()
    assert probes.probed == ["/dev/ttyACM0"] * 2


# Without a USB serial number the board is only known by the identity of the device last probed on its path
@pytest.mark.parametrize("serial_number", ["1234", None])
async def test_invalidate_caches_probes_again_ports_that_had_a_board(
    probes: FakeProbes, serial_number: Optional[str]
) -> None:
    probes.ports = [
        FakePort("/dev/ttyACM0", product="CubeOrange", serial_number=serial_number),
        FakePort(
            "/dev/ttyACM1",
            product="STM32 VCP",
            vid=0x0483,
            serial_number="5678",
            usb_device_path="/sys/devices/usb1/1-2",
        ),
    ]
    probes.mavlink = {"/dev/ttyACM0": 140}
    assert len(await redetect()) == 1

    # The board reboots behind a USB-serial adapter, it stays on USB and takes longer than NEW_PORT_SECONDS to answer
    probes.mavlink = {}
    Detector.invalidate_caches()
    assert not await redetect()
    age_ports()
    assert not await redetect()
    assert {device for device, _identity in Detector._no_board_cache} == {"/dev/ttyACM0", "/dev/ttyACM1"}
    probes.probed.clear()

    probes.mavlink = {"/dev/ttyACM0": 140}
    Detector.invalidate_caches()
    assert len(await redetect()) == 1
    assert probes.probed == ["/dev/ttyACM0"]
    assert {device for device, _identity in Detector._no_board_cache} == {"/dev/ttyACM1"}


async def test_invalidate_caches_probes_again_ports_with_the_serial_number_of_a_board(probes: FakeProbes) -> None:
    probes.ports = [FakePort("/dev/ttyACM0", product="CubeOrange-BL")]
    probes.bootloader = {"/dev/ttyACM0": 140}
    assert len(await redetect()) == 1

    # Its firmware, on the same MCU serial number, boots too slowly to answer before NEW_PORT_SECONDS
    probes.ports = [FakePort("/dev/ttyACM0", product="CubeOrange")]
    assert not await redetect()
    age_ports()
    assert not await redetect()
    assert Detector._no_board_cache

    probes.mavlink = {"/dev/ttyACM0": 140}
    Detector.invalidate_caches()
    assert len(await redetect()) == 1


async def test_new_ports_are_probed_until_their_board_boots(probes: FakeProbes) -> None:
    probes.ports = [FakePort("/dev/ttyACM0", product="CubeOrange")]
    assert not await redetect()
    assert not await redetect()
    probes.mavlink = {"/dev/ttyACM0": 140}
    assert len(await redetect()) == 1
    assert probes.probed == ["/dev/ttyACM0"] * 3


async def test_invalidate_detection_keeps_ports_without_board(probes: FakeProbes) -> None:
    probes.ports = [FakePort("/dev/ttyACM0", product="CubeOrange")]
    assert not await redetect()
    age_ports()
    assert not await redetect()
    probes.mavlink = {"/dev/ttyACM0": 140}
    Detector.invalidate_detection()
    assert not await Detector.detect_serial_flight_controllers(())
    assert probes.probed == ["/dev/ttyACM0"] * 2


async def test_ports_without_board_are_probed_again_once_replugged(probes: FakeProbes) -> None:
    port = FakePort("/dev/ttyACM0", product="CubeOrange")
    probes.ports = [port]
    assert not await redetect()
    age_ports()
    assert not await redetect()

    probes.ports = []
    assert not await redetect()
    probes.ports = [port]
    probes.mavlink = {"/dev/ttyACM0": 140}
    assert len(await redetect()) == 1
    assert probes.probed == ["/dev/ttyACM0"] * 3


async def test_ports_without_board_are_probed_again_when_the_device_changes(probes: FakeProbes) -> None:
    probes.ports = [FakePort("/dev/ttyACM0", product="CubeOrange-BL")]
    assert not await redetect()
    age_ports()
    assert not await redetect()

    probes.ports = [FakePort("/dev/ttyACM0", product="CubeOrange")]
    probes.mavlink = {"/dev/ttyACM0": 140}
    assert len(await redetect()) == 1


async def test_ports_without_board_are_not_probed_again_after_a_while(
    probes: FakeProbes, monkeypatch: pytest.MonkeyPatch
) -> None:
    probes.ports = [FakePort("/dev/ttyACM0", product="CubeOrange")]
    assert not await redetect()
    age_ports()
    assert not await redetect()
    assert probes.probed == ["/dev/ttyACM0"] * 2

    later = time.monotonic() + 3600
    monkeypatch.setattr(detector_module, "time", SimpleNamespace(monotonic=lambda: later))
    assert not await redetect()
    assert probes.probed == ["/dev/ttyACM0"] * 2


async def test_detected_boards_are_not_probed_again(probes: FakeProbes) -> None:
    probes.ports = [FakePort("/dev/ttyACM0", product="CubeOrange")]
    probes.mavlink = {"/dev/ttyACM0": 140}
    (board,) = await redetect()
    probes.mavlink = {}
    assert await redetect() == [board]
    assert await redetect() == [board]
    assert probes.probed == ["/dev/ttyACM0"]

    Detector.invalidate_caches()
    assert not await redetect()
    assert probes.probed == ["/dev/ttyACM0"] * 2


async def test_detected_boards_are_probed_again_once_replugged(probes: FakeProbes) -> None:
    port = FakePort("/dev/ttyACM0", product="CubeOrange")
    probes.ports = [port]
    probes.mavlink = {"/dev/ttyACM0": 140}
    assert len(await redetect()) == 1

    probes.ports = []
    assert not await redetect()
    assert not Detector._detected_boards
    probes.ports = [port]
    assert len(await redetect()) == 1
    assert probes.probed == ["/dev/ttyACM0"] * 2


async def test_detected_boards_are_probed_again_after_flashing_another_build(probes: FakeProbes) -> None:
    probes.ports = [FakePort("/dev/ttyACM0", product="Pixhawk1", manufacturer="ArduPilot")]
    probes.mavlink = {"/dev/ttyACM0": 9}
    assert len(await redetect()) == 1

    probes.ports = [FakePort("/dev/ttyACM0", product="fmuv3", manufacturer="ArduPilot")]
    (board,) = await redetect()
    assert board.platform.name == "fmuv3"
    assert probes.probed == ["/dev/ttyACM0"] * 2


async def test_detected_bootloaders_are_not_kept(probes: FakeProbes) -> None:
    probes.ports = [FakePort("/dev/ttyACM0", product="CubeOrange-BL")]
    probes.bootloader = {"/dev/ttyACM0": 140}
    assert len(await redetect()) == 1
    assert not Detector._detected_boards


@pytest.mark.parametrize(
    "product, is_bootloader",
    [
        ("MatekH743-BL", True),
        ("CubeOrange BL", True),
        ("CubeOrange+-BL", True),
        ("MatekH743-BL-v10", True),
        ("MatekH743-Secure-BL-v10", True),
        ("PX4 BL FMU v2.x", True),
        ("PX4 BL FMU v6X.x", True),
        ("MatekH743", False),
        ("PX4 FMU v5.x", False),
        ("BLHeli32 4in1 ESC", False),
        ("BLHeli_S passthrough", False),
        ("Nordic BLE Dongle", False),
        ("ESP32-BLE", False),
        ("CubeBlack", False),
        ("", False),
        (None, False),
    ],
)
def test_bootloader_products(product: Optional[str], is_bootloader: bool) -> None:
    assert is_bootloader_product(product) == is_bootloader


async def test_products_containing_bl_are_not_asked_as_bootloaders(probes: FakeProbes) -> None:
    probes.ports = [
        FakePort("/dev/ttyACM0", product="BLHeli32 4in1 ESC", vid=0x0483),
        FakePort("/dev/ttyACM1", product="Nordic BLE Dongle", vid=0x1FC9, usb_device_path="/sys/devices/usb1/1-2"),
    ]
    probes.bootloader = {port.device: 140 for port in probes.ports}
    assert not await detect()
    assert sorted(probes.probed) == ["/dev/ttyACM0", "/dev/ttyACM1"]


async def test_only_successful_bootloader_probes_are_cached(probes: FakeProbes) -> None:
    port = FakePort("/dev/ttyACM0", product="CubeOrange-BL")
    assert await Detector.ask_bootloader_for_board_id(port) is None  # type: ignore[arg-type]
    probes.bootloader = {"/dev/ttyACM0": 140}
    assert await Detector.ask_bootloader_for_board_id(port) == 140  # type: ignore[arg-type]
    probes.bootloader = {}
    assert await Detector.ask_bootloader_for_board_id(port) == 140  # type: ignore[arg-type]
    assert probes.probed == ["/dev/ttyACM0", "/dev/ttyACM0"]

    Detector.invalidate_caches()
    assert await Detector.ask_bootloader_for_board_id(port) is None  # type: ignore[arg-type]


async def detect_keeping_bootloaders() -> List[FlightController]:
    Detector.invalidate_detection()
    boards: List[FlightController] = await Detector.detect_serial_flight_controllers((), True)
    return boards


async def test_bootloaders_are_booted_after_answering(probes: FakeProbes) -> None:
    probes.ports = [FakePort("/dev/ttyACM0", product="CubeOrange-BL")]
    probes.bootloader = {"/dev/ttyACM0": 140}
    assert len(await detect()) == 1
    assert probes.booted == ["/dev/ttyACM0"]


async def test_kept_bootloader_never_seen_is_asked_without_booting(probes: FakeProbes) -> None:
    probes.ports = [FakePort("/dev/ttyACM0", product="CubeOrange-BL")]
    probes.bootloader = {"/dev/ttyACM0": 140}
    (board,) = await detect_keeping_bootloaders()
    assert board.ardupilot_board_id == 140
    assert probes.probed == ["/dev/ttyACM0"]
    assert not probes.booted


async def test_kept_bootloader_with_a_known_board_id_is_not_opened(probes: FakeProbes) -> None:
    probes.ports = [FakePort("/dev/ttyACM0", product="CubeOrange")]
    probes.mavlink = {"/dev/ttyACM0": 140}
    assert len(await detect()) == 1
    probes.probed.clear()

    # The board rebooted into its bootloader, e.g. after an interrupted flash
    probes.ports = [FakePort("/dev/ttyACM0", product="CubeOrange-BL")]
    probes.bootloader = {"/dev/ttyACM0": 140}
    Detector.invalidate_caches()
    (board,) = await detect_keeping_bootloaders()
    assert board.ardupilot_board_id == 140
    assert FlightControllerFlags.is_bootloader in board.flags
    # Detection passes running before the install pauses probing leave the port alone too
    assert await redetect() == [board]
    assert not probes.probed


async def test_kept_bootloader_without_serial_number_is_asked_again_once_its_probe_expires(probes: FakeProbes) -> None:
    probes.ports = [FakePort("/dev/ttyACM0", product="CubeOrange-BL", serial_number=None)]
    probes.bootloader = {"/dev/ttyACM0": 140}
    assert [board.ardupilot_board_id for board in await detect_keeping_bootloaders()] == [140]
    for key, (probed_at, board_id) in Detector._bootloader_cache.items():
        Detector._bootloader_cache[key] = (probed_at - detector_module.BOOTLOADER_CACHE_SECONDS - 1, board_id)

    # Without a serial number, nothing tells another board on the same path apart
    probes.bootloader = {"/dev/ttyACM0": 1013}
    assert [board.ardupilot_board_id for board in await detect_keeping_bootloaders()] == [1013]
    assert probes.probed == ["/dev/ttyACM0"] * 2
    assert not probes.booted


async def test_busy_bootloader_is_listed_with_the_board_id_of_its_firmware(probes: FakeProbes) -> None:
    probes.ports = [FakePort("/dev/ttyACM0", product="KakuteH7", manufacturer="Holybro")]
    probes.mavlink = {"/dev/ttyACM0": 1048}
    (running,) = await detect()
    probes.probed.clear()

    # The running board reboots into its bootloader on the same path and the router opens it again
    probes.ports = [FakePort("/dev/ttyACM0", product="KakuteH7-BL", manufacturer="Holybro")]
    probes.busy = {"/dev/ttyACM0"}
    expected = FlightController(
        name="KakuteH7-BL",
        manufacturer="Holybro",
        platform=Platform(name="KakuteH7", platform_type=PlatformType.Serial),
        path="/dev/ttyACM0",
        ardupilot_board_id=1048,
        flags=[FlightControllerFlags.is_bootloader],
    )
    assert await detect(running) == [expected]
    age_ports()
    assert await redetect() == [expected]
    assert not Detector._no_board_cache
    assert probes.probed == ["/dev/ttyACM0"] * 2

    probes.busy = set()
    probes.bootloader = {"/dev/ttyACM0": 1048}
    assert await redetect() == [expected]
    assert probes.probed == ["/dev/ttyACM0"] * 3


async def test_busy_bootloader_uses_its_last_bootloader_probe(probes: FakeProbes) -> None:
    probes.ports = [FakePort("/dev/ttyACM0", product="KakuteH7-BL")]
    probes.bootloader = {"/dev/ttyACM0": 1048}
    assert len(await detect()) == 1
    Detector._board_ids_by_serial.clear()
    for key, (probed_at, board_id) in Detector._bootloader_cache.items():
        Detector._bootloader_cache[key] = (probed_at - detector_module.BOOTLOADER_CACHE_SECONDS - 1, board_id)

    probes.busy = {"/dev/ttyACM0"}
    (board,) = await redetect()
    assert board.ardupilot_board_id == 1048
    assert probes.probed == ["/dev/ttyACM0"] * 2


async def test_busy_bootloader_never_seen_is_listed_without_board_id(probes: FakeProbes) -> None:
    probes.ports = [FakePort("/dev/ttyACM0", product="KakuteH7-BL", manufacturer="Holybro")]
    probes.busy = {"/dev/ttyACM0"}
    (board,) = await detect()
    assert board.ardupilot_board_id is None
    assert board.platform == Platform(name="KakuteH7", platform_type=PlatformType.Serial)
    assert board.path == "/dev/ttyACM0"
    assert board.flags == [FlightControllerFlags.is_bootloader]
    assert not Detector._bootloader_cache


async def test_busy_port_is_probed_again_once_free(probes: FakeProbes) -> None:
    probes.ports = [FakePort("/dev/ttyACM0", product="CubeOrange")]
    probes.mavlink = {"/dev/ttyACM0": 140}
    probes.busy = {"/dev/ttyACM0"}
    assert not await redetect()
    age_ports()
    assert not await redetect()
    assert not Detector._no_board_cache

    probes.busy = set()
    assert len(await redetect()) == 1
    assert probes.probed == ["/dev/ttyACM0"] * 3


@pytest.mark.parametrize("product, is_bootloader", [("CubeOrange", False), ("CubeOrange-BL", True)])
async def test_port_open_by_another_process_is_busy(
    probes: FakeProbes, monkeypatch: pytest.MonkeyPatch, proc: Path, product: str, is_bootloader: bool
) -> None:
    opened: List[str] = []

    def unanswered_serial(path: str, *_args: object, **_kwargs: object) -> None:
        opened.append(path)
        raise serial.SerialException(errno.EIO, "no board")

    monkeypatch.setattr(detector_module, "get_board_id", mavlink_board_id.get_board_id)
    monkeypatch.setattr(Detector, "_ask_bootloader_for_board_id_sync", REAL_ASK_BOOTLOADER)
    monkeypatch.setattr(serial, "Serial", unanswered_serial)
    probes.ports = [FakePort(CHARACTER_DEVICE, product=product)]
    open_by_process(proc, 4242, "/dev/zero", CHARACTER_DEVICE)

    boards = await redetect()
    age_ports()
    assert await redetect() == boards
    # Only a bootloader is listed while its port is held
    assert [board.flags for board in boards] == ([[FlightControllerFlags.is_bootloader]] if is_bootloader else [])
    assert not opened, "a port another process has open must not be opened"
    assert not Detector._no_board_cache

    shutil.rmtree(proc / "4242")
    assert not await redetect()
    assert opened
    assert Detector._no_board_cache


def test_port_holder_skips_own_exited_and_unrelated_processes(proc: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    open_by_process(proc, os.getpid(), CHARACTER_DEVICE)
    (proc / "4242").mkdir()
    open_by_process(proc, 4343, "socket:[1234]", "/dev/zero", "/dev/gone", "/tmp")
    (proc / "self").symlink_to(proc / str(os.getpid()))
    assert port_holder_pid(CHARACTER_DEVICE) is None

    open_by_process(proc, 4444, CHARACTER_DEVICE)
    assert port_holder_pid(CHARACTER_DEVICE) == 4444
    assert port_holder_pid("/dev/gone") is None

    monkeypatch.setattr(serial_identification, "PROC_PATH", str(proc / "missing"))
    assert port_holder_pid(CHARACTER_DEVICE) is None


@pytest.mark.parametrize(
    "error",
    [
        serial.SerialException(errno.EBUSY, "could not open port /dev/ttyACM0: [Errno 16] Device or resource busy"),
        serial.SerialException(errno.EAGAIN, "Could not exclusively lock port /dev/ttyACM0"),
        OSError(errno.EBUSY, "Device or resource busy"),
    ],
)
def test_bootloader_probe_reports_busy_port(monkeypatch: pytest.MonkeyPatch, error: OSError) -> None:
    def busy_serial(*_args: object, **_kwargs: object) -> None:
        raise error

    monkeypatch.setattr(serial, "Serial", busy_serial)
    with pytest.raises(SerialPortBusy):
        REAL_ASK_BOOTLOADER("/dev/ttyACM0")


async def test_detection_list_is_cached_until_invalidated(probes: FakeProbes) -> None:
    probes.ports = [FakePort("/dev/ttyACM0", product="CubeOrange")]
    probes.mavlink = {"/dev/ttyACM0": 140}
    assert len(await detect()) == 1
    probes.ports = []
    assert len(await Detector.detect_serial_flight_controllers(())) == 1
    Detector.invalidate_caches()
    assert not await Detector.detect_serial_flight_controllers(())


def test_manual_board_is_not_serial() -> None:
    manual = Detector.detect_manual()
    assert manual.platform == Platform(name="Manual", platform_type=PlatformType.Manual)
    assert manual.path is None
    assert manual.ardupilot_board_id is None


def test_plausible_autopilot_by_legacy_identifiers() -> None:
    assert is_plausible_autopilot(FakePort("/dev/ttyACM0", product="Pixhawk4", vid=0x1234))
    assert is_plausible_autopilot(FakePort("/dev/ttyACM0", manufacturer="Hex/ProfiCNC", vid=0x1234))
    assert not is_plausible_autopilot(FakePort("/dev/ttyACM0", product="Other", vid=0x1234))


@pytest.mark.parametrize(
    "product, platform",
    [
        ("MatekH743", "MatekH743"),
        ("MatekH743-BL", "MatekH743"),
        ("CubeOrange BL", "CubeOrange"),
        ("CubeOrangePlus", "CubeOrangePlus"),
        ("CubeOrange+", "CubeOrangePlus"),
        ("CubeOrange+-BL", "CubeOrangePlus"),
        ("CubeRed", "CubeRedPrimary"),
        ("MatekH743-BL-v10", "MatekH743"),
        ("MatekH743-Secure-BL-v10", "MatekH743"),
        ("CubeOrange-Secure-BL", "CubeOrange"),
        ("PX4 FMU v5.x", "Pixhawk4"),
        ("PX4 BL FMU v6X.x", "Pixhawk6X"),
        ("PX4 FMU v6C.x", "Pixhawk6C"),
        ("PX4 FMU v3.x", "Pixhawk1"),
        (None, "GenericSerial"),
        ("", "GenericSerial"),
    ],
)
def test_serial_platform_name(product: Optional[str], platform: str) -> None:
    assert serial_platform_name(product) == platform
