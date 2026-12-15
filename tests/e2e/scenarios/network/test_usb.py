from ipaddress import IPv4Address

from blueos.core import BlueOS
from features.network import ClientPc
from utils.retry import wait_until

# The dhcp server of cable-guy's default usb0 configuration
BLUEOS_USB_ADDRESS = IPv4Address("192.168.3.1")


def test_blueos_is_reachable_after_replugging_usb(client_pc: ClientPc) -> None:
    with client_pc.connected_over_usb():
        pass
    with client_pc.connected_over_usb():
        assert "<title>BlueOS</title>" in client_pc.http_get(f"http://{BLUEOS_USB_ADDRESS}/")


def test_blueos_serves_dhcp_over_usb(client_pc: ClientPc, blueos: BlueOS) -> None:
    with client_pc.connected_over_usb() as lease:
        assert lease.server == BLUEOS_USB_ADDRESS, lease
        leases = blueos.cable_guy.dhcp_leases("usb0")
        assert str(lease.ip) in [entry["ip"] for entry in leases], leases
        assert "<title>BlueOS</title>" in client_pc.http_get(f"http://{BLUEOS_USB_ADDRESS}/")


def test_blueos_local_resolves_over_usb(client_pc: ClientPc) -> None:
    # usb0 has no beacon settings, so it gets the default domain name, blueos
    with client_pc.connected_over_usb():

        def resolves() -> None:
            assert client_pc.resolve_mdns("blueos.local") == str(BLUEOS_USB_ADDRESS)

        wait_until(resolves, 60, errors=(AssertionError,), description="blueos.local resolving over usb")
