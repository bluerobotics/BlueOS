import asyncio
import sys
from pathlib import Path
from typing import Any

import pytest

_WIFI_DIR = str(Path(__file__).resolve().parent)
sys.path.insert(0, _WIFI_DIR)
_saved = {name: sys.modules.get(name) for name in ("exceptions", "settings", "typedefs")}
for name in _saved:
    sys.modules.pop(name, None)

from wifi_handlers.wpa_supplicant.WifiManager import WifiManager

for name, module in _saved.items():
    if module is not None:
        sys.modules[name] = module
    else:
        sys.modules.pop(name, None)

pytestmark = pytest.mark.asyncio

# Read from the handler: test files that load it first bind it to another copy of the exceptions module
_exceptions = sys.modules[WifiManager.__module__]
BusyError, FetchError, ParseError = _exceptions.BusyError, _exceptions.FetchError, _exceptions.ParseError


async def test_reports_unavailable_without_a_socket() -> None:
    manager = WifiManager.__new__(WifiManager)

    assert (await manager.status()).state == "unavailable"
    assert await manager.get_wifi_available() == []
    assert await manager.get_saved_wifi_network() == []
    assert await manager.supports_hotspot() is False
    assert await manager.hotspot_is_running() is False


async def test_reports_available_after_connecting(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = WifiManager.__new__(WifiManager)
    monkeypatch.setattr(manager.wpa, "run", lambda _target: None)
    monkeypatch.setattr(WifiManager, "get_wifi_available", _no_networks)

    # The udp socket is the fallback when there is no wpa_supplicant socket, it still means wifi works
    await manager.connect(("127.0.0.1", 6664))

    assert manager.wpa_path is not None


async def _no_networks(_self: Any) -> list[Any]:
    return []


async def _scan_all(monkeypatch: pytest.MonkeyPatch, error: Exception, callers: int) -> list[Any]:
    manager = WifiManager.__new__(WifiManager)
    manager.wpa_path = "wpa"
    manager._scan_task = None
    manager._time_last_scan = float("-inf")
    monkeypatch.setattr(manager, "wpa", _FailingWpa(error))

    return await asyncio.gather(*(manager.get_wifi_available() for _ in range(callers)), return_exceptions=True)


@pytest.mark.parametrize("callers", [1, 2])
async def test_scan_reports_a_busy_radio_as_busy(monkeypatch: pytest.MonkeyPatch, callers: int) -> None:
    busy = BusyError("SCAN operation took more than specified timeout. Cancelling.")

    results = await _scan_all(monkeypatch, busy, callers)

    assert [type(result) for result in results] == [BusyError] * callers
    # The waiting caller keeps the cause of the scan that it waited for
    assert all(result is busy or result.__cause__ is busy for result in results)


@pytest.mark.parametrize("callers", [1, 2])
async def test_scan_still_wraps_other_errors(monkeypatch: pytest.MonkeyPatch, callers: int) -> None:
    results = await _scan_all(monkeypatch, ParseError("bad table"), callers)

    assert [type(result) for result in results] == [FetchError] * callers


async def test_scan_keeps_the_list_when_an_ssid_is_not_utf8(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = WifiManager.__new__(WifiManager)
    manager.wpa_path = "wpa"
    manager._scan_task = None
    manager._time_last_scan = float("-inf")
    monkeypatch.setattr(manager, "wpa", _ScanResultsWpa())

    networks = await manager.get_wifi_available()

    assert [network.ssid for network in networks] == ["Boathouse", "Caf\ufffd", "Pra\u00e7a"]


class _ScanResultsWpa:
    # wpa_supplicant prints every SSID byte outside printable ASCII as \xNN. "Caf\xe9" is latin-1, not UTF-8
    SCAN_RESULTS = (
        b"bssid / frequency / signal level / flags / ssid\n"
        b"02:00:00:00:00:01\t2437\t-45\t[WPA2-PSK-CCMP][ESS]\tBoathouse\n"
        b"02:00:00:00:00:02\t2412\t-60\t[WPA2-PSK-CCMP][ESS]\tCaf\\xe9\n"
        b"02:00:00:00:00:03\t5180\t-70\t[WPA2-PSK-CCMP][ESS]\tPra\\xc3\\xa7a\n"
    )

    async def send_command_scan(self, **_kwargs: Any) -> bytes:
        return b"OK\n"

    async def send_command_scan_results(self) -> bytes:
        return self.SCAN_RESULTS


class _FailingWpa:
    def __init__(self, error: Exception) -> None:
        self.error = error

    async def send_command_scan(self, **_kwargs: Any) -> None:
        await asyncio.sleep(0.1)
        raise self.error
