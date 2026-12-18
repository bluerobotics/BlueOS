import asyncio
import sys
from pathlib import Path
from typing import Any, List
from unittest.mock import AsyncMock, MagicMock, patch

_WIFI_DIR = str(Path(__file__).resolve().parent)
sys.path.insert(0, _WIFI_DIR)
for _name in ("exceptions", "settings", "typedefs"):
    _mod = sys.modules.get(_name)
    if _mod is not None and not str(getattr(_mod, "__file__", "")).startswith(_WIFI_DIR):
        del sys.modules[_name]

sys.modules["settings"] = MagicMock()
# Restore after import so other collected tests still see the real modules (pytest-xdist).
_STUBBED = (
    "sdbus",
    "sdbus_async",
    "sdbus_async.networkmanager",
    "sdbus_async.networkmanager.enums",
    "commonwealth",
    "commonwealth.utils",
    "commonwealth.utils.general",
    "commonwealth.settings",
    "commonwealth.settings.manager",
)
_previous = {name: sys.modules.get(name) for name in _STUBBED}
for name in _STUBBED:
    sys.modules[name] = MagicMock()

import pytest
from loguru import logger

from typedefs import WifiCredentials, WifiStatus
from wifi_handlers.networkmanager.networkmanager import (
    CreateAPException,
    NetworkManagerWifi,
)

for name, previous in _previous.items():
    if previous is None:
        del sys.modules[name]
    else:
        sys.modules[name] = previous

pytestmark = pytest.mark.asyncio

MODULE = "wifi_handlers.networkmanager.networkmanager"


def _manager() -> NetworkManagerWifi:
    manager = NetworkManagerWifi.__new__(NetworkManagerWifi)
    manager._create_ap_process = None
    manager._tasks = []
    manager._settings_manager = MagicMock()
    manager._create_virtual_interface = AsyncMock(return_value=True)  # type: ignore[method-assign]
    manager._monitor_create_ap_output = AsyncMock()  # type: ignore[method-assign]
    manager.hotspot_credentials = MagicMock(  # type: ignore[method-assign]
        return_value=WifiCredentials(ssid="BlueOS", password="blueosrocks")
    )
    return manager


def _create_ap_printing(*lines: str) -> MagicMock:
    process = MagicMock(pid=42)
    process.poll.return_value = None
    process.stdout.readline.side_effect = [f"{line}\n" for line in lines]
    return process


@pytest.fixture(name="logged")
def logged_messages() -> Any:
    messages: List[str] = []
    sink = logger.add(lambda message: messages.append(str(message)), level="WARNING")
    yield messages
    logger.remove(sink)


async def test_enable_hotspot_raises_when_saving_the_setting_fails(
    logged: List[str],
) -> None:
    manager = _manager()
    error = OSError("disk full")
    manager._settings_manager.save.side_effect = error

    with patch(f"{MODULE}.subprocess.Popen", return_value=_create_ap_printing("Done")):
        with pytest.raises(OSError) as raised:
            await manager.enable_hotspot()

    assert raised.value is error
    assert any("disk full" in message for message in logged)
    for task in manager._tasks:
        task.cancel()


async def test_enable_hotspot_raises_when_create_ap_cannot_start(
    logged: List[str],
) -> None:
    manager = _manager()

    with patch(f"{MODULE}.subprocess.Popen", side_effect=FileNotFoundError("create_ap")):
        with pytest.raises(FileNotFoundError):
            await manager.enable_hotspot()

    assert any("create_ap" in message for message in logged)
    manager._settings_manager.save.assert_not_called()


async def test_enable_hotspot_raises_when_create_ap_reports_an_error() -> None:
    manager = _manager()

    with patch(
        f"{MODULE}.subprocess.Popen",
        return_value=_create_ap_printing("ERROR: no channel"),
    ):
        with pytest.raises(CreateAPException, match="no channel"):
            await manager.enable_hotspot()

    manager._settings_manager.save.assert_not_called()


async def test_enable_hotspot_raises_when_the_virtual_interface_fails(
    logged: List[str],
) -> None:
    manager = _manager()
    manager._create_virtual_interface = AsyncMock(return_value=False)  # type: ignore[method-assign]

    with patch(f"{MODULE}.subprocess.Popen") as popen:
        with pytest.raises(CreateAPException, match="virtual interface"):
            await manager.enable_hotspot()

    popen.assert_not_called()
    manager._settings_manager.save.assert_not_called()
    assert any("virtual interface" in message for message in logged)


async def test_enable_hotspot_raises_when_create_ap_exits_without_done(
    logged: List[str],
) -> None:
    manager = _manager()
    process = _create_ap_printing("Config dir: /tmp/create_ap")
    process.poll.return_value = 1
    process.stdout.readline.side_effect = ["Config dir: /tmp/create_ap\n", ""]

    with patch(f"{MODULE}.subprocess.Popen", return_value=process):
        with pytest.raises(CreateAPException, match="exited"):
            await manager.enable_hotspot()

    manager._settings_manager.save.assert_not_called()
    assert any("Failed to start create_ap" in message for message in logged)


async def test_enable_hotspot_raises_when_create_ap_does_not_start_in_time(
    logged: List[str],
) -> None:
    manager = _manager()
    process = _create_ap_printing()
    process.stdout.readline.side_effect = None
    process.stdout.readline.return_value = ""
    loop = MagicMock()
    loop.time.side_effect = [0, 31]

    with patch(f"{MODULE}.subprocess.Popen", return_value=process), patch(
        f"{MODULE}.asyncio.get_event_loop", return_value=loop
    ):
        with pytest.raises(CreateAPException, match="30 s"):
            await manager.enable_hotspot()

    manager._settings_manager.save.assert_not_called()
    assert any("Timeout waiting" in message for message in logged)


async def test_enable_hotspot_returns_true_and_saves_when_create_ap_is_done() -> None:
    manager = _manager()

    with patch(f"{MODULE}.subprocess.Popen", return_value=_create_ap_printing("Done")):
        assert await manager.enable_hotspot() is True

    assert manager._settings_manager.settings.hotspot_enabled is True
    manager._settings_manager.save.assert_called_once()
    for task in manager._tasks:
        task.cancel()


async def test_hotspot_watchdog_keeps_running_when_a_start_fails(
    logged: List[str],
) -> None:
    manager = _manager()
    manager._settings_manager.settings.hotspot_enabled = True
    manager._settings_manager.settings.smart_hotspot_enabled = True
    manager.enable_hotspot = AsyncMock(side_effect=OSError("disk full"))  # type: ignore[method-assign]
    manager.status = AsyncMock(return_value=WifiStatus(state="disconnected"))  # type: ignore[method-assign]
    manager.hotspot_is_running = AsyncMock(return_value=False)  # type: ignore[method-assign]
    sleeps = 0

    async def sleep(_seconds: float) -> None:
        nonlocal sleeps
        sleeps += 1
        if sleeps == 4:
            raise asyncio.CancelledError

    with patch(f"{MODULE}.asyncio.sleep", sleep):
        with pytest.raises(asyncio.CancelledError):
            await manager.hotspot_watchdog()

    assert manager.enable_hotspot.await_count == 3
    assert sum("disk full" in message for message in logged) == 3
