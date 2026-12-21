# pylint: disable=too-many-lines
import asyncio
import errno
import ipaddress
import re
import subprocess
import time
from ipaddress import IPv4Address
from pathlib import Path
from socket import AddressFamily
from typing import Any, Dict, List, Optional, Set, Tuple

import psutil
from api import dns, settings
from commonwealth.settings.manager import PydanticManager
from commonwealth.utils.decorators import temporary_cache
from commonwealth.utils.DHCPDiscovery import DHCPDiscoveryError, discover_dhcp_servers
from commonwealth.utils.DHCPServerManager import DHCPServerDetails, DHCPServerLease
from commonwealth.utils.DHCPServerManager import Dnsmasq as DHCPServerManager
from config import SERVICE_NAME
from loguru import logger
from networksetup import AbstractNetworkHandler, NetworkHandlerDetector
from pydantic import IPvAnyAddress, IPvAnyNetwork
from pyroute2 import IW, NDB, IPRoute
from pyroute2.netlink.exceptions import NetlinkError
from pyroute2.netlink.nl80211 import NL80211_IFTYPE_STATION
from pyroute2.netlink.rtnl import rtprotos
from pyroute2.netlink.rtnl.ifaddrmsg import ifaddrmsg
from typedefs import (
    AddressMode,
    InterfaceAddress,
    InterfaceInfo,
    NetworkInterface,
    NetworkInterfaceMetric,
    NetworkInterfaceMetricApi,
    PrimaryInterfaces,
    Route,
    managed_routes_only,
    persist_managed_route,
)

__all__ = [
    "AddressMode",
    "EthernetManager",
    "InterfaceAddress",
    "NetworkInterface",
    "NetworkInterfaceMetricApi",
]


class EthernetManager:
    # RTNL interface
    ndb = NDB(log="on")
    # WIFI interface
    iw = IW()
    # IP abstraction interface
    ipr = IPRoute()
    # DNS abstraction
    dns = dns.Dns()
    # Network handler for dhcpd and network manager
    network_handler: AbstractNetworkHandler
    config_mutex: asyncio.Lock = asyncio.Lock()
    # Without a DHCP server on the network a lease never arrives, so the watchdog asks for one at this pace
    # instead of on every cycle. 60 s is also how long dhclient itself waits for a server by default.
    DHCP_CLIENT_RETRY_INTERVAL_S = 60

    result: List[NetworkInterface] = []

    _manager: PydanticManager[settings.SettingsV2] = PydanticManager(SERVICE_NAME, settings.SettingsV2)

    @property
    def _settings(self) -> settings.SettingsV2:
        return self._manager.settings

    def __init__(self) -> None:
        self._dhcp_servers: List[DHCPServerManager] = []
        self._dhcp_client_retry_at: Dict[str, float] = {}
        # Make sure that default behavior changes will be persisted initially on the disk
        self._manager.save()

    async def initialize(self) -> None:
        self.network_handler = await NetworkHandlerDetector().getHandler()
        logger.info("Loading previous settings.")
        dropped_unmanaged = False
        for item in self._settings.content:
            managed = managed_routes_only(item.routes)
            if len(managed) != len(item.routes):
                item.routes = managed
                dropped_unmanaged = True
        if dropped_unmanaged:
            logger.warning("Dropped unmanaged saved routes so they are not reapplied on ethernet.")
            self.save()
        for item in self._settings.content:
            if not self.interface_exists(item.name):
                logger.warning(
                    f"Skipping saved configuration for '{item.name}': {self.interface_error(item.name)} "
                    "The saved settings are kept."
                )
                continue
            logger.info(f"Loading following configuration: {item}.")
            try:
                await self.set_configuration(item)
            except Exception as error:
                logger.error(f"Failed loading saved configuration. {error}")

    async def dhcp_server_found_on_network(self, interface_name: str) -> bool:
        """Check if a DHCP server is already running on the network

        Args:
            interface_name (str): Interface name

        Returns:
            bool: True if DHCP server is already running on the network, False otherwise
        """
        try:
            return bool(len(await discover_dhcp_servers(interface_name)) > 0)
        except DHCPDiscoveryError as e:
            logger.error(f"Failed to check DHCP server on network. {e}")
            return False

    def save(self) -> None:
        """Save actual configuration"""
        self._manager.save()

    async def set_configuration(self, interface: NetworkInterface, watchdog_call: bool = False) -> None:
        """Modify hardware based in the configuration

        Args:
            interface: NetworkInterface
            watchdog_call: Whether this is a watchdog call
        """
        async with self.config_mutex:
            interfaces = self.get_interfaces()
            valid_names = [interface.name for interface in interfaces]
            if interface.name not in valid_names:
                raise ValueError(f"Invalid interface name ('{interface.name}'). Valid names are: {valid_names}")
            if not watchdog_call:
                await self.network_handler.cleanup_interface_connections(interface.name)
            logger.info(f"Setting configuration for interface '{interface.name}'.")
            if interface.addresses:
                # bring interface up
                interface_index = self._get_interface_index(interface.name)
                self.ipr.link("set", index=interface_index, state="up")
            logger.info(f"Configuring addresses for interface '{interface.name}': {interface.addresses}.")
            for address in interface.addresses:
                if address.mode == AddressMode.Unmanaged:
                    logger.info(f"Adding static IP '{address.ip}' to interface '{interface.name}'.")
                    self.add_static_ip(interface.name, address.ip)
                elif address.mode == AddressMode.Server:
                    logger.info(f"Adding DHCP server with gateway '{address.ip}' to interface '{interface.name}'.")
                    self.add_dhcp_server_to_interface(interface.name, address.ip)
                elif address.mode == AddressMode.BackupServer:
                    logger.info(
                        f"Adding backup DHCP server with gateway '{address.ip}' to interface '{interface.name}'."
                    )
                    self.add_dhcp_server_to_interface(interface.name, address.ip, backup=True)
            # Even if it happened to receive more than one dynamic IP, only one trigger is necessary
            if any(address.mode == AddressMode.Client for address in interface.addresses):
                logger.info(f"Triggering dynamic IP acquisition for interface '{interface.name}'.")
                await self.trigger_dynamic_ip_acquisition(interface.name)

            # Handle routes configuration
            self._set_routes_configuration(interface)

    def _set_routes_configuration(self, interface: NetworkInterface) -> None:
        try:
            current_routes = self.get_routes(interface.name, ignore_unmanaged=True)
            desired_routes = managed_routes_only(interface.routes)

            # Remove old routes
            for current_route in current_routes:
                if current_route not in desired_routes:
                    self.remove_route(interface.name, current_route)

            # Add new routes
            for desired_route in desired_routes:
                if desired_route not in current_routes:
                    self.add_route(interface.name, desired_route)

        except Exception as error:
            logger.error(f"Routes configuration failed: {error}")

    def _get_wifi_interfaces(self) -> List[str]:
        """Get wifi interface list

        Returns:
            list: List with the name of the wifi interfaces
        """
        return [name for name, _ in self._get_wifi_interface_types()]

    def _get_wifi_interface_types(self) -> List[Tuple[str, Optional[int]]]:
        result: List[Tuple[str, Optional[int]]] = []
        for interface in self.iw.list_dev():
            attrs = dict(interface["attrs"])
            name = attrs.get("NL80211_ATTR_IFNAME")
            if name:
                result.append((name, attrs.get("NL80211_ATTR_IFTYPE")))
        return result

    def is_valid_interface_name(self, interface_name: str, filter_wifi: bool = False) -> bool:
        """Check if an interface name is valid

        Args:
            interface_name (str): Network interface name
            filter_wifi (boolean, optional): Enable wifi interface filtering

        Returns:
            bool: True if valid, False if not
        """
        blacklist = ["lo", "ham.*", "docker.*", "veth.*", "zt.*", "v?can.*", "slcan.*"]
        if filter_wifi:
            wifi_interfaces = self._get_wifi_interfaces()
            blacklist += wifi_interfaces

        if not interface_name:
            logger.error("Interface name cannot be blank or null.")
            return False

        for pattern in blacklist:
            if re.match(pattern, interface_name):
                return False

        return True

    def validate_interface_data(self, interface: NetworkInterface, filter_wifi: bool = False) -> bool:
        """Check if interface configuration is valid

        Args:
            interface: NetworkInterface instance
            filter_wifi (boolean, optional): Enable wifi interface filtering

        Returns:
            bool: True if valid, False if not
        """
        return self.is_valid_interface_name(interface.name, filter_wifi)

    @staticmethod
    def _is_server_address_present(interface: NetworkInterface) -> bool:
        return any(address.mode == AddressMode.Server for address in interface.addresses)

    @staticmethod
    def weak_is_ip_address(ip: str) -> bool:
        """Check if ip address is valid

        Args:
            ip (str): ip address

        Returns:
            bool: True if valid, False if not
        """
        return re.match(r"\d+.\d+.\d+.\d+", ip) is not None

    def is_static_ip(self, ip: str) -> bool:
        """Check if ip address is static or dynamic
            For more information: https://code.woboq.org/qt5/include/linux/if_addr.h.html
                https://www.systutorials.com/docs/linux/man/8-ip-address/

        Args:
            ip (str): ip address

        Returns:
            bool: true if static false if not
        """
        for address in list(self.ipr.get_addr()):

            def get_item(items: List[Tuple[str, Any]], name: str) -> Any:
                return [value for key, value in items if key == name][0]

            if get_item(address["attrs"], "IFA_ADDRESS") != ip:
                continue

            flags = get_item(address["attrs"], "IFA_FLAGS")
            result = "IFA_F_PERMANENT" in ifaddrmsg.flags2names(flags)
            return result
        return False

    def _get_interface_index(self, interface_name: str) -> int:
        """Get interface index for internal usage

        Args:
            interface_name (str): Interface name

        Returns:
            int: Interface index
        """
        interface_index = int(self.ipr.link_lookup(ifname=interface_name)[0])
        return interface_index

    def flush_interface(self, interface_name: str) -> None:
        """Flush all ip addresses in a specific interface

        Args:
            interface_name (str): Interface name
        """
        interface_index = self._get_interface_index(interface_name)
        self.ipr.flush_addr(index=interface_index)
        logger.info(f"Flushing IP addresses from interface {interface_name}.")

    def enable_interface(self, interface_name: str, enable: bool = True) -> None:
        """Enable interface

        Args:
            interface_name (str): Interface name
            enable (bool, optional): Set interface status. Defaults to True
        """
        interface_index = self._get_interface_index(interface_name)
        interface_state = "up" if enable else "down"
        self.ipr.link("set", index=interface_index, state=interface_state)
        logger.info(f"Setting interface {interface_name} to '{interface_state}' state.")

    async def trigger_dynamic_ip_acquisition(self, interface_name: str) -> None:
        """Trigger external DHCP servers to possibly acquire a dynamic IP by restarting the interface.

        Args:
            interface_name (str): Interface name
        """
        try:
            # dhclient blocks for up to 5 s. Run off the loop: this holds config_mutex and the dnsmasq task
            # that serves the tether address can only start once the loop is free.
            await asyncio.to_thread(self.network_handler.trigger_dynamic_ip_acquisition, interface_name)
        except NotImplementedError as error:
            logger.info(f"Handler does not support triggering dynamic IP acquisition. {error}")
            logger.info(f"Restarting interface {interface_name} to trigger dynamic IP acquisition.")
            self.enable_interface(interface_name, enable=False)
            await asyncio.sleep(1)
            self.enable_interface(interface_name, enable=True)
        self.add_static_ip(interface_name, "0.0.0.0", mode=AddressMode.Client)

    def interface_exists(self, interface_name: str) -> bool:
        return (
            self.is_valid_interface_name(interface_name, filter_wifi=True) and interface_name in psutil.net_if_addrs()
        )

    def interface_error(self, interface_name: str) -> str:
        if interface_name in psutil.net_if_addrs() and interface_name in self._get_wifi_interfaces():
            return (
                f"Interface '{interface_name}' is a Wi-Fi interface. Addresses can only be set on Ethernet interfaces."
            )
        return f"No interface with name '{interface_name}' is present."

    def _update_interface_settings(self, interface_name: str, updated_interface: NetworkInterface) -> None:
        """Helper method to update interface settings in a consistent way.

        Args:
            interface_name (str): Name of the interface to update
            updated_interface (NetworkInterface): New interface configuration
        """
        # Filter out the old interface configuration and append the new one
        self._settings.content = [interface for interface in self._settings.content if interface.name != interface_name]
        self._settings.content.append(updated_interface)
        self._manager.save()
        # OS state has just been mutated; drop the cached view so the next read returns fresh data.
        self.get_ethernet_interfaces.invalidate()  # type: ignore[attr-defined]

    def add_static_ip(self, interface_name: str, ip: str, mode: AddressMode = AddressMode.Unmanaged) -> None:
        """Set ip address for a specific interface and saves it to the settings file

        Args:
            interface_name (str): Interface name
            ip (str): Desired ip address
            mode (AddressMode, optional): Address mode. Defaults to AddressMode.Unmanaged
        """
        logger.info(f"Adding {mode} IP '{ip}' to interface '{interface_name}'.")
        if mode != AddressMode.Client:
            if not self._is_ip_on_interface(interface_name, ip):
                self.network_handler.add_static_ip(interface_name, ip)
            else:
                logger.info(f"IP '{ip}' already exists on interface '{interface_name}'. Skipping.")

        logger.info(f"Saving IP '{ip}' ({mode}) on '{interface_name}' to settings.")

        saved_interface = self.get_saved_interface_by_name(interface_name)
        # it not saved, create a new one
        if saved_interface is None:
            # If the interface is not saved, create a new one
            saved_interface = NetworkInterface(
                name=interface_name,
                addresses=[],
                routes=[],
            )

        new_address = InterfaceAddress(ip=ip, mode=mode)
        saved_interface.addresses = [address for address in saved_interface.addresses if str(address.ip) != str(ip)]
        saved_interface.addresses.append(new_address)
        # remove duplicates. this will prevent multiple client entries on the same interface
        saved_interface.addresses = list(set(saved_interface.addresses))

        self._update_interface_settings(interface_name, saved_interface)

    def remove_ip(self, interface_name: str, ip_address: str) -> None:
        """Delete IP address appended on the interface

        Args:
            interface_name (str): Interface name
            ip_address (str): IP address to be deleted
        """
        logger.info(f"Deleting IP {ip_address} from interface {interface_name}.")
        static_ip = self.is_static_ip(ip_address)
        try:
            if self._is_dhcp_server_running_on_interface(interface_name) and str(
                self._dhcp_server_on_interface(interface_name).ipv4_gateway
            ) == str(ip_address):
                self.remove_dhcp_server_from_interface(interface_name)
            self.network_handler.remove_static_ip(interface_name, ip_address)
        except Exception as error:
            raise RuntimeError(f"Cannot delete IP '{ip_address}' from interface {interface_name}.") from error

        saved_interface = self.get_saved_interface_by_name(interface_name)

        if saved_interface is None:
            logger.error(f"Interface {interface_name} is not managed by Cable Guy. Not deleting IP {ip_address}.")
            return

        saved_interface.addresses = [
            address for address in saved_interface.addresses if str(address.ip) != str(ip_address)
        ]
        if not static_ip:
            saved_interface.addresses = [
                address for address in saved_interface.addresses if address.mode != AddressMode.Client
            ]

        self._remove_orphaned_subnet_route(interface_name, ip_address, saved_interface)

        self._update_interface_settings(interface_name, saved_interface)

    def _remove_orphaned_subnet_route(
        self, interface_name: str, ip_address: str, saved_interface: NetworkInterface
    ) -> None:
        # A subnet route previously adopted will outlive its IP and can hijack traffic
        try:
            addr = ipaddress.ip_address(ip_address)
        except ValueError:
            return
        if addr.is_unspecified:
            return

        prefixlen = 24 if addr.version == 4 else 64
        subnet = ipaddress.ip_network((addr, prefixlen), strict=False)
        try:
            remaining = self.get_interface_by_name(interface_name).addresses
        except Exception as error:
            logger.error(f"Could not check remaining addresses on {interface_name}: {error}")
            return
        for address in remaining:
            try:
                other = ipaddress.ip_address(str(address.ip))
            except ValueError:
                continue
            if other.version == addr.version and other in subnet:
                return

        try:
            self.ipr.route("del", dst=str(subnet), oif=self._get_interface_index(interface_name))
            logger.info(f"Removed orphaned route {subnet} from interface {interface_name}.")
        except NetlinkError as error:
            # the kernel already removes its own connected routes on address deletion, so a missing route is fine
            if error.code not in (errno.ESRCH, errno.ENOENT):
                logger.error(f"Failed to remove orphaned route {subnet} on {interface_name}: {error}")
                return

        saved_interface.routes = [route for route in saved_interface.routes if route.destination != str(subnet)]

    def get_interface_by_name(self, name: str, include_dhcp_markers: bool = False) -> NetworkInterface:
        """Get interface by name.

        Args:
            name (str): Interface name
            include_dhcp_markers (bool, optional): Include DHCP markers. Defaults to False

        Returns:
            NetworkInterface: Interface object
        """
        for interface in self.get_ethernet_interfaces(include_dhcp_markers):
            if interface.name == name:
                return interface
        raise ValueError(f"No interface with name '{name}' is present.")

    def get_saved_interface_by_name(self, name: str) -> Optional[NetworkInterface]:
        return next((i for i in self._settings.content if i.name == name), None)

    def remove_saved_interface(self, interface_name: str) -> bool:
        """Remove the saved configuration entry of an interface, present or not.

        Only the saved settings change. Nothing is looked up or changed on the OS, so this also works for an
        interface that is missing, which no other route can clean up.

        Returns:
            bool: True if an entry was removed, False if none was saved for this name
        """
        if self.get_saved_interface_by_name(interface_name) is None:
            return False
        logger.info(f"Removing saved configuration for interface '{interface_name}'.")
        self._settings.content = [interface for interface in self._settings.content if interface.name != interface_name]
        self._manager.save()
        # The cached view can carry the saved priority of a present interface.
        self.get_ethernet_interfaces.invalidate()  # type: ignore[attr-defined]
        return True

    # pylint: disable=too-many-locals
    def get_interfaces(self, filter_wifi: bool = False, include_dhcp_markers: bool = False) -> List[NetworkInterface]:
        """Get interfaces information

        Args:
            filter_wifi (boolean, optional): Enable wifi interface filtering
            include_dhcp_markers (boolean, optional): DHCP marker is the IP 0.0.0.0 AddressMode.Client, used to
            inform cable guy that a dynamic IP should be acquired if available.

        Returns:
            List of NetworkInterface instances available
        """
        result = []
        for interface, addresses in psutil.net_if_addrs().items():
            # We don't care about virtual ethernet interfaces
            ## Virtual interfaces are created by programs such as docker
            ## and they are an abstraction of real interfaces, the ones that we want to configure.
            if not self.is_valid_interface_name(interface, filter_wifi):
                continue

            valid_addresses = []
            for address in addresses:
                # We just care about IPV4 addresses
                if not address.family == AddressFamily.AF_INET:
                    continue

                valid_ip = EthernetManager.weak_is_ip_address(address.address)
                ip = address.address if valid_ip else "undefined"

                is_static_ip = self.is_static_ip(ip)

                # Populate our output item
                if self._is_dhcp_server_running_on_interface(interface) and str(
                    self._dhcp_server_on_interface(interface).ipv4_gateway
                ) == str(ip):
                    mode = AddressMode.Server
                    if self._dhcp_server_on_interface(interface).is_backup_server:
                        mode = AddressMode.BackupServer
                else:
                    mode = AddressMode.Unmanaged if is_static_ip and valid_ip else AddressMode.Client
                valid_addresses.append(InterfaceAddress(ip=ip, mode=mode))
            # Check if there is a 0.0.0.0 AddressMode.Client in current interface on self._settings.content and if not in valid_addresses add it
            interface_settings = self.get_saved_interface_by_name(interface)
            if (
                include_dhcp_markers
                and interface_settings
                and any(
                    str(address.ip) == "0.0.0.0" and address.mode == AddressMode.Client
                    for address in interface_settings.addresses
                )
                and not any(
                    str(address.ip) == "0.0.0.0" and address.mode == AddressMode.Client for address in valid_addresses
                )
            ):
                valid_addresses.append(InterfaceAddress(ip="0.0.0.0", mode=AddressMode.Client))
            info = self.get_interface_info(interface)
            saved_interface = self.get_saved_interface_by_name(interface)
            # Get priority from saved interface or from current interface metrics, defaulting to None if neither exists
            priority = None
            if saved_interface and saved_interface.priority is not None:
                priority = saved_interface.priority
            else:
                interface_metric = self.get_interface_priority(interface)
                if interface_metric:
                    priority = interface_metric.priority

            routes = self.get_routes(interface, ignore_unmanaged=False)

            interface_data = NetworkInterface(
                name=interface, addresses=valid_addresses, info=info, priority=priority, routes=list(routes)
            )
            # Check if it's valid and add to the result
            if self.validate_interface_data(interface_data, filter_wifi):
                result += [interface_data]

        return result

    @temporary_cache(timeout_seconds=10)
    def get_ethernet_interfaces(self, include_dhcp_markers: bool = False) -> List[NetworkInterface]:
        """Get ethernet interfaces information

        Args:
            include_dhcp_markers (boolean, optional): DHCP marker is the IP 0.0.0.0 AddressMode.Client, used to
            inform cable guy that a dynamic IP should be acquired if available.

        Returns:
            List of NetworkInterface instances available
        """
        return self.get_interfaces(filter_wifi=True, include_dhcp_markers=include_dhcp_markers)

    @temporary_cache(timeout_seconds=10)
    def get_primary_interfaces(self) -> PrimaryInterfaces:
        """Get the main ethernet and wifi interface names

        Ethernet is the physical, non-wireless interface with the best default route (lowest metric), falling
        back to name order for interfaces without one; wifi prefers a station interface over virtual access
        point ones (e.g. uap0).
        """
        metrics = {metric.name: metric.priority for metric in self.get_interfaces_priority()}
        ethernet = sorted(
            (
                name
                for name in psutil.net_if_addrs()
                if self.is_valid_interface_name(name, filter_wifi=True)
                and Path(f"/sys/class/net/{name}/device").exists()
            ),
            key=lambda name: (name not in metrics, metrics.get(name, 0), name),
        )
        wifi = sorted(self._get_wifi_interface_types(), key=lambda item: (item[1] != NL80211_IFTYPE_STATION, item[0]))
        return PrimaryInterfaces(
            ethernet=ethernet[0] if ethernet else None,
            wifi=wifi[0][0] if wifi else None,
        )

    def get_interface_ndb(self, interface_name: str) -> Any:
        """Get interface NDB information for interface

        Args:
            interface_name (str): Interface name

        Returns:
            pyroute2.ndb.objects.interface.Interface: pyroute2 interface object
        """
        return self.ndb.interfaces.dump().filter(ifname=interface_name)[0]

    @temporary_cache(timeout_seconds=1)
    def get_interfaces_priority(self) -> List[NetworkInterfaceMetric]:
        """Get priority of network interfaces dhcpcd otherwise fetch from ipr.

        Returns:
            List[NetworkInterfaceMetric]: List of interface priorities, lower is higher priority
        """
        return self._get_interfaces_priority_from_ipr()

    def _get_interfaces_priority_from_ipr(self) -> List[NetworkInterfaceMetric]:
        """Get the priority metrics for all network interfaces that are UP and RUNNING.

        Returns:
            List[NetworkInterfaceMetric]: A list of priority metrics for each active interface.
        """

        interfaces = self.ipr.get_links()
        # I hope that you are not here to move this code to IPv6.
        # If that is the case, you'll need to figure out a way to handle
        # priorities between interfaces, between IP categories.
        # GLHF
        routes = self.ipr.get_routes(family=AddressFamily.AF_INET)

        # First find interfaces with default routes
        interfaces_with_default_routes = set()
        for route in routes:
            dst = route.get_attr("RTA_DST")
            oif = route.get_attr("RTA_OIF")
            if dst is None and oif is not None:  # Default route
                interfaces_with_default_routes.add(oif)

        # Generate a dict of index to network name, but only for interfaces that are UP and RUNNING
        # IFF_UP flag is 0x1, IFF_RUNNING is 0x40 in Linux
        name_dict = {
            iface["index"]: iface.get_attr("IFLA_IFNAME")
            for iface in interfaces
            if (iface["flags"] & 0x1) and (iface["flags"] & 0x40) and iface["index"] in interfaces_with_default_routes
        }

        # Get metrics for default routes of active interfaces
        interface_metrics: Dict[int, int] = {}
        for route in routes:
            oif = route.get_attr("RTA_OIF")
            if oif in name_dict and route.get_attr("RTA_DST") is None:  # Only default routes
                metric = route.get_attr("RTA_PRIORITY", 0)
                # Keep the highest metric for each interface
                if oif not in interface_metrics or metric > interface_metrics[oif]:
                    interface_metrics[oif] = metric

        # Create the list of interface metrics
        return [
            NetworkInterfaceMetric(index=index, name=name, priority=interface_metrics.get(index, 0))
            for index, name in name_dict.items()
        ]

    def set_interfaces_priority(self, interfaces: List[NetworkInterfaceMetricApi]) -> None:
        """Sets network interface priority. This is an abstraction function for different
        implementations.

        Args:
            interfaces (List[NetworkInterfaceMetricApi]): A list of interfaces and their priority metrics.
                sorted by priority to set, if values are undefined.
        """
        self.network_handler.set_interfaces_priority(interfaces)
        # save to settings
        for interface in interfaces:
            saved_interface = self.get_saved_interface_by_name(interface.name)
            if saved_interface is None:
                saved_interface = NetworkInterface(
                    name=interface.name, addresses=[], priority=interface.priority, routes=[]
                )
            saved_interface.priority = interface.priority
            self._update_interface_settings(interface.name, saved_interface)

    def get_interface_priority(self, interface_name: str) -> Optional[NetworkInterfaceMetric]:
        """Get the priority metric for a network interface.

        Args:
            interface_name (str): The name of the network interface.

        Returns:
            Optional[NetworkInterfaceMetric]: The priority metric for the interface, or None if no metric found.
        """
        metric: NetworkInterfaceMetric
        for metric in self.get_interfaces_priority():
            if interface_name == metric.name:
                return metric

        return None

    @staticmethod
    def set_interface_priority(name: str, priority: int) -> None:
        """Set interface priority

        Args:
            name (str): Interface name
            priority (int): Priority
        """

        # Change the priority for all routes that are using this interface
        # There is no pretty way of doing it with pyroute2
        result = subprocess.run(
            ["ifmetric", name, str(priority)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(f"Failed to change network priority {name}")

    def get_interface_info(self, interface_name: str) -> InterfaceInfo:
        """Get interface info field

        Args:
            interface_name (str): Interface name

        Returns:
            InterfaceInfo object
        """
        metric = self.get_interface_priority(interface_name)
        priority = metric.priority if metric else 0
        interface = self.get_interface_ndb(interface_name)
        return InterfaceInfo(
            connected=interface.carrier != 0,
            number_of_disconnections=interface.carrier_down_count,
            priority=priority,
        )

    def add_route(self, interface_name: str, route: Route) -> None:
        self._execute_route("add", interface_name, route)

    def remove_route(self, interface_name: str, route: Route) -> None:
        self._execute_route("del", interface_name, route)

    def _execute_route(self, action: str, interface_name: str, route: Route) -> None:
        if not self.is_valid_interface_name(interface_name, filter_wifi=True):
            logger.debug(f"Ignoring route action '{action}' for forbidden interface '{interface_name}'.")
            return

        current_interface = self.get_saved_interface_by_name(interface_name)
        if not current_interface:
            raise ValueError(f"Interface {interface_name} not found")

        try:
            interface_index = self._get_interface_index(interface_name)
            gateway = self.__class__._normalize_gateway(route.destination, route.gateway)

            self.ipr.route(
                action,
                oif=interface_index,
                dst=str(route.destination),
                gateway=str(gateway) if gateway else None,
                priority=route.priority if action == "add" else None,
            )

            act = "Removed" if action == "del" else "Added" if action == "add" else action
            logger.info(f"{act} route to {route.destination} via {gateway} on {interface_name}")
        except NetlinkError as error:
            already_present = error.code == errno.EEXIST and action == "add"
            already_absent = error.code in (errno.ENOENT, errno.ESRCH) and action == "del"
            if not already_present and not already_absent:
                act = "Remove" if action == "del" else "Add" if action == "add" else action
                logger.error(f"Failed to {act} route {route.destination} via {gateway} on {interface_name}: {error}")
                raise
            logger.debug(
                f"Route {route.destination} via {gateway} on {interface_name} already "
                f"{'exists' if already_present else 'absent'}, persisting anyway"
            )
        except Exception as error:
            act = "Remove" if action == "del" else "Add" if action == "add" else action
            logger.error(f"Failed to {act} route {route.destination} via {gateway} on {interface_name}: {error}")
            raise

        current_interface.routes = persist_managed_route(current_interface.routes, action, route)
        self._update_interface_settings(interface_name, current_interface)

    def get_routes(self, interface_name: str, ignore_unmanaged: bool = True) -> Set[Route]:
        try:
            interface_index = self._get_interface_index(interface_name)
            raw_routes = self.ipr.get_routes(oif=interface_index)
        except Exception as err:
            logger.error(f"Failed to get routes for {interface_name}: {err}")
            return set()

        saved_iface = self.get_saved_interface_by_name(interface_name)
        saved_routes = saved_iface.routes if saved_iface is not None else []

        routes: Set[Route] = set()
        for raw_route in raw_routes:
            # Kernel-maintained connected routes are created/removed automatically alongside their
            # interface addresses. Adopting them would turn them into persistent routes
            # that outlive their IP, so we ignore them entirely.
            if raw_route["proto"] == rtprotos["RTPROT_KERNEL"]:
                continue
            try:
                route = self._parse_route(raw_route)

            except Exception as err:
                logger.error(f"Failed to parse route record {raw_route}: {err}")
                continue

            # Synchronize the 'managed' attribute
            for saved_route in saved_routes:
                if saved_route == route:
                    route.managed = saved_route.managed

            if ignore_unmanaged and not route.managed:
                continue

            routes.add(route)

        return routes

    def _parse_route(
        self,
        raw_route: Any,
    ) -> Route:
        raw_destination: Optional[str] = raw_route.get_attr("RTA_DST")
        raw_prefixlen: int = raw_route["dst_len"]
        raw_gateway: Optional[str] = raw_route.get_attr("RTA_GATEWAY")
        raw_priority: int = raw_route.get_attr("RTA_PRIORITY")

        # Parse destination
        if raw_destination is None:
            net = "0.0.0.0/0" if raw_route["family"] == AddressFamily.AF_INET else "::/0"
        else:
            net = f"{raw_destination}/{raw_prefixlen}"

        route = Route(
            destination=net,
            gateway=raw_gateway,
            priority=raw_priority,
        )
        # Parse gateway
        route.gateway = self.__class__._normalize_gateway(route.destination, route.gateway)

        return route

    @staticmethod
    def _normalize_gateway(destination: IPvAnyNetwork, gateway: Optional[IPvAnyAddress]) -> Optional[IPvAnyAddress]:
        if gateway is None:
            return None

        if destination.version == 4 and gateway.version != 4:
            raise ValueError(f"Gateway {gateway} must be IPv4 for destination {destination}")

        if destination.version == 6 and gateway.version != 6:
            raise ValueError(f"Gateway {gateway} must be IPv6 for destination {destination}")

        return gateway

    def _is_ip_on_interface(self, interface_name: str, ip_address: str) -> bool:
        interface = self.get_interface_by_name(interface_name)
        return any(True for address in interface.addresses if str(address.ip) == str(ip_address))

    def _is_ip_saved_on_interface(self, interface_name: str, ip_address: str) -> bool:
        interface = self.get_saved_interface_by_name(interface_name)
        if interface is None:
            return False
        return any(True for address in interface.addresses if str(address.ip) == str(ip_address))

    def _dhcp_server_on_interface(self, interface_name: str) -> DHCPServerManager:
        try:
            return next(dhcp_server for dhcp_server in self._dhcp_servers if dhcp_server.interface == interface_name)
        except StopIteration as error:
            raise ValueError(f"No DHCP server running on interface {interface_name}.") from error

    def _is_dhcp_server_running_on_interface(self, interface_name: str) -> bool:
        try:
            return bool(self._dhcp_server_on_interface(interface_name))
        except Exception:
            return False

    def remove_dhcp_server_from_interface(self, interface_name: str) -> None:
        """
        Removes a DHCP server from an interface and saves it to the settings file
        The DHCP Server entry is removed from the address list and is replaced by an
        Unmanaged address
        """
        logger.info(f"Removing DHCP server from interface '{interface_name}'.")
        try:
            self._dhcp_servers.remove(self._dhcp_server_on_interface(interface_name))
        except ValueError:
            # If the interface does not have a DHCP server running on, no need to raise
            pass
        except Exception as error:
            raise RuntimeError("Cannot remove DHCP server from interface.") from error

        saved_interface = self.get_saved_interface_by_name(interface_name)
        if saved_interface is None:
            return
        # Get all non-server addresses
        new_ip_list = [
            address
            for address in saved_interface.addresses
            if address.mode not in [AddressMode.Server, AddressMode.BackupServer]
        ]
        # Find the server address if it exists and convert it to unmanaged
        gateway_addresses = [
            address
            for address in saved_interface.addresses
            if address.mode in [AddressMode.Server, AddressMode.BackupServer]
        ]
        if gateway_addresses:
            # Convert the server address to unmanaged
            for gateway_address in gateway_addresses:
                new_ip_list.append(InterfaceAddress(ip=gateway_address.ip, mode=AddressMode.Unmanaged))

        saved_interface.addresses = new_ip_list
        self._update_interface_settings(interface_name, saved_interface)

    def add_dhcp_server_to_interface(self, interface_name: str, ipv4_gateway: str, backup: bool = False) -> None:
        """
        Adds a DHCP server to an interface and saves it to the settings file
        """
        if self._is_dhcp_server_running_on_interface(interface_name):
            dhcp_on_interface = self._dhcp_server_on_interface(interface_name)
            if (
                str(dhcp_on_interface.ipv4_gateway) == str(ipv4_gateway)
                and dhcp_on_interface.is_backup_server == backup
                and self._is_ip_on_interface(interface_name, ipv4_gateway)
            ):
                logger.warning(
                    f"DHCP server with gateway '{ipv4_gateway}' and backup '{backup}' already exists on interface '{interface_name}'"
                )
                return
            logger.info(
                f"Removing DHCP server on '{dhcp_on_interface.ipv4_gateway}'('{dhcp_on_interface.is_backup_server}') from '{interface_name}'"
            )
            self.remove_dhcp_server_from_interface(interface_name)

        self.add_static_ip(
            interface_name, ipv4_gateway, mode=AddressMode.Server if not backup else AddressMode.BackupServer
        )
        logger.info(f"Adding DHCP server with gateway '{ipv4_gateway}' to interface '{interface_name}'.")
        # The core container is recreated on every boot, so the leases are kept next to the settings.
        # Without them dnsmasq hands out addresses in request order and devices can swap IPs.
        self._dhcp_servers.append(
            DHCPServerManager(
                interface_name,
                IPv4Address(ipv4_gateway),
                lease_time="30d",
                backup=backup,
                lease_dir=self._manager.config_folder,
            )
        )

        saved_interface = self.get_saved_interface_by_name(interface_name)
        if saved_interface is None:
            saved_interface = NetworkInterface(name=interface_name, addresses=[], priority=None, routes=[])

        self._update_interface_settings(interface_name, saved_interface)

    def stop(self) -> None:
        """Perform steps necessary to properly stop the manager."""
        for dhcp_server in self._dhcp_servers:
            dhcp_server.stop()

    def __del__(self) -> None:
        self.stop()

    def priorities_mismatch(self) -> List[NetworkInterface]:
        """Check if the current interface priorities differ from the saved ones.
        Uses sets for order-independent comparison of NetworkInterfaceMetric objects,
        which compare only name and priority fields.

        Returns:
            bool: True if priorities don't match, False if they do
        """

        mismatched_interfaces = []
        current_priorities = {interface.name: interface.priority for interface in self.get_interfaces_priority()}

        for interface in self._settings.content:
            if interface.priority is None:
                continue
            if interface.name in current_priorities and interface.priority != current_priorities[interface.name]:
                logger.info(
                    f"Priority mismatch for {interface.name}: {interface.priority} != {current_priorities[interface.name]}"
                )
                mismatched_interfaces.append(interface)

        return mismatched_interfaces

    def config_mismatch(self) -> Set[NetworkInterface]:
        """Check if the current interface config differs from the saved ones.

        Returns:
            bool: True if config doesn't match, False if it does
        """

        mismatches: Set[NetworkInterface] = set()
        current_interfaces = self.get_ethernet_interfaces()
        if len(self._settings.content) == 0:
            logger.debug("No saved configuration found")
            logger.debug(f"Current configuration: {self._settings}")
            return mismatches

        saved_interfaces = {interface.name: interface for interface in self._settings.content}

        for current_interface in current_interfaces:
            if current_interface.name not in saved_interfaces:
                logger.debug(f"Interface {current_interface.name} not in saved configuration, skipping")
                continue
            saved_interface = saved_interfaces[current_interface.name]

            for saved_address in saved_interface.addresses:
                if saved_address.mode == AddressMode.Client:
                    if any(addr.mode == AddressMode.Client for addr in current_interface.addresses):
                        # A lease that is lost later is asked for at once
                        self._dhcp_client_retry_at.pop(current_interface.name, None)
                    elif time.monotonic() >= self._dhcp_client_retry_at.get(current_interface.name, 0):
                        logger.info(f"Mismatch detected for {current_interface.name}: missing dhcp client address")
                        self._dhcp_client_retry_at[current_interface.name] = (
                            time.monotonic() + self.DHCP_CLIENT_RETRY_INTERVAL_S
                        )
                        mismatches.add(saved_interface)
                # Handle Server/BackupServer and Unmanaged modes
                elif saved_address.mode in [AddressMode.Server, AddressMode.BackupServer, AddressMode.Unmanaged]:
                    if saved_address not in current_interface.addresses:
                        logger.info(
                            f"Mismatch detected for {current_interface.name}: "
                            f"saved address {saved_address.ip} ({saved_address.mode}) not found in current addresses "
                            f"[{', '.join(f'{addr.ip} ({addr.mode})' for addr in current_interface.addresses)}]"
                        )
                        mismatches.add(saved_interface)

        return mismatches

    async def watchdog(self) -> None:
        """
        periodically checks the interfaces states against the saved settings,
        if there is a mismatch, it will apply the saved settings
        """
        while True:
            try:
                mismatches = self.config_mismatch()
                if mismatches:
                    logger.warning("Interface config mismatch, applying saved settings.")
                    logger.debug(f"Mismatches: {mismatches}")
                    for interface in mismatches:
                        logger.info(f"Applying saved settings for {interface.name}")
                        await self.set_configuration(interface, watchdog_call=True)
                priority_mismatch = self.priorities_mismatch()
                if priority_mismatch:
                    logger.warning("Interface priorities mismatch, applying saved settings.")
                    priorities = [
                        NetworkInterfaceMetricApi(name=interface.name, priority=interface.priority)
                        for interface in self._settings.content
                        if interface.priority is not None
                    ]
                    self.set_interfaces_priority(priorities)
                await asyncio.sleep(5)
            except Exception as error:
                logger.error(f"Error in watchdog: {error}")
                await asyncio.sleep(5)

    def _get_dhcp_server_attribute(
        self, interface_name: Optional[str] = None, attribute: str = "leases"
    ) -> Dict[str, Any]:
        if interface_name:
            try:
                return {interface_name: getattr(self._dhcp_server_on_interface(interface_name), attribute)}
            except ValueError:
                return {}
        return {dhcp_server.interface: getattr(dhcp_server, attribute) for dhcp_server in self._dhcp_servers}

    def get_dhcp_server_leases(self, interface_name: Optional[str] = None) -> Dict[str, List[DHCPServerLease]]:
        return self._get_dhcp_server_attribute(interface_name, "leases")

    def get_dhcp_server_details(self, interface_name: Optional[str] = None) -> Dict[str, DHCPServerDetails]:
        return self._get_dhcp_server_attribute(interface_name, "details")
