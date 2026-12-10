import asyncio
import glob
import os
from typing import Any, Callable, Coroutine, Dict, Optional, Set
from warnings import warn

import serial.tools.list_ports
from loguru import logger
from ping360_ethernet_prober import find_ping360_ethernet
from pingutils import PingDeviceDescriptor
from serial.tools.list_ports_linux import SysFS

MAX_ATTEMPTS = 3


# pylint: disable=too-many-instance-attributes
class PortWatcher:
    """Watches the Serial ports on the system.
    Calls set_prober when a port is found, and port_post_callback when a port is no longer present."""

    def __init__(
        self,
        probe_callback: Callable[[Any], Coroutine[Any, SysFS, Optional[PingDeviceDescriptor]]],
        found_callback: Callable[[Any], Coroutine[Any, SysFS, Optional[PingDeviceDescriptor]]],
    ) -> None:
        logger.info("PortWatcher Started")
        self.known_ports: Set[str] = set()
        self.known_ips: Set[str] = set()
        self.ignored_paths: Set[str] = set()
        self.ignored_ports: Set[str] = set()
        self.previous_devices: Set[str] = set()

        self.probe_callback: Callable[[Any], Coroutine[Any, SysFS, Optional[PingDeviceDescriptor]]] = probe_callback
        self.ethernet_ping_found_callback: Callable[
            [Any], Coroutine[Any, SysFS, Optional[PingDeviceDescriptor]]
        ] = found_callback
        self.port_lost_callback: Optional[Callable[[SysFS | str], Coroutine[Any, Any, None]]] = None
        self.probe_attempts_counter: Dict[SysFS, int] = {}

    def set_port_post_callback(self, callback: Callable[[SysFS | str], Coroutine[Any, Any, None]]) -> None:
        self.port_lost_callback = callback

    def resolve_ignored_ports(self) -> None:
        """Ignored paths can be a /dev/serial/by-id/ link, which points to another device after a replug,
        or a pattern of those links. Only a path with a * is a pattern, so a literal path can have a ? or a ["""
        self.ignored_ports = {
            os.path.realpath(match)
            for path in self.ignored_paths
            for match in (glob.glob(path) if "*" in path else [path])
        }

    def port_is_ignored(self, port: SysFS) -> bool:
        device = os.path.realpath(port.device)
        return device in self.ignored_ports

    def port_should_be_probed(self, port: SysFS) -> bool:
        """A port should be probed if there hasn't been MAX_ATTEMPTS to probe it yet
        and it is caught by our filters
        """
        if port in self.known_ports:
            return False
        if self.port_is_ignored(port):
            return False
        if self.probe_attempts_counter.get(port, 0) >= MAX_ATTEMPTS:
            return False
        return True

    async def probe_port(self, port: SysFS) -> None:
        """Attempts to probe "port" for up to MAX_ATTEMPTS times."""
        logger.info(f"Probing port: {port.hwid}")
        if port in self.known_ports:
            warn(f"Developer error: Port is already known, but being probed again: {port}")
            return
        attempts = self.probe_attempts_counter.get(port, 0)
        good_port = await self.probe_callback(port)
        if good_port:
            self.known_ports.add(port)
        attempts += 1
        self.probe_attempts_counter[port] = attempts
        if attempts == MAX_ATTEMPTS:
            logger.info(f"Max number of probing attempts reached for {port}. Giving up.")

    async def add_ping360(self) -> None:
        devices_list = await find_ping360_ethernet()
        # find_ping360_ethernet sets the discovery info, but cast it so mypy doesn't complain
        ip_devices = {str(device.ethernet_discovery_info): device for device in devices_list}
        ips = set(ip_devices)
        lost_ips = self.known_ips - ips
        new_ips = ips - self.known_ips
        for ip in lost_ips:
            if self.port_lost_callback is not None:
                await self.port_lost_callback(ip)
            self.known_ips.remove(ip)
        for ip in new_ips:
            self.known_ips.add(ip)
            await self.ethernet_ping_found_callback(ip_devices[ip])

    async def start_watching(self) -> None:
        """Start watching for plugged/unplugged serial devices in the system."""
        # TODO: try https://pypi.org/project/inotify/
        while True:
            try:
                self.resolve_ignored_ports()
                ports = serial.tools.list_ports.comports()
                ports_description = [f"{port.subsystem}:{port.name}" for port in ports]
                logger.debug(f"Currently detected ports: {ports_description}")
                found_ports = set()
                # Set before the loop, so a probe that raises does not keep the other new ports out of it
                scanned_before, self.previous_devices = self.previous_devices, {port.device for port in ports}
                for port in ports:
                    # udev creates the /dev/serial/by-id link a moment after the device node. A port is only probed
                    # on its second scan, so a by-id ignored path or pattern already points to it.
                    if port.device in scanned_before and self.port_should_be_probed(port):
                        await self.probe_port(port)
                    found_ports.add(port)

                missing = self.known_ports - found_ports
                for port in missing:
                    logger.info(f"Port lost: {port.hwid}")
                    self.known_ports.remove(port)
                    if self.port_lost_callback is not None:
                        await self.port_lost_callback(port)
                for port in list(self.probe_attempts_counter):
                    if port not in found_ports:
                        del self.probe_attempts_counter[port]
                await self.add_ping360()
            except Exception as error:
                logger.exception(f"Error while watching ports/devices: {error}")
            await asyncio.sleep(1)
