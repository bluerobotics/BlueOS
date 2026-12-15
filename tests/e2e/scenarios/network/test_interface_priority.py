from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager

import pytest
from blueos.core import BlueOS
from features.network import ROUTER_NETWORK, ClientPc, Router, WifiNetwork
from targets.target import Target
from utils.retry import wait_until

NETWORK = WifiNetwork("blueos-e2e-priority", "blueos-e2e-pass")


@pytest.fixture(autouse=True)
def client_pc_on_the_router(client_pc: ClientPc) -> Iterator[None]:
    with client_pc.connected():
        yield


@pytest.fixture(name="interfaces_priority")
def interfaces_priority_fixture(blueos: BlueOS) -> Iterator[Callable[[list[str]], None]]:
    yield blueos.cable_guy.set_interfaces_priority
    # Priorities outlive the test, and eth0 first is how cable-guy routes without saved priorities
    blueos.cable_guy.set_interfaces_priority(["eth0", "wlan0"])


@pytest.fixture(name="wifi")
def wifi_fixture(router: Router, blueos: BlueOS) -> Iterator[Callable[[], AbstractContextManager[None]]]:
    @contextmanager
    def connected() -> Iterator[None]:
        with router.access_point(NETWORK, channel=6):
            blueos.wifi.wait_scanned(NETWORK.ssid)
            blueos.wifi.connect(NETWORK.ssid, NETWORK.passphrase)
            yield

    yield connected
    # Saved networks outlive the test
    if NETWORK.ssid in [network["ssid"] for network in blueos.wifi.saved()]:
        blueos.wifi.remove(NETWORK.ssid)


def wait_routed_through(target: Target, interface: str) -> None:
    def routed() -> None:
        assert f" dev {interface} " in target.shell("ip route get 1.1.1.1"), target.shell("ip route")

    wait_until(routed, 60, errors=(AssertionError, RuntimeError), description=f"BlueOS routing through {interface}")


def wait_opens_blueos_through(target: Target, client_pc: ClientPc, interface: str) -> None:
    """The client PC opens the frontend at the address the router gave the interface"""

    def opens() -> None:
        # eth0 also has the 192.168.2.2 of its backup dhcp server
        address = (
            target.shell(f"ip -4 -brief address show dev {interface} to {ROUTER_NETWORK}").split()[2].split("/")[0]
        )
        assert "<title>BlueOS</title>" in client_pc.http_get(f"http://{address}/")

    wait_until(
        opens,
        120,
        errors=(AssertionError, IndexError, RuntimeError),
        description=f"the client PC opening BlueOS on {interface}",
    )


def test_changing_the_priority_moves_the_route(
    target: Target,
    wifi: Callable[[], AbstractContextManager[None]],
    interfaces_priority: Callable[[list[str]], None],
) -> None:
    with wifi():
        interfaces_priority(["wlan0", "eth0"])
        wait_routed_through(target, "wlan0")
        interfaces_priority(["eth0", "wlan0"])
        wait_routed_through(target, "eth0")


def test_wifi_first_falls_back_to_ethernet_while_wifi_is_down(
    target: Target,
    client_pc: ClientPc,
    wifi: Callable[[], AbstractContextManager[None]],
    interfaces_priority: Callable[[list[str]], None],
) -> None:
    interfaces_priority(["wlan0", "eth0"])
    with wifi():
        wait_routed_through(target, "wlan0")
    wait_routed_through(target, "eth0")
    wait_opens_blueos_through(target, client_pc, "eth0")


def test_ethernet_first_falls_back_to_wifi_while_unplugged(
    target: Target,
    router: Router,
    client_pc: ClientPc,
    wifi: Callable[[], AbstractContextManager[None]],
    interfaces_priority: Callable[[list[str]], None],
) -> None:
    interfaces_priority(["eth0", "wlan0"])
    with wifi():
        wait_routed_through(target, "eth0")
        with router.without_vehicle_cable():
            wait_routed_through(target, "wlan0")
            wait_opens_blueos_through(target, client_pc, "wlan0")
