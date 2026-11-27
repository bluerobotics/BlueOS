from typing import TypedDict

from blueos.http import request


# Mirrors core/libs/commonwealth/src/commonwealth/utils/DHCPServerManager.py
class DhcpLease(TypedDict):
    mac: str
    ip: str
    expires_epoch: int | None
    expires_at: str | None
    hostname: str | None
    client_id: str | None


class CableGuy:
    def __init__(self, base_url: str) -> None:
        self.url = f"{base_url}/cable-guy/v1.0"

    def dhcp_leases(self, interface: str) -> list[DhcpLease]:
        leases: dict[str, list[DhcpLease]] = request("GET", f"{self.url}/dhcp/leases/{interface}")
        return leases.get(interface, [])
