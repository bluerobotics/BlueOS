import json
from collections.abc import Iterator
from ipaddress import IPv4Address, IPv4Network

import pytest
from blueos.core import BlueOS
from features.network import ClientPc, WifiNetwork
from utils.retry import wait_until

# The address and network of BlueOS' hotspot
HOTSPOT_ADDRESS = IPv4Address("192.168.42.1")
HOTSPOT_NETWORK = IPv4Network("192.168.42.0/24")


@pytest.fixture(autouse=True)
def restore_hotspot(blueos: BlueOS) -> Iterator[None]:
    enabled = blueos.wifi.hotspot_enabled()
    credentials = blueos.wifi.hotspot_credentials()
    smart = blueos.wifi.smart_hotspot_enabled()
    yield
    blueos.wifi.set_smart_hotspot(smart)
    if blueos.wifi.hotspot_credentials() != credentials:
        blueos.wifi.set_hotspot_credentials(credentials["ssid"], credentials["password"])
    if blueos.wifi.hotspot_enabled() != enabled:
        if enabled:
            blueos.wifi.enable_hotspot()
        else:
            blueos.wifi.disable_hotspot()


def wait_seen_by_the_client_pc(client_pc: ClientPc, ssid: str, expected: bool = True) -> None:
    def seen() -> None:
        assert (ssid in client_pc.scan_wifi()) == expected

    wait_until(seen, 90, errors=(AssertionError,), description=f"the PC {'seeing' if expected else 'losing'} {ssid}")


def test_toggle_hotspot(blueos: BlueOS, client_pc: ClientPc) -> None:
    ssid = blueos.wifi.hotspot_credentials()["ssid"]
    # Otherwise it turns the hotspot back on while it is off
    blueos.wifi.set_smart_hotspot(False)

    blueos.wifi.disable_hotspot()
    assert not blueos.wifi.hotspot_enabled()
    wait_seen_by_the_client_pc(client_pc, ssid, expected=False)

    assert blueos.wifi.enable_hotspot()
    assert blueos.wifi.hotspot_enabled()
    wait_seen_by_the_client_pc(client_pc, ssid)


def test_client_pc_joins_the_hotspot_and_opens_blueos(blueos: BlueOS, client_pc: ClientPc) -> None:
    credentials = blueos.wifi.hotspot_credentials()
    assert blueos.wifi.enable_hotspot()
    wait_seen_by_the_client_pc(client_pc, credentials["ssid"])
    with client_pc.connected_to_wifi(credentials["ssid"], credentials["password"]) as lease:
        assert lease.ip in HOTSPOT_NETWORK, lease
        version = json.loads(client_pc.http_get(f"http://{HOTSPOT_ADDRESS}/version-chooser/v1.0/version/current"))
        assert version == blueos.version()


def test_blueos_avahi_local_resolves_from_the_hotspot(blueos: BlueOS, client_pc: ClientPc) -> None:
    credentials = blueos.wifi.hotspot_credentials()
    assert blueos.wifi.enable_hotspot()
    wait_seen_by_the_client_pc(client_pc, credentials["ssid"])
    with client_pc.connected_to_wifi(credentials["ssid"], credentials["password"]):

        def resolved() -> None:
            # The VM's avahi answers on every interface, the hotspot included
            assert client_pc.resolve_mdns("blueos-avahi.local") == str(HOTSPOT_ADDRESS)

        wait_until(resolved, 30, errors=(AssertionError,), description="blueos-avahi.local resolving")


def test_hotspot_credentials_change_and_survive_a_blueos_restart(blueos: BlueOS, client_pc: ClientPc) -> None:
    new = WifiNetwork("blueos-e2e-hotspot", "blueos-e2e-hotspot-pass")
    assert blueos.wifi.enable_hotspot()
    blueos.wifi.set_hotspot_credentials(new.ssid, new.passphrase)
    wait_seen_by_the_client_pc(client_pc, new.ssid)
    with client_pc.connected_to_wifi(new.ssid, new.passphrase) as lease:
        assert lease.ip in HOTSPOT_NETWORK, lease

    blueos.restart()
    wait_seen_by_the_client_pc(client_pc, new.ssid)


def test_hotspot_stays_on_while_connected_to_wifi(
    access_point: WifiNetwork, blueos: BlueOS, client_pc: ClientPc
) -> None:
    ssid = blueos.wifi.hotspot_credentials()["ssid"]
    assert blueos.wifi.enable_hotspot()
    blueos.wifi.connect(access_point.ssid, access_point.passphrase)
    assert blueos.wifi.hotspot_enabled()
    wait_seen_by_the_client_pc(client_pc, ssid)


def test_smart_hotspot_starts_the_hotspot_when_not_on_wifi(blueos: BlueOS) -> None:
    def off_wifi() -> None:
        assert blueos.wifi.status()["state"] != "connected"

    wait_until(off_wifi, 60, errors=(AssertionError,), description="BlueOS off wifi")
    blueos.wifi.set_smart_hotspot(True)
    blueos.wifi.disable_hotspot()

    def hotspot_on() -> None:
        assert blueos.wifi.hotspot_enabled()

    # The smart hotspot checks every 30 seconds
    wait_until(hotspot_on, 120, errors=(AssertionError,), description="the smart hotspot turning the hotspot on")
