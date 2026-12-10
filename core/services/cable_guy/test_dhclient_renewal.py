import asyncio
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional
from unittest import mock

import pytest

_CABLE_GUY_DIR = str(Path(__file__).resolve().parent)
_SHARED_NAMES = ("api", "config", "networksetup", "typedefs")


def _is_shared(name: str) -> bool:
    return name.split(".")[0] in _SHARED_NAMES


# Root pytest also finds other services' top-level modules (config, typedefs, api). Import cable_guy's own copies
# in isolation, so they neither see the others nor stay in sys.modules. Other modules, sdbus too, stay loaded.
_others = {name: module for name, module in sys.modules.items() if _is_shared(name)}
for _name in _others:
    del sys.modules[_name]
try:
    # api.manager creates its settings file at import: keep it out of the real home folder.
    with mock.patch.object(sys, "path", [_CABLE_GUY_DIR, *sys.path]), mock.patch.dict(
        os.environ, {"XDG_CONFIG_HOME": tempfile.mkdtemp()}
    ):
        with mock.patch("sdbus.sd_bus_open_system"), mock.patch("sdbus.set_default_bus"):
            import networksetup
            from api.manager import EthernetManager
            from typedefs import AddressMode, InterfaceAddress, NetworkInterface
finally:
    for _name in [name for name in sys.modules if _is_shared(name)]:
        del sys.modules[_name]
    sys.modules.update(_others)


def test_bookworm_dhclient_goes_to_the_background_at_once() -> None:
    command = networksetup.NetworkManagerHandler._dhclient_args("eth0")
    assert " -nw " in command
    assert " -d " not in command and "timeout" not in command
    assert "-lf /var/lib/dhcp/dhclient-eth0.leases" in command
    assert "-sf " in command and "cable_guy/dhclient-script" in command


def _trigger(running: bool, addresses: list[Optional[str]]) -> tuple[mock.Mock, mock.Mock, Optional[str]]:
    handler = networksetup.NetworkManagerHandler()
    with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0 if running else 1)) as run:
        with mock.patch("os.popen") as popen, mock.patch("time.sleep"):
            with mock.patch.object(handler, "get_interface_dynamic_ip", side_effect=addresses):
                address = handler.trigger_dynamic_ip_acquisition("eth0")
    return run, popen, address


def test_trigger_starts_a_client_and_waits_for_the_address() -> None:
    run, popen, address = _trigger(running=False, addresses=[None, None, None, "1.2.3.4"])
    pattern = networksetup.NetworkManagerHandler._dhclient_pattern("eth0")
    assert run.call_args.args[0] == ["pgrep", "-f", "-x", pattern]
    assert popen.call_args.args[0].startswith("dhclient -nw -v ")
    assert address == "1.2.3.4"


def test_trigger_gives_up_waiting_for_a_slow_server_and_leaves_the_client_running() -> None:
    _, popen, address = _trigger(running=False, addresses=[None] * 11)
    popen.assert_called_once()
    assert address is None


def test_trigger_keeps_a_client_that_already_runs() -> None:
    run, popen, address = _trigger(running=True, addresses=["1.2.3.4"])
    popen.assert_not_called()
    assert [call.args[0][0] for call in run.call_args_list] == ["pgrep"]
    assert address == "1.2.3.4"


def test_trigger_replaces_a_client_that_has_no_address_after_60_s() -> None:
    run, _, _ = _trigger(running=False, addresses=[None] * 11)
    pattern = networksetup.NetworkManagerHandler._dhclient_pattern("eth0")
    assert run.call_args_list[0].args[0] == ["pkill", "-KILL", "-O", "60", "-f", "-x", pattern]


def test_dhclient_asks_again_every_10_s_after_its_first_minute() -> None:
    config = Path(networksetup.__file__).with_name("dhclient.conf").read_text(encoding="utf-8")
    assert "retry 10;" in config
    assert (
        f"-cf {Path(networksetup.__file__).with_name('dhclient.conf')} "
        in networksetup.NetworkManagerHandler._dhclient_args("eth0")
    )


@pytest.mark.parametrize(("restart", "stops"), [(True, True), (False, False)])
def test_asking_for_a_dynamic_ip_stops_the_client_only_on_request(restart: bool, stops: bool) -> None:
    manager = object.__new__(EthernetManager)
    manager.network_handler = mock.Mock()
    manager._dhcp_servers = []
    manager.add_static_ip = mock.Mock()  # type: ignore[method-assign]
    manager.trigger_dynamic_ip_acquisition("eth0", restart=restart)
    assert manager.network_handler.stop_dynamic_ip_acquisition.called is stops


def test_stop_kills_only_the_client_of_the_interface_without_running_its_script() -> None:
    handler = networksetup.NetworkManagerHandler()
    with mock.patch("subprocess.run") as run:
        handler.stop_dynamic_ip_acquisition("eth0")
    assert run.call_args.args[0] == ["pkill", "-KILL", "-f", "-x", re.escape(handler._dhclient_args("eth0"))]


def _run_dhclient_script(tmp_path: Path, **env: str) -> tuple[str, str]:
    (tmp_path / "ip").write_text(f'#!/bin/sh\necho "$@" >> {tmp_path}/ip.log\n')
    (tmp_path / "stock").write_text('#!/bin/sh\necho "old=${old_ip_address-unset}" > ' + f"{tmp_path}/stock.log\n")
    for name in ("ip", "stock"):
        (tmp_path / name).chmod(0o755)
    script = Path(networksetup.__file__).with_name("dhclient-script")
    environment = {
        "PATH": f"{tmp_path}:/usr/bin:/bin",
        "STOCK_DHCLIENT_SCRIPT": f"{tmp_path}/stock",
        "interface": "eth0",
    }
    subprocess.run([str(script)], env=environment | env, check=True)
    ip_log = tmp_path / "ip.log"
    return (ip_log.read_text() if ip_log.exists() else ""), (tmp_path / "stock.log").read_text()


@pytest.mark.parametrize("reason", ["EXPIRE", "FAIL", "RELEASE", "STOP"])
def test_script_drops_only_the_leased_address_when_the_lease_ends(tmp_path: Path, reason: str) -> None:
    ip_log, stock_log = _run_dhclient_script(
        tmp_path, reason=reason, old_ip_address="192.168.0.147", old_subnet_mask="255.255.255.0"
    )
    assert ip_log == "-4 addr del 192.168.0.147/255.255.255.0 dev eth0\n"
    assert stock_log == "old=unset\n"


def test_script_drops_the_old_address_when_the_lease_changes(tmp_path: Path) -> None:
    ip_log, stock_log = _run_dhclient_script(
        tmp_path, reason="REBIND", old_ip_address="10.0.0.5", new_ip_address="10.0.1.5", old_subnet_mask="255.255.255.0"
    )
    assert ip_log == "-4 addr del 10.0.0.5/255.255.255.0 dev eth0\n"
    assert stock_log == "old=unset\n"


@pytest.mark.parametrize("reason", ["RENEW", "REBIND", "BOUND"])
def test_script_keeps_the_address_when_the_lease_renews(tmp_path: Path, reason: str) -> None:
    ip_log, stock_log = _run_dhclient_script(
        tmp_path, reason=reason, old_ip_address="10.0.0.5", new_ip_address="10.0.0.5", old_subnet_mask="255.255.255.0"
    )
    assert ip_log == ""
    assert stock_log == "old=10.0.0.5\n"


def _manager_removing(static: bool) -> mock.Mock:
    manager = object.__new__(EthernetManager)
    handler = mock.Mock()
    manager.network_handler = handler
    manager._dhcp_servers = []
    manager.is_static_ip = mock.Mock(return_value=static)  # type: ignore[method-assign]
    manager._is_dhcp_server_running_on_interface = mock.Mock(return_value=False)  # type: ignore[method-assign]
    manager.get_saved_interface_by_name = mock.Mock(return_value=None)  # type: ignore[method-assign]
    manager.remove_ip("eth0", "192.168.0.147")
    return handler


def test_removing_a_dynamic_address_stops_the_client_after_the_removal() -> None:
    handler = _manager_removing(static=False)
    assert [call[0] for call in handler.mock_calls] == ["remove_static_ip", "stop_dynamic_ip_acquisition"]


def test_removing_a_static_address_keeps_the_client() -> None:
    _manager_removing(static=True).stop_dynamic_ip_acquisition.assert_not_called()


def test_script_does_not_run_the_stock_flush_on_timeout(tmp_path: Path) -> None:
    (tmp_path / "stock").write_text("#!/bin/sh\ntouch " + f"{tmp_path}/stock.log\n")
    (tmp_path / "stock").chmod(0o755)
    script = Path(networksetup.__file__).with_name("dhclient-script")
    environment = {"PATH": "/usr/bin:/bin", "STOCK_DHCLIENT_SCRIPT": f"{tmp_path}/stock", "reason": "TIMEOUT"}
    assert subprocess.run([str(script)], env=environment, check=False).returncode != 0
    assert not (tmp_path / "stock.log").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("addresses", "stops"), [([], True), ([InterfaceAddress(ip="0.0.0.0", mode=AddressMode.Client)], False)]
)
async def test_configuration_without_a_client_address_stops_the_client(
    addresses: list[InterfaceAddress], stops: bool
) -> None:
    interface = NetworkInterface(name="eth0", addresses=addresses, routes=[])
    manager = object.__new__(EthernetManager)
    handler = mock.Mock(cleanup_interface_connections=mock.AsyncMock())
    manager.network_handler = handler
    manager._dhcp_servers = []
    manager.config_mutex = asyncio.Lock()
    manager.ipr = mock.Mock()
    manager.get_interfaces = mock.Mock(return_value=[interface])  # type: ignore[method-assign]
    manager._get_interface_index = mock.Mock(return_value=1)  # type: ignore[method-assign]
    manager._set_routes_configuration = mock.Mock()  # type: ignore[method-assign]
    manager.trigger_dynamic_ip_acquisition = mock.Mock()  # type: ignore[method-assign]
    await manager.set_configuration(interface)
    assert handler.stop_dynamic_ip_acquisition.called is stops
