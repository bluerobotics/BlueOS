import re
from ipaddress import IPv4Address, IPv4Network

import pytest
from blueos.core import BlueOS
from features.network import ClientPc, Router, WifiNetwork
from utils.retry import wait_until

# The router's network, its access points are bridged to it
ROUTER_NETWORK = IPv4Network("192.168.1.0/24")


def test_connect_wifi(access_point: WifiNetwork, blueos: BlueOS) -> None:
    blueos.wifi.connect(access_point.ssid, access_point.passphrase)
    status = blueos.wifi.status()
    assert status["ssid"] == access_point.ssid, status

    def leased_by_the_router() -> None:
        address = blueos.wifi.status().get("ip_address")
        assert address and IPv4Address(address) in ROUTER_NETWORK, address

    wait_until(leased_by_the_router, 60, errors=(AssertionError,), description="a lease from the router over wifi")


def test_blueos_wifi_local_resolves_on_the_wifi_network(
    access_point: WifiNetwork, blueos: BlueOS, client_pc: ClientPc
) -> None:
    blueos.wifi.connect(access_point.ssid, access_point.passphrase)

    def wifi_address() -> str:
        address = blueos.wifi.status().get("ip_address")
        assert address, "BlueOS has no wifi address yet"
        return address

    address = wait_until(wifi_address, 60, errors=(AssertionError,), description="a lease from the router over wifi")
    # The router bridges its access points to the switch the client PC is plugged into
    with client_pc.connected():

        def resolved() -> None:
            assert client_pc.resolve_mdns("blueos-wifi.local") == address

        wait_until(resolved, 30, errors=(AssertionError,), description="blueos-wifi.local resolving")


def test_connect_wifi_rejects_a_wrong_passphrase(access_point: WifiNetwork, blueos: BlueOS) -> None:
    # BlueOS waits for the connection and forgets the network when it fails
    with pytest.raises(RuntimeError, match=rf"\(500\).*Failed to connect to {re.escape(access_point.ssid)}"):
        blueos.wifi.connect(access_point.ssid, "not-the-passphrase")
    assert blueos.wifi.status().get("ssid") != access_point.ssid
    assert access_point.ssid not in [network["ssid"] for network in blueos.wifi.saved()]


def test_connect_to_an_open_network(router: Router, blueos: BlueOS) -> None:
    network = WifiNetwork("blueos-e2e-open")
    with router.access_point(network, channel=6):
        blueos.wifi.wait_scanned(network.ssid)
        blueos.wifi.connect(network.ssid, network.passphrase)
        status = blueos.wifi.status()
        assert status["ssid"] == network.ssid, status


def test_connect_to_a_hidden_network(router: Router, blueos: BlueOS) -> None:
    network = WifiNetwork("blueos-e2e-hidden", "blueos-e2e-pass")
    with router.access_point(network, channel=6, hidden=True):
        blueos.wifi.connect(network.ssid, network.passphrase, hidden=True)
        status = blueos.wifi.status()
        assert status["ssid"] == network.ssid, status
