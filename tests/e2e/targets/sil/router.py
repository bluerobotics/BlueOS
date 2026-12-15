import logging
import shlex
from collections.abc import Iterator
from contextlib import contextmanager

from features.network import Router, WifiNetwork
from targets.sil.radios import Radios
from targets.target import Target

logger = logging.getLogger(__name__)


class SilRouterDriver(Router):
    """Drives the router container from targets/sil/image/network/router.nix"""

    def __init__(self, target: Target) -> None:
        self.target = target
        self.radios = Radios(target, "router")

    @contextmanager
    def without_internet(self) -> Iterator[None]:
        logger.info("cutting the router internet")
        self._run("iptables -I FORWARD -i br0 -o ens3 -j DROP")
        try:
            yield
        finally:
            logger.info("restoring the router internet")
            self._run("iptables -D FORWARD -i br0 -o ens3 -j DROP")

    @contextmanager
    def without_dhcp_server(self) -> Iterator[None]:
        logger.info("stopping the router dhcp server")
        self._run("systemctl stop dnsmasq")
        try:
            yield
        finally:
            logger.info("starting the router dhcp server")
            self._run("systemctl start dnsmasq")

    @contextmanager
    def without_vehicle_cable(self) -> Iterator[None]:
        # Taking the router's end of the cable down drops the carrier of the VM's eth0
        logger.info("unplugging the vehicle cable")
        self._run("ip link set router-vehicle down")
        try:
            yield
        finally:
            logger.info("plugging the vehicle cable back")
            self._run("ip link set router-vehicle up")

    @contextmanager
    def access_point(self, network: WifiNetwork, channel: int, hidden: bool = False) -> Iterator[None]:
        # Bridged to the switch, like the wifi of a home router
        interface = self.radios.take()
        logger.info("broadcasting %s from the router, channel %s", network.ssid, channel)
        files = f"/tmp/router-{interface}"
        config = [
            f"interface={interface}",
            "bridge=br0",
            "driver=nl80211",
            f"ssid={network.ssid}",
            f"hw_mode={'a' if channel > 14 else 'g'}",
            f"channel={channel}",
            "country_code=US",
            "ieee80211d=1",
        ]
        if hidden:
            config += ["ignore_broadcast_ssid=1"]
        if network.passphrase:
            config += ["wpa=2", "wpa_key_mgmt=WPA-PSK", "rsn_pairwise=CCMP", f"wpa_passphrase={network.passphrase}"]
        try:
            self.target.shell(f"sudo mkdir -p {files}")
            self.target.shell(
                f"printf '%s\\n' {shlex.quote(chr(10).join(config))} | sudo tee {files}/hostapd.conf > /dev/null"
            )
            self.radios.exec(f"hostapd -B -P {files}/hostapd.pid {files}/hostapd.conf")
            yield
        finally:
            logger.info("stopping %s", network.ssid)
            self.target.shell(f"sudo kill $(cat {files}/hostapd.pid 2> /dev/null) 2> /dev/null; sudo rm -rf {files}")
            self.radios.release(interface)

    def _run(self, command: str) -> str:
        return self.target.shell(f"sudo nixos-container run router -- {command}")
