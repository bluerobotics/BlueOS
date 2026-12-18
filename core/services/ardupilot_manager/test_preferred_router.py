from unittest.mock import AsyncMock, MagicMock

import pytest
from autopilot_manager import AutoPilotManager
from mavlink_proxy.Manager import Manager
from typedefs import TLogMode

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(5)]


async def test_manager_keeps_router_when_name_is_unknown() -> None:
    manager = Manager.__new__(Manager)
    manager.tool = MagicMock(exit=AsyncMock())
    manager.should_be_running = True

    with pytest.raises(ValueError, match="Interface is not ok or does not exist"):
        await manager.set_preferred_router("not-installed")

    manager.tool.exit.assert_not_called()
    assert manager.should_be_running


async def test_autopilot_manager_does_not_save_rejected_router() -> None:
    autopilot = AutoPilotManager.__new__(AutoPilotManager)
    autopilot._settings_manager = MagicMock()
    autopilot.mavlink_manager = MagicMock(set_preferred_router=AsyncMock(side_effect=ValueError("unknown")))
    autopilot.autopilot_default_endpoints = []

    with pytest.raises(ValueError):
        await autopilot._set_preferred_router_locked("not-installed", TLogMode.always)

    autopilot._settings_manager.save.assert_not_called()
    autopilot.mavlink_manager.set_tlog_mode.assert_not_called()
    assert autopilot._settings_manager.settings.tlog_mode != TLogMode.always


async def test_autopilot_manager_saves_after_router_change() -> None:
    calls: list[str] = []
    autopilot = AutoPilotManager.__new__(AutoPilotManager)
    autopilot._settings_manager = MagicMock(save=lambda: calls.append("save"))
    autopilot.mavlink_manager = MagicMock(set_preferred_router=AsyncMock(side_effect=lambda *_: calls.append("swap")))
    autopilot.autopilot_default_endpoints = []

    await autopilot._set_preferred_router_locked("MAVLink-Server", TLogMode.always)

    assert calls == ["swap", "save"]
    autopilot.mavlink_manager.set_preferred_router.assert_awaited_once_with("MAVLink-Server", [], TLogMode.always)
    assert autopilot._settings_manager.settings.preferred_router == "MAVLink-Server"
    assert autopilot._settings_manager.settings.tlog_mode == TLogMode.always


async def test_manager_keeps_tlog_mode_when_name_is_unknown() -> None:
    manager = Manager.__new__(Manager)
    manager.tool = MagicMock(exit=AsyncMock())

    with pytest.raises(ValueError):
        await manager.set_preferred_router("not-installed", tlog_mode=TLogMode.always)

    manager.tool.set_tlog_mode.assert_not_called()
