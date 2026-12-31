import asyncio
import shutil
import subprocess
from ipaddress import IPv4Address
from pathlib import Path
from unittest.mock import AsyncMock

import psutil
import pytest

from ..DHCPServerManager import Dnsmasq


@pytest.mark.asyncio
async def test_details_carry_the_lease_range_addresses(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # There is no interface, dnsmasq binary or server to start on a test machine
    monkeypatch.setattr(psutil, "net_if_stats", lambda: {"eth0": None})
    monkeypatch.setattr(shutil, "which", lambda _name: "/usr/sbin/dnsmasq")
    monkeypatch.setattr(subprocess, "check_output", lambda _command: b"")
    monkeypatch.setattr(Dnsmasq, "start", AsyncMock())
    server = Dnsmasq("eth0", IPv4Address("192.168.2.2"), lease_dir=tmp_path)
    await asyncio.sleep(0)
    (tmp_path / "dnsmasq-eth0.leases").write_text(
        "1798675200 dc:a6:32:01:02:03 192.168.2.150 topside 01:dc:a6:32:01:02:03\n", encoding="utf-8"
    )

    details = server.details.model_dump(mode="json")

    assert details["lease_range"] == ["192.168.2.101", "192.168.2.200"]
    assert [lease["ip"] for lease in details["leases"]] == ["192.168.2.150"]
