from collections.abc import Iterator

import pytest
from blueos.core import BlueOS
from features.network import Router, WifiNetwork


@pytest.fixture(autouse=True)
def forget_networks_saved_by_test(router: Router, blueos: BlueOS) -> Iterator[None]:
    # The router comes first, targets without wifi skip these tests through it
    del router
    blueos.wifi.wait_ready()
    saved = {network["ssid"] for network in blueos.wifi.saved()}
    yield
    for network in blueos.wifi.saved():
        if network["ssid"] not in saved:
            blueos.wifi.remove(network["ssid"])


@pytest.fixture(name="access_point")
def access_point_fixture(router: Router, blueos: BlueOS) -> Iterator[WifiNetwork]:
    """A network the router broadcasts, already seen by BlueOS"""
    network = WifiNetwork("blueos-e2e", "blueos-e2e-pass")
    with router.access_point(network, channel=6):
        blueos.wifi.wait_scanned(network.ssid)
        yield network
