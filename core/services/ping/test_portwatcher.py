import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from portwatcher import PortWatcher


@pytest.mark.asyncio
async def test_start_watching_continues_after_add_ping360_error() -> None:
    watcher = PortWatcher(probe_callback=AsyncMock(), found_callback=AsyncMock())
    calls = 0

    async def flaky_add_ping360() -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise KeyError("uap0")
        raise asyncio.CancelledError()

    with (
        patch.object(watcher, "add_ping360", side_effect=flaky_add_ping360),
        patch("portwatcher.serial.tools.list_ports.comports", return_value=[]),
        patch("portwatcher.asyncio.sleep", new_callable=AsyncMock),
    ):
        with pytest.raises(asyncio.CancelledError):
            await watcher.start_watching()

    assert calls == 2


def test_port_should_be_probed_skips_ignored_ports(tmp_path: Path) -> None:
    device = tmp_path / "ttyUSB0"
    device.touch()
    replugged_device = tmp_path / "ttyUSB1"
    replugged_device.touch()
    link = tmp_path / "usb-device-if00-port0"
    link.symlink_to(device)
    port = MagicMock(device=str(device))
    replugged_port = MagicMock(device=str(replugged_device))
    watcher = PortWatcher(probe_callback=AsyncMock(), found_callback=AsyncMock())

    assert watcher.port_should_be_probed(port)
    watcher.ignored_paths = {str(link)}
    watcher.resolve_ignored_ports()
    assert not watcher.port_should_be_probed(port)
    assert watcher.port_should_be_probed(replugged_port)

    link.unlink()
    link.symlink_to(replugged_device)
    watcher.resolve_ignored_ports()
    assert watcher.port_should_be_probed(port)
    assert not watcher.port_should_be_probed(replugged_port)

    watcher.ignored_paths = {str(device)}
    watcher.resolve_ignored_ports()
    assert not watcher.port_should_be_probed(port)


def test_ignored_path_can_be_a_glob(tmp_path: Path) -> None:
    device = tmp_path / "ttyACM1"
    device.touch()
    other = tmp_path / "ttyACM0"
    other.touch()
    (tmp_path / "usb-ArduPilot_Pixhawk1-BL_123-if00").symlink_to(device)
    watcher = PortWatcher(probe_callback=AsyncMock(), found_callback=AsyncMock())

    watcher.ignored_paths = {str(tmp_path / "usb-*-BL_*")}
    watcher.resolve_ignored_ports()

    assert not watcher.port_should_be_probed(MagicMock(device=str(device)))
    assert watcher.port_should_be_probed(MagicMock(device=str(other)))


def test_a_literal_ignored_path_is_not_read_as_a_pattern(tmp_path: Path) -> None:
    literal = tmp_path / "usb-a[1]-if0"
    literal.touch()
    one = tmp_path / "usb-a1-if0"
    one.touch()
    watcher = PortWatcher(probe_callback=AsyncMock(), found_callback=AsyncMock())

    watcher.ignored_paths = {str(literal)}
    watcher.resolve_ignored_ports()

    assert not watcher.port_should_be_probed(MagicMock(device=str(literal)))
    assert watcher.port_should_be_probed(MagicMock(device=str(one)))


@pytest.mark.asyncio
async def test_new_port_is_probed_on_its_second_scan_so_udev_has_made_its_links() -> None:
    port = MagicMock(device="/dev/ttyACM0", subsystem="usb")
    probe = AsyncMock(return_value=None)
    watcher = PortWatcher(probe_callback=probe, found_callback=AsyncMock())
    scans = 0

    async def sleep(_: float) -> None:
        nonlocal scans
        scans += 1
        assert probe.await_count == (0 if scans == 1 else 1)
        if scans == 2:
            raise asyncio.CancelledError()

    with (
        patch.object(watcher, "add_ping360", new_callable=AsyncMock),
        patch("portwatcher.serial.tools.list_ports.comports", return_value=[port]),
        patch("portwatcher.asyncio.sleep", side_effect=sleep),
    ):
        with pytest.raises(asyncio.CancelledError):
            await watcher.start_watching()

    assert scans == 2


@pytest.mark.asyncio
async def test_a_probe_that_raises_does_not_stop_the_probe_of_other_new_ports() -> None:
    broken = MagicMock(device="/dev/ttyACM1", subsystem="usb")
    new = MagicMock(device="/dev/ttyACM0", subsystem="usb")
    probed: list[str] = []

    async def probe(port: MagicMock) -> None:
        probed.append(port.device)
        if port is broken:
            raise KeyError("broken")

    watcher = PortWatcher(probe_callback=probe, found_callback=AsyncMock())
    scans = [[broken], [broken], [new, broken], [new, broken]]

    async def sleep(_: float) -> None:
        if not scans:
            raise asyncio.CancelledError()

    with (
        patch.object(watcher, "add_ping360", new_callable=AsyncMock),
        patch("portwatcher.serial.tools.list_ports.comports", side_effect=lambda: scans.pop(0) if scans else []),
        patch("portwatcher.asyncio.sleep", side_effect=sleep),
    ):
        with pytest.raises(asyncio.CancelledError):
            await watcher.start_watching()

    assert "/dev/ttyACM0" in probed
