import sys
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

_CABLE_GUY_DIR = str(Path(__file__).resolve().parent)
sys.path.insert(0, _CABLE_GUY_DIR)
# Root pytest also finds other services' top-level modules (e.g. ardupilot_manager/typedefs.py).
_mod = sys.modules.get("typedefs")
if _mod is not None and not str(getattr(_mod, "__file__", "")).startswith(_CABLE_GUY_DIR):
    del sys.modules["typedefs"]

from networksetup import DHCPCD, NetworkHandlerDetector, NetworkManagerHandler

pytestmark = pytest.mark.asyncio


def _detect(handler: type, found: bool) -> Any:
    return mock.patch.object(handler, "detect", mock.AsyncMock(return_value=found))


async def test_network_manager_is_tried_before_dhcpcd() -> None:
    with _detect(NetworkManagerHandler, True), _detect(DHCPCD, True):
        assert isinstance(await NetworkHandlerDetector().getHandler(), NetworkManagerHandler)


async def test_dhcpcd_is_used_when_network_manager_is_absent() -> None:
    with _detect(NetworkManagerHandler, False), _detect(DHCPCD, True):
        assert isinstance(await NetworkHandlerDetector().getHandler(), DHCPCD)


async def test_no_handler_detected_raises() -> None:
    with _detect(NetworkManagerHandler, False), _detect(DHCPCD, False):
        with pytest.raises(RuntimeError):
            await NetworkHandlerDetector().getHandler()


async def test_the_detected_handler_is_the_one_that_was_asked_and_the_others_are_closed() -> None:
    sockets = [mock.Mock(), mock.Mock()]
    with mock.patch("networksetup.IPRoute", side_effect=sockets) as ip_route:
        with _detect(NetworkManagerHandler, False), _detect(DHCPCD, True):
            handler = await NetworkHandlerDetector().getHandler()
    assert ip_route.call_count == 2
    assert handler.ipr is sockets[1]
    sockets[0].close.assert_called_once()
    sockets[1].close.assert_not_called()
