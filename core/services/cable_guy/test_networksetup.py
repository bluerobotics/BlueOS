import sys
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from pyroute2.netlink.rtnl import rtprotos, rtscopes

_CABLE_GUY_DIR = str(Path(__file__).resolve().parent)
sys.path.insert(0, _CABLE_GUY_DIR)
# Root pytest also finds other services' top-level modules (e.g. ardupilot_manager/typedefs.py).
_mod = sys.modules.get("typedefs")
if _mod is not None and not str(getattr(_mod, "__file__", "")).startswith(_CABLE_GUY_DIR):
    del sys.modules["typedefs"]

from networksetup import (
    DHCPCD,
    AbstractNetworkHandler,
    NetworkHandlerDetector,
    NetworkManagerHandler,
)

pytestmark = pytest.mark.asyncio


class NetlinkMessage(dict[str, Any]):
    def __init__(self, attrs: dict[str, Any], **fields: Any) -> None:
        super().__init__(**fields)
        self["attrs"] = list(attrs.items())

    def get_attr(self, name: str) -> Any:
        return dict(self["attrs"]).get(name)


def make_handler() -> tuple[AbstractNetworkHandler, mock.MagicMock]:
    with mock.patch("networksetup.IPRoute") as iproute:
        return AbstractNetworkHandler(), iproute.return_value


def test_existing_static_ip_restores_missing_connected_route() -> None:
    handler, ipr = make_handler()
    ipr.link_lookup.return_value = [3]
    ipr.get_addr.return_value = [NetlinkMessage({"IFA_ADDRESS": "192.168.2.2"})]
    ipr.get_routes.return_value = [
        NetlinkMessage({"RTA_DST": "192.168.2.0"}, dst_len=24, proto=rtprotos["RTPROT_DHCP"])
    ]

    handler.add_static_ip("eth0", "192.168.2.2")

    ipr.addr.assert_not_called()
    ipr.route.assert_called_once_with(
        "add",
        dst="192.168.2.0/24",
        oif=3,
        scope=rtscopes["RT_SCOPE_LINK"],
        proto=rtprotos["RTPROT_KERNEL"],
        prefsrc="192.168.2.2",
    )


def test_existing_connected_route_is_not_duplicated() -> None:
    handler, ipr = make_handler()
    ipr.link_lookup.return_value = [3]
    ipr.get_addr.return_value = [NetlinkMessage({"IFA_ADDRESS": "192.168.2.2"})]
    ipr.get_routes.return_value = [
        NetlinkMessage({"RTA_DST": "192.168.2.0"}, dst_len=24, proto=rtprotos["RTPROT_KERNEL"])
    ]

    handler.add_static_ip("eth0", "192.168.2.2")

    ipr.route.assert_not_called()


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
