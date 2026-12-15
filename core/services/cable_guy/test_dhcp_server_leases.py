import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator
from unittest.mock import MagicMock

import appdirs
import psutil
import pyroute2
import pytest

_CABLE_GUY_DIR = str(Path(__file__).resolve().parent)
_MODULES = ("api", "api.dns", "api.manager", "api.settings", "config", "networksetup", "typedefs")


@pytest.fixture(name="manager_module")
def fixture_manager_module(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Any]:
    # The manager opens netlink sockets and the system D-Bus on import, which only exists on a vehicle.
    previous = {name: sys.modules.pop(name, None) for name in _MODULES}
    monkeypatch.syspath_prepend(_CABLE_GUY_DIR)
    monkeypatch.setattr(appdirs, "user_config_dir", lambda *args, **kwargs: str(tmp_path / "cable-guy"))
    for name in ("IW", "IPRoute", "NDB"):
        monkeypatch.setattr(pyroute2, name, MagicMock())
    sys.modules["networksetup"] = SimpleNamespace(AbstractNetworkHandler=object, NetworkHandlerDetector=object)  # type: ignore[assignment]
    monkeypatch.setattr(psutil, "net_if_addrs", lambda: {"eth0": []})

    from api import manager  # pylint: disable=import-outside-toplevel

    yield manager

    for name, module in previous.items():
        sys.modules.pop(name, None)
        if module is not None:
            sys.modules[name] = module


def test_dhcp_server_leases_survive_a_core_container_restart(manager_module: Any, tmp_path: Path) -> None:
    dnsmasq = MagicMock()
    manager_module.DHCPServerManager = dnsmasq
    ethernet = manager_module.EthernetManager()
    ethernet.add_static_ip = MagicMock()  # type: ignore[method-assign]
    ethernet.get_saved_interface_by_name = MagicMock(return_value=None)  # type: ignore[method-assign]
    ethernet._update_interface_settings = MagicMock()  # type: ignore[method-assign]

    ethernet.add_dhcp_server_to_interface("eth0", "192.168.2.2")

    kwargs = dnsmasq.call_args.kwargs
    # /var/lib/dnsmasq lives in the container, only the config folder is bound to the host.
    assert kwargs["lease_dir"] == tmp_path / "cable-guy"
    assert kwargs["lease_time"] == "30d"
