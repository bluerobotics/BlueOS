import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

_WIFI_DIR = str(Path(__file__).resolve().parent)
sys.path.insert(0, _WIFI_DIR)
_saved = {name: sys.modules.get(name) for name in ("exceptions", "settings", "typedefs")}
for name in _saved:
    sys.modules.pop(name, None)

import main
import radio
from wifi_handlers import AbstractWifiHandler as wifi_abstract
from wifi_handlers.AbstractWifiHandler import AbstractWifiManager
from wifi_handlers.wpa_supplicant.WifiManager import WifiManager

for name, module in _saved.items():
    if module is not None:
        sys.modules[name] = module
    else:
        sys.modules.pop(name, None)

pytestmark = pytest.mark.asyncio


async def test_the_reconnect_watchdog_survives_wpa_supplicant_refusing_commands(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = WifiManager.__new__(WifiManager)
    manager.connection_status = None  # type: ignore[assignment]
    manager._ignored_reconnection_networks = []
    manager._settings_manager = SimpleNamespace(settings=SimpleNamespace(smart_hotspot_enabled=False))  # type: ignore
    monkeypatch.setattr(manager, "get_current_network", AsyncMock(return_value=None))
    enable_saved_networks = AsyncMock(side_effect=RuntimeError("FAIL"))
    monkeypatch.setattr(manager, "enable_saved_networks", enable_saved_networks)
    monkeypatch.setattr(manager.wpa, "send_command_reconnect", AsyncMock(side_effect=RuntimeError("FAIL")))
    sleeps = 0

    async def fake_sleep(_seconds: float) -> None:
        nonlocal sleeps
        sleeps += 1
        if sleeps == 4:
            raise asyncio.CancelledError

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)

    with pytest.raises(asyncio.CancelledError):
        await manager.auto_reconnect(0)

    # It went through the failing watchdog pass and kept looping
    enable_saved_networks.assert_awaited_once()
    assert sleeps == 4


@pytest.mark.parametrize("network_id, remove_fails", [(0, False), (3, True)])
async def test_a_network_that_cannot_be_configured_is_removed_again(
    monkeypatch: pytest.MonkeyPatch, network_id: int, remove_fails: bool
) -> None:
    manager = WifiManager.__new__(WifiManager)
    monkeypatch.setattr(manager.wpa, "send_command_add_network", AsyncMock(return_value=network_id))
    monkeypatch.setattr(manager.wpa, "send_command_set_network", AsyncMock(side_effect=RuntimeError("FAIL")))
    remove = AsyncMock(side_effect=RuntimeError("FAIL") if remove_fails else None)
    save = AsyncMock()
    monkeypatch.setattr(manager.wpa, "send_command_remove_network", remove)
    monkeypatch.setattr(manager.wpa, "send_command_save_config", save)

    credentials: Any = SimpleNamespace(ssid="home", password="x")
    with pytest.raises(ConnectionError, match="Failed to set new network"):
        await manager.add_network(credentials)

    remove.assert_awaited_once_with(network_id)
    # The file is saved again so that it loses the network, unless the removal failed
    assert save.await_count == (0 if remove_fails else 1)


async def test_nothing_is_removed_when_no_network_was_added(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = WifiManager.__new__(WifiManager)
    monkeypatch.setattr(manager.wpa, "send_command_add_network", AsyncMock(side_effect=RuntimeError("FAIL")))
    remove = AsyncMock()
    monkeypatch.setattr(manager.wpa, "send_command_remove_network", remove)

    credentials: Any = SimpleNamespace(ssid="home", password="x")
    with pytest.raises(ConnectionError):
        await manager.add_network(credentials)

    remove.assert_not_awaited()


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


def _country_stub(
    manager: Any, monkeypatch: pytest.MonkeyPatch, saved: str | None = None, link_up: Any = False, save: Any = None
) -> None:
    manager._country_manager = SimpleNamespace(settings=SimpleNamespace(code=saved), save=save or (lambda: None))
    monkeypatch.setattr(
        manager,
        "_link_up",
        AsyncMock(side_effect=link_up) if isinstance(link_up, list) else AsyncMock(return_value=link_up),
    )


class _CountrySocket:
    def __init__(self, failing: str) -> None:
        self.sent: list[str] = []
        self.failing = failing

    def send(self, data: bytes) -> None:
        self.sent.append(data.decode())

    def recvfrom(self, _size: int) -> tuple[bytes, None]:
        return (b"FAIL\n" if self.sent[-1] == self.failing else b"OK\n"), None


@pytest.mark.parametrize("previous", ["BR", "00"])
async def test_failing_to_save_the_country_restores_the_previous_one(
    monkeypatch: pytest.MonkeyPatch, previous: str
) -> None:
    manager = WifiManager.__new__(WifiManager)
    manager.wpa_path = "wlan0"
    _country_stub(manager, monkeypatch)
    wpa_socket = _CountrySocket("SAVE_CONFIG")
    kernel: list[str] = []

    async def current_country() -> str:
        return previous

    async def set_country(code: str) -> None:
        kernel.append(code)

    monkeypatch.setattr(manager.wpa, "sock", wpa_socket)
    monkeypatch.setattr(radio, "current_country", current_country)
    monkeypatch.setattr(radio, "set_country", set_country)

    with pytest.raises(Exception, match="SAVE_CONFIG failed"):
        await manager.set_country("US")

    assert wpa_socket.sent == ["SET country US", "SAVE_CONFIG", f"SET country {previous}"]
    assert kernel == [previous]


@pytest.mark.parametrize("previous", ["BR", "00"])
@pytest.mark.parametrize("restore_fails", [False, True])
async def test_failing_to_apply_the_saved_country_persists_the_previous_one(
    monkeypatch: pytest.MonkeyPatch, previous: str, restore_fails: bool
) -> None:
    manager = WifiManager.__new__(WifiManager)
    manager.wpa_path = "wlan0"
    _country_stub(manager, monkeypatch)
    wpa_socket = _CountrySocket("")
    kernel: list[str] = []

    async def current_country() -> str:
        return previous

    async def set_country(code: str) -> None:
        kernel.append(code)
        if code == "US" or restore_fails:
            raise RuntimeError("kernel refused")

    monkeypatch.setattr(manager.wpa, "sock", wpa_socket)
    monkeypatch.setattr(radio, "current_country", current_country)
    monkeypatch.setattr(radio, "set_country", set_country)
    monkeypatch.setattr(radio, "rfkill_unblock", AsyncMock())

    with pytest.raises(RuntimeError, match="kernel refused"):
        await manager.set_country("US")

    assert wpa_socket.sent == ["SET country US", "SAVE_CONFIG", f"SET country {previous}", "SAVE_CONFIG"]
    assert kernel == ["US", previous]


async def test_failing_to_set_the_country_does_not_save_the_previous_one(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = WifiManager.__new__(WifiManager)
    manager.wpa_path = "wlan0"
    _country_stub(manager, monkeypatch)
    wpa_socket = _CountrySocket("SET country US")
    monkeypatch.setattr(manager.wpa, "sock", wpa_socket)
    monkeypatch.setattr(radio, "current_country", AsyncMock(return_value="BR"))
    monkeypatch.setattr(radio, "set_country", AsyncMock())

    with pytest.raises(Exception, match="SET country US failed"):
        await manager.set_country("US")

    assert wpa_socket.sent == ["SET country US", "SET country BR"]


async def test_failing_to_restore_the_country_raises_the_original_error(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = WifiManager.__new__(WifiManager)
    manager.wpa_path = "wlan0"
    _country_stub(manager, monkeypatch)
    wpa_socket = _CountrySocket("SET country BR")
    monkeypatch.setattr(manager.wpa, "sock", wpa_socket)
    monkeypatch.setattr(radio, "current_country", AsyncMock(return_value="BR"))
    monkeypatch.setattr(radio, "set_country", AsyncMock(side_effect=RuntimeError("kernel refused")))
    monkeypatch.setattr(radio, "rfkill_unblock", AsyncMock())

    with pytest.raises(RuntimeError, match="kernel refused"):
        await manager.set_country("US")

    assert wpa_socket.sent == ["SET country US", "SAVE_CONFIG", "SET country BR"]


@pytest.fixture(autouse=True)
def fresh_country_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    # Each test runs in its own event loop, and a lock that waited in one loop cannot be used in another
    monkeypatch.setattr(wifi_abstract, "_country_lock", asyncio.Lock())


async def test_overlapping_country_changes_run_one_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = AbstractWifiManager.__new__(AbstractWifiManager)  # type: ignore[type-abstract]
    _country_stub(manager, monkeypatch)
    monkeypatch.setattr(radio, "current_country", AsyncMock(return_value="00"))
    events: list[str] = []

    async def apply_country(code: str, _unblock: bool) -> None:
        events.append(f"start {code}")
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        events.append(f"end {code}")

    monkeypatch.setattr(manager, "_apply_country", apply_country)

    await asyncio.gather(manager.set_country("US"), manager.set_country("BR"))

    assert events == ["start US", "end US", "start BR", "end BR"]


def _manager(monkeypatch: pytest.MonkeyPatch, saved: str | None, current: str | None, *, real_set: bool = False) -> Any:
    manager = AbstractWifiManager.__new__(AbstractWifiManager)  # type: ignore[type-abstract]
    _country_stub(manager, monkeypatch, saved)
    monkeypatch.setattr(radio, "current_country", AsyncMock(return_value=current))
    if not real_set:
        monkeypatch.setattr(radio, "set_country", AsyncMock())
    monkeypatch.setattr(radio, "rfkill_unblock", AsyncMock())
    return manager


async def test_applying_without_a_saved_country_leaves_the_system_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = _manager(monkeypatch, None, "00")

    await manager.apply_saved_country()

    radio.set_country.assert_not_awaited()  # type: ignore[attr-defined]


async def test_applying_the_country_already_active_does_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = _manager(monkeypatch, "BR", "BR")

    await manager.apply_saved_country()

    radio.set_country.assert_not_awaited()  # type: ignore[attr-defined]


async def test_applying_a_saved_country_leaves_a_block_of_the_user(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = _manager(monkeypatch, "BR", "00")

    await manager.apply_saved_country()

    cast(Any, radio.rfkill_unblock).assert_not_awaited()


@pytest.mark.parametrize(
    "saved,current,unblocks",
    [(None, "00", True), (None, None, False), ("BR", "00", False), (None, "BR", False), ("BR", "BR", False)],
)
async def test_the_radio_is_unblocked_at_start_only_while_no_country_is_set(
    monkeypatch: pytest.MonkeyPatch, saved: str | None, current: str | None, unblocks: bool
) -> None:
    manager = _manager(monkeypatch, saved, current)

    await manager.unblock_while_country_is_unset()

    assert cast(Any, radio.rfkill_unblock).await_count == int(unblocks)


async def test_applying_a_different_saved_country_sets_it(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = _manager(monkeypatch, "BR", "00")

    await manager.apply_saved_country()

    radio.set_country.assert_awaited_once_with("BR")  # type: ignore[attr-defined]
    manager._link_up.assert_not_awaited()


async def test_applying_an_invalid_saved_country_raises_for_main_to_log(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = _manager(monkeypatch, "br;", "00", real_set=True)

    with pytest.raises(ValueError):
        await manager.apply_saved_country()


async def test_setting_a_country_unblocks_the_radio_and_saves_it(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = _manager(monkeypatch, None, "00")
    monkeypatch.setattr(manager, "rfkill_unblock", AsyncMock())

    await manager.set_country("US")

    manager.rfkill_unblock.assert_awaited_once()
    assert manager._country_manager.settings.code == "US"


async def test_an_invalid_country_never_reaches_the_wpa_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = WifiManager.__new__(WifiManager)
    manager.wpa_path = "wlan0"
    _country_stub(manager, monkeypatch)
    wpa_socket = _CountrySocket("")
    monkeypatch.setattr(manager.wpa, "sock", wpa_socket)

    with pytest.raises(ValueError):
        await manager.set_country("US\nSET update_config 0")

    assert not wpa_socket.sent


async def _no_networks(_self: Any) -> list[Any]:
    return []


@pytest.mark.parametrize("saved", [None, "BR"])
async def test_a_country_that_drops_the_link_is_refused_and_the_previous_one_restored(
    monkeypatch: pytest.MonkeyPatch, saved: str | None
) -> None:
    manager = _manager(monkeypatch, saved, "00")
    set_country = AsyncMock()
    monkeypatch.setattr(radio, "set_country", set_country)
    _country_stub(manager, monkeypatch, saved, [True, True, False, False])
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())

    with pytest.raises(RuntimeError, match="wifi link dropped"):
        await manager.set_country("JP")

    assert [call.args[0] for call in set_country.await_args_list] == ["JP", "00"]
    assert manager._country_manager.settings.code == saved


async def test_a_rollback_that_fails_still_restores_the_saved_country(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = _manager(monkeypatch, "BR", "00", real_set=True)
    monkeypatch.setattr(radio, "set_country", AsyncMock(side_effect=[None, RuntimeError("kernel refused")]))
    _country_stub(manager, monkeypatch, "BR", [True, False])
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())

    with pytest.raises(RuntimeError, match="restoring 00 failed, so the device may still use JP") as raised:
        await manager.set_country("JP")

    # The route answers 409 for this class only; the class itself is re-imported by other test modules
    assert type(raised.value).__name__ == "CountryLinkError"
    assert manager._country_manager.settings.code == "BR"


async def test_a_save_that_fails_after_a_rollback_keeps_the_country_link_error(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = _manager(monkeypatch, "BR", "00")

    def save() -> None:
        if manager._country_manager.settings.code == "BR":
            raise OSError("disk full")

    _country_stub(manager, monkeypatch, "BR", [True, False], save)
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())

    with pytest.raises(RuntimeError, match="so 00 was restored") as raised:
        await manager.set_country("JP")

    assert type(raised.value).__name__ == "CountryLinkError"


async def test_a_country_that_keeps_the_link_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = _manager(monkeypatch, None, "00")
    _country_stub(manager, monkeypatch, None, True)
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())

    await manager.set_country("US")

    assert manager._country_manager.settings.code == "US"


async def test_nothing_is_checked_without_a_link(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = _manager(monkeypatch, None, "00")
    sleep = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sleep)

    await manager.set_country("JP")

    sleep.assert_not_awaited()


@pytest.mark.parametrize("saved, restored, message", [(None, [], "is unknown"), ("BR", ["BR"], "BR was restored")])
async def test_a_failed_link_with_an_unknown_kernel_country_restores_the_saved_one(
    monkeypatch: pytest.MonkeyPatch, saved: str | None, restored: list[str], message: str
) -> None:
    manager: Any = WifiManager.__new__(WifiManager)
    manager.wpa_path = None
    save = Mock()
    _country_stub(manager, monkeypatch, saved, link_up=[True, False], save=save)
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(radio, "current_country", AsyncMock(return_value=None))
    set_country = AsyncMock()
    monkeypatch.setattr(radio, "set_country", set_country)

    with pytest.raises(RuntimeError, match=message):
        await manager.set_country("US", unblock=False)

    assert [call.args[0] for call in set_country.await_args_list] == ["US", *restored]
    assert manager._country_manager.settings.code == saved
    assert save.call_count >= 2  # the new country, then the previous saved one


@pytest.mark.parametrize("saved, restored", [("BR", ["SET country BR", "SAVE_CONFIG"]), (None, [])])
async def test_failing_to_set_the_country_with_an_unknown_previous_one(
    monkeypatch: pytest.MonkeyPatch, saved: str | None, restored: list[str]
) -> None:
    manager = WifiManager.__new__(WifiManager)
    manager.wpa_path = "wlan0"
    _country_stub(manager, monkeypatch, saved)
    wpa_socket = _CountrySocket("")
    monkeypatch.setattr(manager.wpa, "sock", wpa_socket)
    monkeypatch.setattr(radio, "current_country", AsyncMock(return_value=None))
    monkeypatch.setattr(radio, "set_country", AsyncMock(side_effect=RuntimeError("kernel refused")))
    monkeypatch.setattr(radio, "rfkill_unblock", AsyncMock())

    with pytest.raises(RuntimeError, match="kernel refused"):
        await manager.set_country("US")

    assert wpa_socket.sent == ["SET country US", "SAVE_CONFIG", *restored]


async def test_the_country_endpoint_is_unavailable_when_the_country_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(radio, "current_country", AsyncMock(return_value=None))

    with pytest.raises(HTTPException) as error:
        await main.get_country()

    assert error.value.status_code == 503
