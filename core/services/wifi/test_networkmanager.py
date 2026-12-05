import asyncio
import sys
from pathlib import Path
from typing import Any, Coroutine, List

import pytest

_WIFI_DIR = str(Path(__file__).resolve().parent)
sys.path.insert(0, _WIFI_DIR)

from exceptions import BusyError
from wifi_handlers.networkmanager import networkmanager
from wifi_handlers.networkmanager.networkmanager import NetworkManagerWifi

pytestmark = pytest.mark.asyncio


class FakeWirelessDevice:
    def __init__(self) -> None:
        self.last_scan_value = 0
        self.scan_requests = 0

    @property
    def last_scan(self) -> Coroutine[Any, Any, int]:
        async def value() -> int:
            return self.last_scan_value

        return value()

    async def request_scan(self, _options: dict[str, Any]) -> None:
        self.scan_requests += 1

    async def get_all_access_points(self) -> List[str]:
        return []

    def finish_scan(self) -> None:
        self.last_scan_value += 1


async def test_concurrent_scans_raise_busy(monkeypatch: pytest.MonkeyPatch) -> None:
    device = FakeWirelessDevice()
    monkeypatch.setattr(networkmanager, "NetworkDeviceWireless", lambda *_args, **_kwargs: device)

    manager: Any = NetworkManagerWifi.__new__(NetworkManagerWifi)
    manager._bus = object()
    manager._nm = object()
    manager._device_path = "/org/freedesktop/NetworkManager/Devices/1"
    manager.__dict__["_scan_task"] = None

    results = await asyncio.gather(manager.get_wifi_available(), manager.get_wifi_available(), return_exceptions=True)

    busy_errors = [result for result in results if isinstance(result, BusyError)]
    assert len(busy_errors) == 1
    assert [result for result in results if not isinstance(result, BusyError)] == [[]]
    assert device.scan_requests == 1

    device.finish_scan()
    assert manager._scan_task is not None
    await asyncio.wait_for(manager._scan_task, timeout=1)
