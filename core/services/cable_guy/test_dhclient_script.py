import subprocess
from pathlib import Path

import pytest


def _run_dhclient_script(tmp_path: Path, **env: str) -> tuple[str, str]:
    (tmp_path / "ip").write_text(f'#!/bin/sh\necho "$@" >> {tmp_path}/ip.log\n')
    (tmp_path / "stock").write_text('#!/bin/sh\necho "old=${old_ip_address-unset}" > ' + f"{tmp_path}/stock.log\n")
    for name in ("ip", "stock"):
        (tmp_path / name).chmod(0o755)
    script = Path(__file__).with_name("dhclient-script")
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


def test_script_does_not_run_the_stock_flush_on_timeout(tmp_path: Path) -> None:
    (tmp_path / "stock").write_text("#!/bin/sh\ntouch " + f"{tmp_path}/stock.log\n")
    (tmp_path / "stock").chmod(0o755)
    script = Path(__file__).with_name("dhclient-script")
    environment = {"PATH": "/usr/bin:/bin", "STOCK_DHCLIENT_SCRIPT": f"{tmp_path}/stock", "reason": "TIMEOUT"}
    assert subprocess.run([str(script)], env=environment, check=False).returncode != 0
    assert not (tmp_path / "stock.log").exists()
