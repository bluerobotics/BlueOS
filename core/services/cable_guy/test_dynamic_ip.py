import asyncio
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import appdirs
import psutil
import pyroute2
import pytest
from fastapi.testclient import TestClient

_CABLE_GUY_DIR = str(Path(__file__).resolve().parent)
_MODULES = ("api", "api.dns", "api.manager", "api.settings", "config", "main", "networksetup", "typedefs")


def import_cable_guy(monkeypatch: pytest.MonkeyPatch, config_dir: Path) -> Any:
    # The manager opens netlink sockets and the system D-Bus on import, which only exists on a vehicle.
    # Each setitem records the original entry, so monkeypatch restores it even when the import below raises.
    for name in _MODULES:
        monkeypatch.setitem(sys.modules, name, None)
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.syspath_prepend(_CABLE_GUY_DIR)
    monkeypatch.setattr(appdirs, "user_config_dir", lambda *args, **kwargs: str(config_dir))
    for name in ("IW", "IPRoute", "NDB"):
        monkeypatch.setattr(pyroute2, name, MagicMock())
    monkeypatch.setitem(
        sys.modules, "networksetup", SimpleNamespace(AbstractNetworkHandler=object, NetworkHandlerDetector=object)
    )
    monkeypatch.setattr(psutil, "net_if_addrs", lambda: {"enx0a1b2c": []})

    import main  # pylint: disable=import-outside-toplevel

    return main


@pytest.fixture(name="cable_guy")
def fixture_cable_guy(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    main = import_cable_guy(monkeypatch, tmp_path)
    main.manager.network_handler = MagicMock()
    main.manager.save = MagicMock()
    return main


def test_failed_import_does_not_leak_the_stubs(tmp_path: Path) -> None:
    not_a_directory = tmp_path / "file"
    not_a_directory.touch()
    before = {name: sys.modules.get(name) for name in _MODULES}

    with pytest.MonkeyPatch.context() as monkeypatch:
        with pytest.raises(FileExistsError):
            import_cable_guy(monkeypatch, not_a_directory)

    assert {name: sys.modules.get(name) for name in _MODULES} == before


def saved_names(main: Any) -> list[str]:
    return [interface.name for interface in main.manager._settings.content]


def test_unknown_interface_is_rejected_and_not_saved(cable_guy: Any) -> None:
    client = TestClient(cable_guy.app)

    response = client.post("/v1.0/dynamic_ip", params={"interface_name": "nonexistent0"})

    assert response.status_code == 400
    assert "nonexistent0" in response.json()["detail"]
    assert "nonexistent0" not in saved_names(cable_guy)
    cable_guy.manager.network_handler.trigger_dynamic_ip_acquisition.assert_not_called()


def test_client_marker_is_saved_after_the_trigger_succeeds(cable_guy: Any) -> None:
    client = TestClient(cable_guy.app)

    response = client.post("/v1.0/dynamic_ip", params={"interface_name": "enx0a1b2c"})

    assert response.status_code == 200
    cable_guy.manager.network_handler.trigger_dynamic_ip_acquisition.assert_called_once_with("enx0a1b2c")
    assert "enx0a1b2c" in saved_names(cable_guy)


def test_client_marker_is_not_saved_when_the_handler_raises(cable_guy: Any) -> None:
    cable_guy.manager.network_handler.trigger_dynamic_ip_acquisition.side_effect = RuntimeError("dhclient failed")
    client = TestClient(cable_guy.app, raise_server_exceptions=False)

    response = client.post("/v1.0/dynamic_ip", params={"interface_name": "enx0a1b2c"})

    assert response.status_code == 500
    assert "enx0a1b2c" not in saved_names(cable_guy)


@pytest.fixture(name="no_lease")
def fixture_no_lease(cable_guy: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    from typedefs import (  # pylint: disable=import-outside-toplevel
        AddressMode,
        InterfaceAddress,
        NetworkInterface,
    )

    # The eth0 profile after the backup DHCP server is disabled, on a network without a DHCP server
    static_ip = InterfaceAddress(ip="192.168.2.2", mode=AddressMode.Unmanaged)
    marker = InterfaceAddress(ip="0.0.0.0", mode=AddressMode.Client)
    cable_guy.manager._settings.content = [NetworkInterface(name="eth0", addresses=[marker, static_ip], routes=[])]
    current = NetworkInterface(name="eth0", addresses=[static_ip], routes=[])
    monkeypatch.setattr(cable_guy.manager, "get_ethernet_interfaces", lambda *args, **kwargs: [current])
    clock = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    lease = InterfaceAddress(ip="192.168.2.150", mode=AddressMode.Client)
    return SimpleNamespace(manager=cable_guy.manager, current=current, clock=clock, lease=lease)


def mismatched(no_lease: Any) -> list[str]:
    return [interface.name for interface in no_lease.manager.config_mismatch()]


def test_missing_lease_is_not_asked_for_on_every_watchdog_cycle(no_lease: Any) -> None:
    assert mismatched(no_lease) == ["eth0"]
    no_lease.clock[0] += 10
    assert not mismatched(no_lease)
    no_lease.clock[0] += 50
    assert mismatched(no_lease) == ["eth0"]


def test_lost_lease_is_asked_for_at_once(no_lease: Any) -> None:
    assert mismatched(no_lease) == ["eth0"]
    no_lease.current.addresses.append(no_lease.lease)
    no_lease.clock[0] += 10
    assert not mismatched(no_lease)
    no_lease.current.addresses.remove(no_lease.lease)
    no_lease.clock[0] += 10
    assert mismatched(no_lease) == ["eth0"]


def test_missing_static_ip_is_applied_at_once(no_lease: Any) -> None:
    assert mismatched(no_lease) == ["eth0"]
    no_lease.current.addresses.clear()
    no_lease.clock[0] += 10
    assert mismatched(no_lease) == ["eth0"]


def test_address_on_unknown_interface_is_rejected_and_not_saved(cable_guy: Any) -> None:
    client = TestClient(cable_guy.app)

    response = client.post("/v1.0/address", params={"interface_name": "nonexistent0", "ip_address": "10.99.99.99"})

    assert response.status_code == 400
    assert "nonexistent0" in response.json()["detail"]
    assert "nonexistent0" not in saved_names(cable_guy)
    cable_guy.manager.network_handler.add_static_ip.assert_not_called()


@pytest.mark.parametrize(
    "route, params",
    [
        ("/v1.0/dynamic_ip", {}),
        ("/v1.0/address", {"ip_address": "10.99.99.99"}),
    ],
)
def test_wifi_interface_is_rejected_and_not_saved(
    cable_guy: Any, monkeypatch: pytest.MonkeyPatch, route: str, params: dict[str, str]
) -> None:
    monkeypatch.setattr(psutil, "net_if_addrs", lambda: {"enx0a1b2c": [], "wlan0": []})
    monkeypatch.setattr(cable_guy.manager, "_get_wifi_interfaces", lambda: ["wlan0"])
    client = TestClient(cable_guy.app)

    response = client.post(route, params={"interface_name": "wlan0", **params})

    assert response.status_code == 400
    assert "wlan0" in response.json()["detail"]
    assert "wlan0" not in saved_names(cable_guy)
    cable_guy.manager.network_handler.trigger_dynamic_ip_acquisition.assert_not_called()
    cable_guy.manager.network_handler.add_static_ip.assert_not_called()


def test_address_on_ethernet_interface_is_added_and_saved(cable_guy: Any) -> None:
    client = TestClient(cable_guy.app)

    response = client.post("/v1.0/address", params={"interface_name": "enx0a1b2c", "ip_address": "10.99.99.99"})

    assert response.status_code == 200
    cable_guy.manager.network_handler.add_static_ip.assert_called_once_with("enx0a1b2c", "10.99.99.99")
    assert "enx0a1b2c" in saved_names(cable_guy)


def ethernet_and_wifi(cable_guy: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(psutil, "net_if_addrs", lambda: {"enx0a1b2c": [], "wlan0": []})
    monkeypatch.setattr(cable_guy.manager, "_get_wifi_interfaces", lambda: ["wlan0"])


@pytest.mark.parametrize(
    "route, params",
    [
        ("/v1.0/dynamic_ip", {}),
        ("/v1.0/address", {"ip_address": "10.99.99.99"}),
    ],
)
def test_wifi_interface_error_says_it_is_wifi(
    cable_guy: Any, monkeypatch: pytest.MonkeyPatch, route: str, params: dict[str, str]
) -> None:
    ethernet_and_wifi(cable_guy, monkeypatch)
    client = TestClient(cable_guy.app)

    wifi = client.post(route, params={"interface_name": "wlan0", **params})
    missing = client.post(route, params={"interface_name": "nonexistent0", **params})

    assert wifi.status_code == 400
    assert wifi.json()["detail"] == (
        "Interface 'wlan0' is a Wi-Fi interface. Addresses can only be set on Ethernet interfaces."
    )
    assert missing.status_code == 400
    assert missing.json()["detail"] == "No interface with name 'nonexistent0' is present."


def test_saved_wifi_and_missing_interfaces_are_skipped_at_startup(
    cable_guy: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from typedefs import (  # pylint: disable=import-outside-toplevel
        AddressMode,
        InterfaceAddress,
        NetworkInterface,
    )

    ethernet_and_wifi(cable_guy, monkeypatch)
    marker = InterfaceAddress(ip="0.0.0.0", mode=AddressMode.Client)
    static_ip = InterfaceAddress(ip="192.168.2.2", mode=AddressMode.Unmanaged)
    saved = [
        NetworkInterface(name="wlan0", addresses=[marker], routes=[]),
        NetworkInterface(name="nonexistent0", addresses=[marker], routes=[]),
        NetworkInterface(name="enx0a1b2c", addresses=[static_ip], routes=[]),
    ]
    cable_guy.manager._settings.content = list(saved)

    applied: list[str] = []

    async def record(interface: Any, _watchdog_call: bool = False) -> None:
        applied.append(interface.name)

    class Detector:
        async def getHandler(self) -> Any:  # pylint: disable=invalid-name
            return MagicMock()

    monkeypatch.setattr(sys.modules["api.manager"], "NetworkHandlerDetector", Detector)
    monkeypatch.setattr(cable_guy.manager, "set_configuration", record)

    asyncio.run(cable_guy.manager.initialize())

    assert applied == ["enx0a1b2c"]
    assert cable_guy.manager._settings.content == saved
