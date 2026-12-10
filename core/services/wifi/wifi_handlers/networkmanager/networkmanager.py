import asyncio
import glob
import hashlib
import json
import platform
import re
import select
import shutil
import signal
import subprocess
from concurrent.futures import CancelledError
from enum import Enum
from typing import Any, Dict, List, NamedTuple, Optional

import sdbus
from commonwealth.utils.general import device_id
from exceptions import HotspotNotSupported, InterfaceNotFound
from loguru import logger
from sdbus.dbus_exceptions import DbusUnknownMethodError
from sdbus_async.networkmanager import (
    AccessPoint,
    DeviceState,
    DeviceType,
    IPv4Config,
    NetworkConnectionSettings,
    NetworkDeviceWireless,
    NetworkManager,
    NetworkManagerSettings,
)
from sdbus_async.networkmanager.enums import AccessPointCapabilities, WpaSecurityFlags
from typedefs import (
    HotspotInterface,
    SavedWifiNetwork,
    ScannedWifiNetwork,
    WifiCredentials,
    WifiStatus,
)
from wifi_handlers.AbstractWifiHandler import AbstractWifiManager


class WifiInterface(NamedTuple):
    name: str
    device_path: str


class HotspotMode(Enum):
    # The AP runs beside the card's station interface
    SHARED = "shared"
    # The card runs one interface at a time, so the AP replaces its station while the hotspot is on
    DEDICATED = "dedicated"


class CreateAPException(Exception):
    pass


class InvalidConfigurationError(Exception):
    pass


class NetworkManagerWifi(AbstractWifiManager):
    """NetworkManager implementation of the WiFi manager interface.

    This class provides WiFi management functionality using NetworkManager and supports
    both client and access point (hotspot) modes.
    """

    # pylint: disable=too-many-instance-attributes

    def __init__(self) -> None:
        """Initialize NetworkManager WiFi handler."""
        super().__init__()
        self._bus = sdbus.sd_bus_open_system()
        self._nm: Optional[NetworkManager] = None
        self._nm_settings: Optional[NetworkManagerSettings] = None
        self._create_ap_process: Optional[subprocess.Popen[str]] = None
        self._ap_interface = "uap0"
        self._unmanaged_interface: Optional[str] = None
        self._dedicated_interface: Optional[str] = None
        self._tasks: List[asyncio.Task[Any]] = []
        self._nm = NetworkManager(self._bus)
        self._nm_settings = NetworkManagerSettings(self._bus)
        logger.info("NetworkManagerWifi initialized")

    async def _all_wifi_devices(self) -> Dict[str, str]:
        """Map wifi interface names to their device paths, including the AP interface"""
        assert self._nm is not None
        devices: Dict[str, str] = {}
        for device_path in await self._nm.get_devices():
            device = NetworkDeviceWireless(device_path, self._bus)
            # A card can be unplugged between listing the devices and reading its properties
            try:
                if await device.device_type != DeviceType.WIFI:
                    continue
                name = await device.interface
            except DbusUnknownMethodError:
                logger.debug(f"Device {device_path} disappeared while listing wifi interfaces")
                continue
            devices[name] = device_path
        return devices

    async def _wifi_devices(self) -> Dict[str, str]:
        """Map wifi interface names to their device paths, queried live so hot-plugged cards show up"""
        devices = await self._all_wifi_devices()
        devices.pop(self._ap_interface, None)
        return devices

    async def _wifi_device_path(self, interface: str) -> Optional[str]:
        return (await self._all_wifi_devices()).get(interface)

    async def _set_interface_managed(self, interface: str, managed: bool) -> None:
        device_path = await self._wifi_device_path(interface)
        if device_path is None:
            logger.warning(f"Cannot change managed state of {interface}: device is gone")
            return
        device = NetworkDeviceWireless(device_path, self._bus)
        try:
            if await device.managed == managed:
                return
            await device.managed.set_async(managed)
            logger.info(f"Set {interface} managed={managed}")
        except Exception as e:
            logger.warning(f"Cannot change managed state of {interface}: {e}")

    async def _unmanage_hotspot_card(self) -> None:
        parent = await self.hotspot_interface()
        if parent is None:
            return
        self._unmanaged_interface = parent
        await self._set_interface_managed(parent, False)
        await self._set_interface_managed(self._ap_interface, False)

    async def _manage_hotspot_card(self) -> None:
        self._release_dedicated_card()
        parent = self._unmanaged_interface
        self._unmanaged_interface = None
        if parent is not None:
            await self._set_interface_managed(parent, True)

    def _release_dedicated_card(self) -> None:
        parent = self._dedicated_interface
        if parent is None:
            return
        self._dedicated_interface = None
        # The card runs one interface at a time, so the AP interface has to go before the station comes back
        try:
            self._delete_virtual_interface()
        except subprocess.CalledProcessError as error:
            logger.error(f"Failed to remove virtual interface: {error}")
        subprocess.run(["ip", "link", "set", parent, "up"], check=False)

    async def _manage_all_wifi_devices(self) -> None:
        for name in await self._all_wifi_devices():
            await self._set_interface_managed(name, True)

    async def _wifi_device(self, interface: Optional[str]) -> Optional[WifiInterface]:
        """The requested interface, or the first one when no interface is requested."""
        devices = await self._wifi_devices()
        if interface is None:
            first = next(iter(devices.items()), None)
            if first is None:
                return None
            name, device_path = first
            return WifiInterface(name, device_path)
        if interface not in devices:
            raise InterfaceNotFound(interface)
        return WifiInterface(interface, devices[interface])

    async def get_interfaces(self) -> List[str]:
        # A card hosting the AP on its own cannot be a client until the hotspot stops
        return [name for name in await self._wifi_devices() if name != self._dedicated_interface]

    async def hotspot_interface(self) -> Optional[str]:
        devices = await self._wifi_devices()
        # Fall back to another card if the chosen one is unplugged or cannot host the AP, so the hotspot keeps working
        preferred = self._settings_manager.settings.hotspot_interface
        if preferred in devices and self._hotspot_mode(preferred) is not None:
            return preferred
        # Falling back to a dedicated card would take it away from its client, so it has to be chosen
        return next((name for name in devices if self._hotspot_mode(name) is HotspotMode.SHARED), None)

    async def hotspot_interfaces(self) -> List[HotspotInterface]:
        interfaces = []
        for name in await self._wifi_devices():
            mode = self._hotspot_mode(name)
            if mode is not None:
                interfaces.append(HotspotInterface(name=name, dedicated=mode is HotspotMode.DEDICATED))
        return interfaces

    async def set_hotspot_interface(self, interface: str) -> None:
        if interface not in await self._wifi_devices():
            raise InterfaceNotFound(interface)
        if self._hotspot_mode(interface) is None:
            raise HotspotNotSupported(interface)
        self._settings_manager.settings.hotspot_interface = interface
        self._settings_manager.save()
        was_running = await self.hotspot_is_running()
        # The AP interface is bound to its parent card, so it has to be recreated
        await self.disable_hotspot(save_settings=False)
        if was_running:
            await self.enable_hotspot(save_settings=False)

    def _delete_virtual_interface(self) -> None:
        existing = subprocess.run(
            ["ip", "link", "show", self._ap_interface],
            capture_output=True,
            check=False,
        )
        if existing.returncode != 0:
            return
        subprocess.run(["iw", "dev", self._ap_interface, "del"], check=True)
        logger.info(f"Removed virtual AP interface {self._ap_interface}")

    # pylint: disable=too-many-return-statements
    async def _create_virtual_interface(self, starting_hotspot: bool = True) -> bool:
        """Create virtual AP interface using iw"""
        try:
            self._delete_virtual_interface()
        except subprocess.CalledProcessError as error:
            logger.error(f"Failed to remove virtual interface: {error}")
            return False

        phys_name = await self.hotspot_interface()
        if phys_name is None:
            logger.error("No wifi interface can host the AP")
            return False
        dedicated = self._hotspot_mode(phys_name) is HotspotMode.DEDICATED
        if dedicated and not starting_hotspot:
            # Taking the card's station down for a hotspot that is not starting would only drop its client
            return False

        try:
            # The kernel copies the parent's address. Changing it afterwards is not supported on
            # every AP interface and drops the interface out of AP mode, so the address is set here.
            address = self._ap_interface_address(phys_name)
        except Exception as error:
            logger.error(f"Could not derive an address for {self._ap_interface}: {error}")
            return False

        if dedicated:
            # The station has to be down for the AP interface to come up on a card that runs one at a time
            subprocess.run(["ip", "link", "set", phys_name, "down"], check=False)
            self._dedicated_interface = phys_name
        try:
            subprocess.run(
                [
                    "iw",
                    "dev",
                    phys_name,
                    "interface",
                    "add",
                    self._ap_interface,
                    "type",
                    "__ap",
                    "addr",
                    address,
                ],
                check=True,
            )
        except subprocess.CalledProcessError as error:
            logger.error(f"Failed to create virtual interface: {error}")
            # Adding an AP can take the parent down; put it back if the add failed
            self._dedicated_interface = None
            subprocess.run(["ip", "link", "set", phys_name, "up"], check=False)
            return False
        logger.info(f"Created virtual AP interface {self._ap_interface}")

        try:
            subprocess.run(["ip", "link", "set", self._ap_interface, "up"], check=True)
        except subprocess.CalledProcessError as error:
            logger.error(f"Failed to bring up the virtual interface: {error}")
            return False
        subprocess.run(["iw", phys_name, "set", "power_save", "off"], check=False)
        # An AP interface may not implement power save. That must not undo the bring-up.
        subprocess.run(["iw", self._ap_interface, "set", "power_save", "off"], check=False)
        return True

    def _iw_output(self, args: List[str]) -> Optional[str]:
        result = subprocess.run(["iw", *args], capture_output=True, text=True, check=False)
        if result.returncode != 0:
            logger.warning(f"iw {' '.join(args)} failed: {result.stderr.strip()}")
            return None
        return result.stdout

    def _hotspot_mode(self, interface: str) -> Optional[HotspotMode]:
        info = self._iw_output(["dev", interface, "info"])
        if info is None:
            return None
        match = re.search(r"wiphy\s+(?:phy)?(\d+)", info)
        if match is None:
            logger.warning(f"Could not find a phy for {interface}")
            return None
        phy_info = self._iw_output(["phy", f"phy{match.group(1)}", "info"])
        if phy_info is None:
            return None
        mode = self._phy_hotspot_mode(phy_info)
        if mode is HotspotMode.DEDICATED and not self._kernel_sends_dedicated_beacons(platform.release()):
            return None
        return mode

    @staticmethod
    def _kernel_sends_dedicated_beacons(release: str) -> bool:
        """rtw88 USB cards, the usual single-interface ones, sent no beacons before commit faa2e484b393"""
        match = re.match(r"(\d+)\.(\d+)\.(\d+)", release)
        if match is None:
            return False
        version = tuple(int(part) for part in match.groups())
        return version >= (6, 12, 0) or (6, 6, 54) <= version < (6, 7, 0)

    @staticmethod
    def _phy_hotspot_mode(info: str) -> Optional[HotspotMode]:
        marker = "valid interface combinations:"
        if marker in info:
            blocks = re.split(r"\n\s+\*\s+", info.split(marker, 1)[1])
            if any(NetworkManagerWifi._combination_allows_ap_and_station(block) for block in blocks):
                return HotspotMode.SHARED
            hosts_ap = any(re.search(r"#\{[^}]*(?<![\w/])AP(?![\w/])", block) for block in blocks)
        else:
            # Without combinations mac80211 runs one interface per card
            modes = info.split("Supported interface modes:", 1)[-1]
            hosts_ap = re.search(r"(?m)^\s+\*\s+AP\s*$", modes) is not None
        return HotspotMode.DEDICATED if hosts_ap else None

    @staticmethod
    def _combination_allows_ap_and_station(combination: str) -> bool:
        ap_slots = 0
        managed_slots = 0
        for types_text, limit_text in re.findall(r"#\{\s*([^}]+)\}\s*<=\s*(\d+)", combination):
            types = {part.strip() for part in types_text.split(",")}
            limit = int(limit_text)
            has_ap = "AP" in types
            has_managed = "managed" in types
            # One shared slot cannot be an AP and a station at the same time
            if has_ap and has_managed:
                if limit >= 2:
                    return True
                continue
            if has_ap:
                ap_slots = max(ap_slots, limit)
            if has_managed:
                managed_slots = max(managed_slots, limit)
        return ap_slots >= 1 and managed_slots >= 1

    @staticmethod
    def _ap_interface_address(phys_name: str) -> str:
        """A locally administered address for the AP interface.

        Derived from the physical interface's permanent address, which does not
        change when NetworkManager puts a temporary address on it.
        """
        link = json.loads(
            subprocess.run(
                ["ip", "-j", "link", "show", phys_name],
                check=True,
                capture_output=True,
                text=True,
            ).stdout
        )[0]
        octets = link.get("permaddr", link["address"]).split(":")
        # 0x02 sets the locally administered bit, so the address cannot collide
        # with a vendor-assigned one; 0xFE masks off the multicast bit.
        octets[0] = f"{(int(octets[0], 16) | 0x02) & 0xFE:02x}"
        # Forcing the second octet guarantees the result differs from the
        # physical interface's, whatever its first octet became.
        octets[1] = "ff" if octets[1] != "ff" else "fe"
        return ":".join(octets)

    async def _cleanup_virtual_interface(self) -> None:
        """Remove virtual AP interface"""
        try:
            self._delete_virtual_interface()
        except subprocess.CalledProcessError as error:
            logger.error(f"Failed to remove virtual interface: {error}")

    async def start(self) -> None:
        """Start NetworkManagerWifi with signal handlers"""
        # Set up signal handlers
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, lambda s=sig: asyncio.create_task(self.handle_shutdown(s)))

        self._stop_leftover_hotspot()
        # A crash while the hotspot was up leaves the parent unmanaged, and that state dies with NetworkManager
        await self._manage_all_wifi_devices()
        # Create virtual AP interface if needed
        await self._create_virtual_interface(starting_hotspot=False)
        self._tasks.append(asyncio.get_event_loop().create_task(self._autoscan()))
        self._tasks.append(asyncio.get_event_loop().create_task(self.hotspot_watchdog()))

    def _stop_leftover_hotspot(self) -> None:
        """A crash skips cleanup, and the orphaned create_ap, hostapd and dnsmasq keep the AP address busy"""
        conf_prefix = f"/tmp/create_ap.{self._ap_interface}.conf."
        for pattern in (f"create_ap -n {self._ap_interface}", conf_prefix):
            if subprocess.run(["pkill", "-f", pattern], check=False).returncode == 0:
                logger.info(f"Stopped leftover processes matching '{pattern}'")
        for path in glob.glob(f"{conf_prefix}*"):
            shutil.rmtree(path, ignore_errors=True)

    async def _autoscan(self) -> None:

        while True:
            for name, device_path in (await self._wifi_devices()).items():
                if name == self._unmanaged_interface:
                    continue
                # A card can be unplugged or busy at any time, that should not stop scans on the others
                try:
                    device = NetworkDeviceWireless(device_path, self._bus)
                    if not await device.managed:
                        continue
                    if await device.last_scan > 10000:
                        await device.request_scan({})
                        logger.info(f"Requested WiFi scan on {name}")
                except Exception as e:
                    logger.warning(f"Failed to request WiFi scan on {name}: {e}")
            await asyncio.sleep(10)

    # pylint: disable=too-many-locals
    async def get_wifi_available(self, interface: Optional[str] = None) -> List[ScannedWifiNetwork]:
        wifi_device = await self._wifi_device(interface)
        if wifi_device is None:
            return []

        try:
            device = NetworkDeviceWireless(wifi_device.device_path, bus=self._bus)
            networks: List[ScannedWifiNetwork] = []

            ap_paths = await device.get_all_access_points()
            for ap_path in ap_paths:
                ap = AccessPoint(ap_path, self._bus)
                freq = await ap.frequency.get_async()
                ssid = (await ap.ssid.get_async()).decode("utf-8")

                # Get raw flag values
                wpa_flags = await ap.wpa_flags.get_async()
                rsn_flags = await ap.rsn_flags.get_async()
                flags = await ap.flags.get_async()

                security_flags = []

                # Check flag bits
                if flags & AccessPointCapabilities.PRIVACY:
                    security_flags.append("WEP")

                if wpa_flags:
                    if wpa_flags & WpaSecurityFlags.AUTH_PSK:
                        security_flags.append("WPA-PSK")
                    if wpa_flags & WpaSecurityFlags.BROADCAST_TKIP:
                        security_flags.append("TKIP")
                    if wpa_flags & WpaSecurityFlags.BROADCAST_CCMP:
                        security_flags.append("CCMP")

                if rsn_flags:
                    if rsn_flags & WpaSecurityFlags.AUTH_PSK:
                        security_flags.append("WPA2-PSK")
                    if rsn_flags & WpaSecurityFlags.BROADCAST_TKIP:
                        security_flags.append("TKIP")
                    if rsn_flags & WpaSecurityFlags.BROADCAST_CCMP:
                        security_flags.append("CCMP")

                flag_str = f"[{'-'.join(set(security_flags))}]" if security_flags else ""

                networks.append(
                    ScannedWifiNetwork(
                        ssid=ssid,
                        signal_strength=(await ap.strength.get_async()),
                        frequency=freq,
                        bssid=(await ap.hw_address.get_async()),
                        flags=flag_str,
                        signallevel=(await ap.strength.get_async()),
                    )
                )

            return networks

        except Exception as e:
            logger.error(f"Error getting available networks: {e}")
            return []

    async def try_connect_to_network(
        self,
        credentials: WifiCredentials,
        hidden: bool = False,
        interface: Optional[str] = None,
    ) -> None:
        # Check for existing connection
        assert self._nm is not None
        assert self._nm_settings is not None

        wifi_device = await self._wifi_device(interface)
        if wifi_device is None:
            raise RuntimeError("No wifi interface available.")
        interface_name = wifi_device.name
        device_path = wifi_device.device_path

        async def wait_for_connection(timeout: int = 30) -> bool:
            start_time = asyncio.get_event_loop().time()
            while asyncio.get_event_loop().time() - start_time < timeout:
                status = await self.status(interface_name)
                if status.state == "connected":
                    return True
                await asyncio.sleep(1)
            return False

        existing_connection = await self._find_existing_connection(credentials, interface_name)
        if existing_connection:
            logger.info(f"Using existing connection for {credentials.ssid} on {interface_name}")
            await self._nm.activate_connection(existing_connection, device_path, "/")

            # If hotspot was running, restart it
            if not await wait_for_connection():
                logger.error(f"Connection timeout for {credentials.ssid}")
                raise TimeoutError(f"Failed to connect to {credentials.ssid} within 30 seconds")

            if self._settings_manager.settings.hotspot_enabled and not await self.hotspot_is_running():
                await self.enable_hotspot()
            return

        # If no existing connection, create a new one
        connection: dict[str, dict[str, tuple[str, Any]]] = {
            "connection": {
                "type": ("s", "802-11-wireless"),
                "id": ("s", credentials.ssid),
                "interface-name": ("s", interface_name),
                "autoconnect": ("b", True),
            },
            "802-11-wireless": {
                "ssid": ("ay", credentials.ssid.encode()),
                "mode": ("s", "infrastructure"),
                "hidden": ("b", hidden),
            },
            "ipv6": {"method": ("s", "disabled")},
        }

        if credentials.password:
            connection["802-11-wireless-security"] = {
                "key-mgmt": ("s", "wpa-psk"),
                "psk": ("s", credentials.password),
            }
            connection["802-11-wireless"]["security"] = (
                "s",
                "802-11-wireless-security",
            )

        # Add and activate connection
        conn_path = await self._nm_settings.add_connection(connection)
        await self._nm.activate_connection(conn_path, device_path, "/")

        # If hotspot was running, restart it
        if not await wait_for_connection():
            logger.error(f"Connection timeout for {credentials.ssid}")
            await self.remove_network(credentials.ssid)
            raise TimeoutError(f"Failed to connect to {credentials.ssid} within 30 seconds")

        # Restarting a running hotspot recreates the AP interface and drops its clients
        if self._settings_manager.settings.hotspot_enabled and not await self.hotspot_is_running():
            await self.enable_hotspot()

    async def _find_existing_connection(self, credentials: WifiCredentials, interface_name: str) -> Optional[str]:
        """Find existing connection for given SSID, checking password if provided"""
        try:
            if not self._nm_settings:
                return None

            for conn_path in await self._nm_settings.connections:
                try:
                    settings = NetworkConnectionSettings(conn_path, self._bus)
                    profile = await settings.get_profile()

                    if not profile.wireless or not profile.wireless.ssid:
                        continue

                    if profile.wireless.ssid.decode("utf-8") != credentials.ssid:
                        continue

                    # If no password provided, we can use any existing connection, otherwise it has to match
                    if credentials.password and not (
                        profile.wireless_security and profile.wireless_security.psk == credentials.password
                    ):
                        logger.debug(f"Found connection for {credentials.ssid} but password doesn't match")
                        continue

                    logger.info(f"Found existing connection for {credentials.ssid}")
                    # NetworkManager refuses to activate a profile bound to another card, so move it to this one
                    if profile.connection.interface_name not in (None, interface_name):
                        logger.info(f"Moving connection for {credentials.ssid} to {interface_name}")
                        profile.connection.interface_name = interface_name
                        await settings.update_profile(profile, save_to_disk=True)
                    return str(conn_path)

                except Exception as e:
                    logger.error(f"Error checking connection {conn_path}: {e}")
                    continue

            return None

        except Exception as e:
            logger.error(f"Error finding existing connection: {e}")
            return None

    # pylint: disable=too-many-branches,too-many-statements
    async def enable_hotspot(self, save_settings: bool = True) -> bool:
        success = False
        started_process: Optional[subprocess.Popen[str]] = None
        try:
            # Scans on the parent card retune the single channel this radio shares with the AP
            await self._unmanage_hotspot_card()
            if not await self._create_virtual_interface():
                logger.error("Failed to create virtual interface for AP")
                return False
            # The AP interface may not have existed when the card was unmanaged above
            await self._set_interface_managed(self._ap_interface, False)

            credentials = self.hotspot_credentials()

            # Build create_ap command
            cmd = [
                "create_ap",
                "-n",  # self._ap_interface,  # Uncomment for routing internet (seemed to cause communication issues when starting hotspot)
                "uap0",  # Use physical interface for internet
                "--no-virt",  # Default for Pi's brcmfmac; other chips get an extra AP on uap0 that breaks wlan0
                "-g",
                "192.168.42.1",  # IPv4 Gateway for the Access Point
                "--redirect-to-localhost",  # Redirect all traffic to localhost, captive-portal style
                credentials.ssid,
                credentials.password,
            ]

            # Start create_ap process with pipe for output
            if self._create_ap_process:
                logger.info("create_ap process already running, cleaning up...")
                # Detach first so the old monitor does not manage the card we just unmanaged
                previous = self._create_ap_process
                self._create_ap_process = None
                previous.terminate()
                previous.wait()
                logger.info("Stopped existing create_ap process")
            # pylint: disable=consider-using-with
            self._create_ap_process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
                bufsize=1,
            )
            started_process = self._create_ap_process
            # pylint: enable=consider-using-with

            # Wait for "Done" or "ERROR" in output
            start_time = asyncio.get_event_loop().time()
            timeout = 30  # 30 second timeout
            assert self._create_ap_process is not None
            while True:
                if self._create_ap_process.stdout is not None:
                    line = self._create_ap_process.stdout.readline()
                    if not line and self._create_ap_process.poll() is not None:
                        break

                    line = line.strip()
                    if line:
                        logger.info(f"create_ap: {line}")
                        if "Done" in line or "AP-ENABLED" in line:
                            success = True
                            break
                        if "ERROR" in line:
                            logger.error(f"create_ap error: {line}")
                            raise CreateAPException(f"Failed to start create_ap: {line}")

                    # Check timeout
                    if asyncio.get_event_loop().time() - start_time > timeout:
                        logger.error("Timeout waiting for create_ap to start")
                        return success

                    # Give other tasks a chance to run
                    await asyncio.sleep(0.1)

            if not success:
                logger.error("Failed to start create_ap")
                return success

            logger.info(f"Successfully started create_ap with PID {self._create_ap_process.pid}")

            # Start background task to monitor output
            self._tasks.append(
                asyncio.get_event_loop().create_task(self._monitor_create_ap_output(self._create_ap_process))
            )

            if save_settings:
                self._settings_manager.settings.hotspot_enabled = True
                self._settings_manager.save()
            logger.info("Hotspot enabled")

        except CreateAPException:
            raise
        except Exception as e:
            logger.error(f"Error starting create_ap: {e}")
        finally:
            # Only the process this attempt started. A failed retry must not kill the AP already running.
            if not success and started_process is not None and started_process.poll() is None:
                if self._create_ap_process is started_process:
                    self._create_ap_process = None
                started_process.terminate()
                started_process.wait()
            if not success:
                await self._manage_hotspot_card()
        return success

    async def _monitor_create_ap_output(self, process: subprocess.Popen[str]) -> None:
        """Monitor create_ap process output non-blockingly using select"""
        try:
            while True:
                # Check if output is ready to be read
                if select.select([process.stdout], [], [], 0)[0]:
                    assert process.stdout is not None
                    if line := process.stdout.readline().strip():
                        logger.info(f"create_ap: {line}")

                if process.poll() is not None:
                    break

                await asyncio.sleep(0.1)
        except Exception as e:
            logger.error(f"Error monitoring create_ap output: {e}")
        finally:
            logger.info("create_ap process monitoring ended")
            if process == self._create_ap_process:
                self._create_ap_process = None
                await self._manage_hotspot_card()

    async def disable_hotspot(self, save_settings: bool = True) -> None:
        if self._create_ap_process:
            # Detach first so the monitor does not also manage the card
            process = self._create_ap_process
            self._create_ap_process = None
            process.terminate()
            process.wait()
            logger.info("Stopped create_ap process")

        # Cleanup virtual interface
        await self._cleanup_virtual_interface()
        await self._manage_hotspot_card()

        if save_settings:
            self._settings_manager.settings.hotspot_enabled = False
            self._settings_manager.save()

    async def hotspot_is_running(self) -> bool:
        return self._create_ap_process is not None and self._create_ap_process.poll() is None

    async def supports_hotspot(self) -> bool:
        return True

    async def status(self, interface: Optional[str] = None) -> WifiStatus:
        wifi_device = await self._wifi_device(interface)
        if wifi_device is None:
            return WifiStatus(state="unavailable")
        interface_name = wifi_device.name
        device_path = wifi_device.device_path

        device = NetworkDeviceWireless(device_path, self._bus)
        try:
            state = await device.state
        except DbusUnknownMethodError:
            raise InterfaceNotFound(interface_name) from None

        if state == DeviceState.ACTIVATED:
            try:
                ap = AccessPoint(await device.active_access_point, self._bus)
                ssid: bytes = await ap.ssid
                ip4_conf_path = await device.ip4_config

                status = {
                    "interface": interface_name,
                    "state": "connected",
                    "ssid": ssid.decode("utf-8"),
                    "wpa_state": "COMPLETED",
                    "key_mgmt": "WPA-PSK",
                }

                if ip4_conf_path and ip4_conf_path != "/":
                    ip4_conf = IPv4Config(ip4_conf_path, self._bus)
                    address_data = await ip4_conf.address_data
                    if address_data:
                        status["ip_address"] = address_data[0]["address"][1]

                return WifiStatus(**status)
            except Exception as e:
                logger.error(f"Error getting status: {e}")
                return WifiStatus(interface=interface_name, state="disconnected")
        return WifiStatus(interface=interface_name, state="disconnected")

    async def get_saved_wifi_network(self) -> List[SavedWifiNetwork]:
        if not self._nm_settings:
            return []

        saved_networks: List[SavedWifiNetwork] = []
        try:
            for conn_path in await self._nm_settings.connections:
                try:
                    settings = NetworkConnectionSettings(conn_path, self._bus)
                    profile = await settings.get_profile(fetch_secrets=False)

                    if not profile.wireless or not profile.wireless.ssid:
                        continue

                    ssid = profile.wireless.ssid.decode("utf-8")
                    saved_networks.append(
                        SavedWifiNetwork(
                            networkid=0,
                            ssid=ssid,
                            bssid=profile.wireless.bssid,
                            nm_id=conn_path,
                            nm_uuid=profile.connection.uuid,
                        )
                    )
                except Exception as e:
                    logger.error(f"Error processing connection {conn_path}: {e}")
                    continue
        except Exception as e:
            logger.error(f"Error getting saved networks: {e}")
            return []
        return saved_networks

    # Hotspot related methods remain the same as they use _settings_manager
    async def set_hotspot_credentials(self, credentials: WifiCredentials) -> None:
        self._settings_manager.settings.hotspot_ssid = credentials.ssid
        self._settings_manager.settings.hotspot_password = credentials.password
        self._settings_manager.save()
        await self.disable_hotspot(save_settings=False)
        await self.enable_hotspot()

    def hotspot_credentials(self) -> WifiCredentials:
        try:
            dev_id = device_id()
        except Exception:
            dev_id = "000000"
        hashed_id = hashlib.md5(dev_id.encode()).hexdigest()[:6]

        return WifiCredentials(
            ssid=self._settings_manager.settings.hotspot_ssid or f"BlueOS ({hashed_id})",
            password=self._settings_manager.settings.hotspot_password or "blueosap",
        )

    async def cleanup(self) -> None:
        """Clean up resources when shutting down."""
        logger.info("Starting NetworkManagerWifi cleanup")

        # Disable hotspot first to stop any running processes
        await self.disable_hotspot(save_settings=False)

        # Cancel all background tasks
        for task in self._tasks:
            if not task.done():
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, CancelledError):
                    pass
                except Exception as e:
                    logger.error(f"Error while cancelling task: {e}")
        self._tasks.clear()

        # Cleanup virtual interface
        await self._cleanup_virtual_interface()

        # Close bus connection
        if self._bus:
            self._bus.close()

        # cleanup create_ap
        if self._create_ap_process:
            self._create_ap_process.terminate()
            try:
                self._create_ap_process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._create_ap_process.kill()
                self._create_ap_process.wait()
            self._create_ap_process = None

        logger.info("NetworkManagerWifi cleanup completed")

    async def handle_shutdown(self, sig: signal.Signals) -> None:
        """Handle shutdown signals gracefully"""
        logger.info(f"Received shutdown signal {sig.name}")
        await self.cleanup()

    async def disconnect(self, interface: Optional[str] = None) -> None:
        """Disconnect from current wifi network."""
        assert self._nm is not None
        wifi_device = await self._wifi_device(interface)
        if wifi_device is None:
            logger.info("No wifi interface to disconnect")
            return
        try:
            # Get active connection
            assert self._bus is not None
            active_connection = await NetworkDeviceWireless(wifi_device.device_path, self._bus).active_connection
            if active_connection and active_connection != "/":
                # Deactivate the connection
                await self._nm.deactivate_connection(active_connection)
                logger.info("Successfully disconnected from network")
            else:
                logger.info("No active connection to disconnect from")
        except Exception as e:
            logger.error(f"Failed to disconnect: {e}")
            raise

    async def can_work(self) -> bool:
        try:
            NetworkManager(self._bus)
        except Exception as e:
            logger.info(f"NetworkManager not available: {e}")
            return False
        return True

    def disable_smart_hotspot(self) -> None:
        """Disable the smart hotspot feature."""
        self._settings_manager.settings.smart_hotspot_enabled = False
        self._settings_manager.save()
        logger.info("Smart hotspot disabled")

    def enable_smart_hotspot(self) -> None:
        """Enable the smart hotspot feature."""
        self._settings_manager.settings.smart_hotspot_enabled = True
        self._settings_manager.save()
        logger.info("Smart hotspot enabled")

    async def get_current_network(self) -> Optional[SavedWifiNetwork]:
        raise NotImplementedError

    def is_smart_hotspot_enabled(self) -> bool:
        return self._settings_manager.settings.smart_hotspot_enabled is True

    async def remove_network(self, _network_id: str) -> None:
        networks = await self.get_saved_wifi_network()
        network = next(filter(lambda net: net.ssid == _network_id, networks), None)
        if network is not None and network.nm_uuid is not None and self._nm_settings is not None:
            logger.info(f"Forgetting network {network}")
            await self._nm_settings.delete_connection_by_uuid(network.nm_uuid)

    async def _is_any_interface_connected(self) -> bool:
        for name in await self.get_interfaces():
            # The card may be unplugged between listing and querying it
            try:
                if (await self.status(name)).state == "connected":
                    return True
            except Exception as e:
                logger.warning(f"Failed to get status of {name}: {e}")
        return False

    async def hotspot_watchdog(self) -> None:
        """
        This takes care of the smart-hotspot feature. It will enable the hotspot if we stay disconnected for longer than 30 seconds
        """
        if self._settings_manager.settings.hotspot_enabled in [True, None]:
            await asyncio.sleep(5)
            await self.enable_hotspot()
        while True:
            await asyncio.sleep(30)
            # NetworkManager drops the unmanaged flag when it restarts
            if await self.hotspot_is_running():
                await self._unmanage_hotspot_card()
            if not self._settings_manager.settings.smart_hotspot_enabled:
                continue

            if await self._is_any_interface_connected():
                continue

            if not await self.hotspot_is_running():
                logger.info("No network connection detected, enabling hotspot")
                await self.enable_hotspot()
