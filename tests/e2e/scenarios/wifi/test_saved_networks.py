import pytest
from blueos.core import BlueOS
from features.network import Router, WifiNetwork
from targets.target import Target
from utils.retry import wait_until


def wait_disconnected(blueos: BlueOS, ssid: str) -> None:
    def disconnected() -> None:
        assert blueos.wifi.status().get("ssid") != ssid

    wait_until(disconnected, 60, errors=(AssertionError,), description=f"BlueOS leaving {ssid}")


def wait_connected(blueos: BlueOS, ssid: str, timeout: float = 60) -> None:
    def connected() -> None:
        assert blueos.wifi.status().get("ssid") == ssid

    wait_until(connected, timeout, errors=(AssertionError,), description=f"BlueOS joining {ssid}")


def test_reconnect_to_a_saved_network_without_its_passphrase(access_point: WifiNetwork, blueos: BlueOS) -> None:
    blueos.wifi.connect(access_point.ssid, access_point.passphrase)
    blueos.wifi.disconnect()
    wait_disconnected(blueos, access_point.ssid)
    assert access_point.ssid in [network["ssid"] for network in blueos.wifi.saved()]
    blueos.wifi.connect(access_point.ssid, "")
    status = blueos.wifi.status()
    assert status["ssid"] == access_point.ssid, status


def test_forget_a_saved_network(access_point: WifiNetwork, blueos: BlueOS) -> None:
    blueos.wifi.connect(access_point.ssid, access_point.passphrase)
    blueos.wifi.remove(access_point.ssid)
    assert access_point.ssid not in [network["ssid"] for network in blueos.wifi.saved()]
    wait_disconnected(blueos, access_point.ssid)


def test_forget_an_unknown_network_is_rejected(blueos: BlueOS) -> None:
    with pytest.raises(RuntimeError, match=r"\(400\)"):
        blueos.wifi.remove("blueos-e2e-never-saved")


def test_reconnect_when_the_access_point_returns(router: Router, blueos: BlueOS) -> None:
    network = WifiNetwork("blueos-e2e-returns", "blueos-e2e-pass")
    with router.access_point(network, channel=6):
        blueos.wifi.wait_scanned(network.ssid)
        blueos.wifi.connect(network.ssid, network.passphrase)
    wait_disconnected(blueos, network.ssid)
    with router.access_point(network, channel=6):
        wait_connected(blueos, network.ssid, timeout=180)


def test_force_a_new_passphrase(router: Router, blueos: BlueOS) -> None:
    old = WifiNetwork("blueos-e2e-new-pass", "blueos-e2e-old-pass")
    new = WifiNetwork(old.ssid, "blueos-e2e-new-pass")
    with router.access_point(old, channel=6):
        blueos.wifi.wait_scanned(old.ssid)
        blueos.wifi.connect(old.ssid, old.passphrase)
    wait_disconnected(blueos, old.ssid)
    with router.access_point(new, channel=6):
        blueos.wifi.wait_scanned(new.ssid)
        blueos.wifi.connect(new.ssid, new.passphrase)
        wait_connected(blueos, new.ssid)


def test_move_to_another_saved_network(router: Router, blueos: BlueOS) -> None:
    first = WifiNetwork("blueos-e2e-first", "blueos-e2e-pass")
    second = WifiNetwork("blueos-e2e-second", "blueos-e2e-pass")
    with router.access_point(first, channel=1):
        blueos.wifi.wait_scanned(first.ssid)
        blueos.wifi.connect(first.ssid, first.passphrase)
        with router.access_point(second, channel=11):
            blueos.wifi.wait_scanned(second.ssid)
            blueos.wifi.connect(second.ssid, second.passphrase)
            wait_connected(blueos, second.ssid)
        wait_connected(blueos, first.ssid, timeout=180)


def test_saved_networks_survive_a_reboot(router: Router, target: Target, blueos: BlueOS) -> None:
    network = WifiNetwork("blueos-e2e-reboot", "blueos-e2e-pass")
    with router.access_point(network, channel=6):
        blueos.wifi.wait_scanned(network.ssid)
        blueos.wifi.connect(network.ssid, network.passphrase)
    # The reboot also restarts the router, so its access point comes back afterwards
    target.reboot()
    blueos.wifi.wait_ready()
    with router.access_point(network, channel=6):
        wait_connected(blueos, network.ssid, timeout=180)
