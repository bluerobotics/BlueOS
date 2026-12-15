import logging
import re
import shlex
from collections.abc import Iterator
from contextlib import contextmanager
from ipaddress import IPv4Address

from features.network import ClientPc, Lease
from targets.target import Target

logger = logging.getLogger(__name__)


class SilClientPcDriver(ClientPc):
    """Drives the NetworkManager of the client PC container from targets/sil/image/network/client.nix"""

    def __init__(self, target: Target) -> None:
        self.target = target

    @contextmanager
    def connected(self) -> Iterator[Lease]:
        logger.info("connecting the client PC to the router")
        try:
            # Brings up the veth interface between the virtual PC and the virtual router
            self._run("nmcli connection add type ethernet ifname client con-name cable ipv6.method disabled")
            # Returns once DHCP gave the client PC an address
            self._run("nmcli --wait 120 connection up cable")
            yield self._lease("client")
        finally:
            logger.info("disconnecting the client PC")
            # Ignores errors because the connection is missing if "connection add" failed above
            self._run("nmcli connection delete cable || true")

    @contextmanager
    def connected_over_usb(self) -> Iterator[Lease]:
        logger.info("plugging the client PC into the vehicle usb")
        try:
            # Bringing up the client PC's end of the cable from targets/sil/image/network/usb.nix plugs it
            self._run("nmcli connection add type ethernet ifname client-usb con-name usb ipv6.method disabled")
            # Returns once BlueOS' dhcp server on usb0 gave the client PC an address
            self._run("nmcli --wait 120 connection up usb")
            yield self._lease("client-usb")
        finally:
            logger.info("unplugging the client PC from the vehicle usb")
            # Ignores errors because the connection is missing if "connection add" failed above
            self._run("nmcli connection delete usb || true")
            self._run("ip link set client-usb down")

    @contextmanager
    def connected_to_wifi(self, ssid: str, passphrase: str) -> Iterator[Lease]:
        logger.info("connecting the client PC to %s", ssid)
        password = f"password {shlex.quote(passphrase)}" if passphrase else ""
        try:
            # Returns once DHCP gave the client PC an address
            self._run(f"nmcli device wifi connect {shlex.quote(ssid)} {password} ifname wlan1 name wifi")
            yield self._lease("wlan1")
        finally:
            logger.info("disconnecting the client PC from %s", ssid)
            # Ignores errors because the connection is missing if "wifi connect" failed above
            self._run("nmcli connection delete wifi || true")

    def http_get(self, url: str) -> str:
        # The tests run outside the VM, so the request must come from inside the client PC container
        return self._run(f"curl -sS --fail --max-time 30 {shlex.quote(url)}")

    def scan_wifi(self) -> list[str]:
        logger.info("scanning wifi from the client PC")
        return self._run("nmcli -g SSID device wifi list ifname wlan1 --rescan yes").splitlines()

    def resolve_mdns(self, name: str) -> str:
        # Ignores errors because avahi fails when nobody answers, leaving the address empty
        output = self._run(f"avahi-resolve-host-name -4 {name} || true")
        return output.rpartition("\t")[2].strip()

    def _lease(self, interface: str) -> Lease:
        output = self._run(f"nmcli -t -f DHCP4.OPTION device show {interface}")

        options = dict(re.findall(r"^DHCP4\.OPTION\[\d+\]:(\w+) = (.*)$", output, re.MULTILINE))
        if "ip_address" not in options or "dhcp_server_identifier" not in options:
            raise RuntimeError(f"the client PC has no dhcp lease on {interface}: {output}")

        ip, server = IPv4Address(options["ip_address"]), IPv4Address(options["dhcp_server_identifier"])
        logger.info("client PC leased %s from %s", ip, server)

        return Lease(ip, server)

    def _run(self, command: str) -> str:
        return self.target.shell(f"sudo nixos-container run client -- {command}")
