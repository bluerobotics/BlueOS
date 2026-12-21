from contextlib import AbstractContextManager
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network
from typing import Protocol

# The router's network, its access points are bridged to it
ROUTER_NETWORK = IPv4Network("192.168.1.0/24")


@dataclass(frozen=True)
class WifiNetwork:
    ssid: str
    # Empty for an open network
    passphrase: str = ""


class Router(Protocol):
    """The router the vehicle's ethernet is plugged into"""

    def without_internet(self) -> AbstractContextManager[None]:
        ...

    def without_dhcp_server(self) -> AbstractContextManager[None]:
        ...

    def without_vehicle_cable(self) -> AbstractContextManager[None]:
        ...

    def access_point(self, network: WifiNetwork, channel: int, hidden: bool = False) -> AbstractContextManager[None]:
        """Broadcasts a wifi network on the router's network, stops it on exit"""


@dataclass(frozen=True)
class Lease:
    ip: IPv4Address
    server: IPv4Address


class ClientPc(Protocol):
    """A PC plugged into the router next to the vehicle"""

    def connected(self) -> AbstractContextManager[Lease]:
        """Gets an address by dhcp, releases it on exit"""

    def connected_over_usb(self) -> AbstractContextManager[Lease]:
        """Plugs a USB cable into the vehicle and gets an address by dhcp, unplugs it on exit"""

    def connected_to_wifi(self, ssid: str, passphrase: str) -> AbstractContextManager[Lease]:
        """Joins a wifi network and gets an address by dhcp, leaves it on exit"""

    def http_get(self, url: str) -> str:
        """Requests the url from the client PC network, returning the body"""

    def scan_wifi(self) -> list[str]:
        """The ssids the PC sees"""

    def resolve_mdns(self, name: str) -> str:
        """The address of a .local name, through mdns, empty when nobody answers"""
