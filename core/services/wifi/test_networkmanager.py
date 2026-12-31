import asyncio
import sys
import time
from pathlib import Path
from typing import Any, Coroutine, List

import pytest

_WIFI_DIR = str(Path(__file__).resolve().parent)
sys.path.insert(0, _WIFI_DIR)

from exceptions import BusyError
from wifi_handlers.networkmanager import networkmanager
from wifi_handlers.networkmanager.networkmanager import NetworkManagerWifi

pytestmark = pytest.mark.asyncio

# Fake CLOCK_BOOTTIME far past SCAN_MAX_AGE_MS, so the tests do not depend on the host uptime
BOOT_CLOCK_MS = 1_000_000


class FakeWirelessDevice:
    def __init__(self) -> None:
        self.last_scan_value = 0
        self.scan_requests = 0
        self.access_points: dict[str, bytes] = {}

    @property
    def last_scan(self) -> Coroutine[Any, Any, int]:
        async def value() -> int:
            return self.last_scan_value

        return value()

    async def request_scan(self, _options: dict[str, Any]) -> None:
        self.scan_requests += 1

    async def get_all_access_points(self) -> List[str]:
        return list(self.access_points)

    def finish_scan(self) -> None:
        self.last_scan_value += 1


class FakeProperty:
    def __init__(self, value: Any) -> None:
        self.value = value

    async def get_async(self) -> Any:
        return self.value


class FakeAccessPoint:
    def __init__(self, ssid: bytes) -> None:
        self.ssid = FakeProperty(ssid)
        self.hw_address = FakeProperty("02:00:00:00:00:01")
        self.frequency = FakeProperty(2437)
        self.strength = FakeProperty(70)
        self.flags = self.wpa_flags = self.rsn_flags = FakeProperty(0)


def make_manager(monkeypatch: pytest.MonkeyPatch, device: FakeWirelessDevice) -> Any:
    monkeypatch.setattr(networkmanager, "NetworkDeviceWireless", lambda *_args, **_kwargs: device)
    monkeypatch.setattr(time, "clock_gettime", lambda _clock: BOOT_CLOCK_MS / 1000)
    manager: Any = NetworkManagerWifi.__new__(NetworkManagerWifi)
    manager._bus = object()
    manager._nm = object()
    manager._device_path = "/org/freedesktop/NetworkManager/Devices/1"
    manager.__dict__["_scan_task"] = None
    return manager


async def wait_for_scan_request(device: FakeWirelessDevice, count: int) -> None:
    for _ in range(100):
        if device.scan_requests >= count:
            return
        await asyncio.sleep(0)
    raise TimeoutError("Timed out waiting for scan request")


async def test_scan_while_busy_raises_busy(monkeypatch: pytest.MonkeyPatch) -> None:
    device = FakeWirelessDevice()
    manager = make_manager(monkeypatch, device)

    results = await asyncio.gather(manager.get_wifi_available(), manager.get_wifi_available(), return_exceptions=True)

    assert results[0] == []
    assert isinstance(results[1], BusyError)
    assert device.scan_requests == 1

    device.finish_scan()
    finished_scan = manager._scan_task
    assert finished_scan is not None
    await asyncio.wait_for(finished_scan, timeout=1)

    assert await manager.get_wifi_available() == []
    assert manager._scan_task is not finished_scan

    new_scan = manager._scan_task
    assert new_scan is not None
    await wait_for_scan_request(device, 2)
    device.finish_scan()
    await asyncio.wait_for(new_scan, timeout=1)


async def test_recent_scan_starts_no_scan(monkeypatch: pytest.MonkeyPatch) -> None:
    device = FakeWirelessDevice()
    device.last_scan_value = BOOT_CLOCK_MS
    manager = make_manager(monkeypatch, device)

    assert await manager.get_wifi_available() == []
    assert manager._scan_task is None
    assert device.scan_requests == 0


async def test_never_scanned_device_scans_after_boot(monkeypatch: pytest.MonkeyPatch) -> None:
    device = FakeWirelessDevice()
    device.last_scan_value = -1
    manager = make_manager(monkeypatch, device)
    monkeypatch.setattr(time, "clock_gettime", lambda _clock: 5.0)

    assert await manager.get_wifi_available() == []
    await wait_for_scan_request(device, 1)
    device.finish_scan()
    await asyncio.wait_for(manager._scan_task, timeout=1)


async def test_scan_keeps_the_list_when_an_ssid_is_not_utf8(monkeypatch: pytest.MonkeyPatch) -> None:
    device = FakeWirelessDevice()
    device.last_scan_value = BOOT_CLOCK_MS
    # NetworkManager hands the SSID over as raw bytes. b"Caf\xe9" is latin-1, not UTF-8
    device.access_points = {"/ap/1": b"Boathouse", "/ap/2": b"Caf\xe9", "/ap/3": b"Pra\xc3\xa7a"}
    manager = make_manager(monkeypatch, device)
    monkeypatch.setattr(networkmanager, "AccessPoint", lambda path, _bus: FakeAccessPoint(device.access_points[path]))

    networks = await manager.get_wifi_available()

    assert [network.ssid for network in networks] == ["Boathouse", "Caf\ufffd", "Pra\u00e7a"]
