import asyncio
import sys
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

_WIFI_DIR = str(Path(__file__).resolve().parent)
sys.path.insert(0, _WIFI_DIR)
_saved = {name: sys.modules.get(name) for name in ("exceptions", "settings", "typedefs")}
for name in _saved:
    sys.modules.pop(name, None)

from typedefs import SavedWifiNetwork, ScannedWifiNetwork, WifiCredentials
from wifi_handlers.wpa_supplicant.WifiManager import WifiManager

for name, module in _saved.items():
    if module is not None:
        sys.modules[name] = module
    else:
        sys.modules.pop(name, None)

pytestmark = pytest.mark.asyncio

SCANNED_NETWORK = ScannedWifiNetwork(
    ssid="boat",
    bssid="00:11:22:33:44:55",
    frequency=2412,
    signallevel=-40,
    flags="[WPA2]",
)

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


class _FailingWpa:
    def __init__(self, error: Exception) -> None:
        self.error = error

    async def send_command_scan(self, **_kwargs: Any) -> None:
        await asyncio.sleep(0.1)
        raise self.error


@pytest.mark.parametrize(
    "scanned, password",
    [
        (SCANNED_NETWORK, "new-password"),
        (None, "new-password"),
        (SCANNED_NETWORK.model_copy(update={"flags": "[ESS]"}), ""),
    ],
)
@pytest.mark.parametrize("success", [False, True])
async def test_replace_saved_network(
    monkeypatch: pytest.MonkeyPatch, scanned: ScannedWifiNetwork | None, password: str, success: bool
) -> None:
    manager = WifiManager.__new__(WifiManager)
    credentials = WifiCredentials(ssid="boat", password=password)
    hidden = scanned is None
    saved = SavedWifiNetwork(ssid="boat", networkid=0)
    monkeypatch.setattr(manager, "get_saved_wifi_network", AsyncMock(return_value=[saved]))
    monkeypatch.setattr(manager, "get_wifi_available", AsyncMock(return_value=[] if hidden else [scanned]))
    add = AsyncMock(return_value=1)
    connect = AsyncMock(side_effect=None if success else ConnectionError("authentication failed"))
    remove = AsyncMock()
    monkeypatch.setattr(manager, "add_network", add)
    monkeypatch.setattr(manager, "connect_to_network", connect)
    monkeypatch.setattr(manager, "remove_network_by_id", remove)

    if success:
        await manager.try_connect_to_network(credentials, hidden)
    else:
        with pytest.raises(ConnectionError, match="authentication failed"):
            await manager.try_connect_to_network(credentials, hidden)

    add.assert_awaited_once_with(credentials, hidden)
    connect.assert_awaited_once_with(1, timeout=40)
    remove.assert_awaited_once_with(0 if success else 1)


@pytest.mark.parametrize("hidden", [False, True])
async def test_reconnect_without_a_password(monkeypatch: pytest.MonkeyPatch, hidden: bool) -> None:
    manager = WifiManager.__new__(WifiManager)
    saved = SavedWifiNetwork(ssid="boat", networkid=0)
    monkeypatch.setattr(manager, "get_saved_wifi_network", AsyncMock(return_value=[saved]))
    monkeypatch.setattr(manager, "get_wifi_available", AsyncMock(return_value=[] if hidden else [SCANNED_NETWORK]))
    connect = AsyncMock()
    monkeypatch.setattr(manager, "connect_to_network", connect)

    await manager.try_connect_to_network(WifiCredentials(ssid="boat", password=""), hidden)

    connect.assert_awaited_once_with(0, timeout=40)


async def test_new_secure_network_requires_a_password(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = WifiManager.__new__(WifiManager)
    monkeypatch.setattr(manager, "get_saved_wifi_network", AsyncMock(return_value=[]))
    monkeypatch.setattr(manager, "get_wifi_available", AsyncMock(return_value=[SCANNED_NETWORK]))

    with pytest.raises(HTTPException) as error:
        await manager.try_connect_to_network(WifiCredentials(ssid="boat", password=""))

    assert error.value.status_code == 404
