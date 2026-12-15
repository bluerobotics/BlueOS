from typing import Literal, TypedDict

from blueos.http import request


# Mirrors core/services/cable_guy/typedefs.py
class InterfaceAddress(TypedDict):
    ip: str
    mode: Literal["client", "backup_server", "server", "unmanaged"]


class InterfaceInfo(TypedDict):
    connected: bool
    number_of_disconnections: int
    priority: int


class Route(TypedDict):
    destination: str
    gateway: str | None
    priority: int | None
    managed: bool


class NetworkInterface(TypedDict):
    name: str
    addresses: list[InterfaceAddress]
    info: InterfaceInfo | None
    priority: int | None
    routes: list[Route]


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

    def ethernet(self, interface: str) -> NetworkInterface:
        interfaces: list[NetworkInterface] = request("GET", f"{self.url}/ethernet")
        return next(item for item in interfaces if item["name"] == interface)

    def set_interfaces_priority(self, names: list[str]) -> None:
        """Highest priority first, spread like the frontend's priority menu does"""
        request(
            "POST",
            f"{self.url}/set_interfaces_priority",
            [{"name": name, "priority": index * 1000} for index, name in enumerate(names)],
        )

    def dhcp_leases(self, interface: str) -> list[DhcpLease]:
        leases: dict[str, list[DhcpLease]] = request("GET", f"{self.url}/dhcp/leases/{interface}")
        return leases.get(interface, [])
