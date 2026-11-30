import asyncio
import hashlib
import json
import select
import signal
import subprocess
from concurrent.futures import CancelledError
from typing import Any, Dict, List, Optional

import sdbus
from commonwealth.utils.general import device_id
from loguru import logger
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
from typedefs import SavedWifiNetwork, ScannedWifiNetwork, WifiCredentials, WifiStatus
from wifi_handlers.AbstractWifiHandler import AbstractWifiManager
from wifi_handlers.information_elements import (
    AccessPointIdentity,
    parse_information_elements,
)

WPA_SUPPLICANT_SERVICE = "fi.w1.wpa_supplicant1"
WPA_SUPPLICANT_PATH = "/fi/w1/wpa_supplicant1"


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
        self._device_path: Optional[str] = None
        self._create_ap_process: Optional[subprocess.Popen[str]] = None
        self._ap_interface = "uap0"
        self._warned_about_wpa_supplicant = False
        self._tasks: List[asyncio.Task[Any]] = []
        self._nm = NetworkManager(self._bus)
        self._nm_settings = NetworkManagerSettings(self._bus)
        logger.info("NetworkManagerWifi initialized")

    async def _create_virtual_interface(self) -> bool:
        """Create virtual AP interface using iw"""
        try:
            # Check if interface already exists
            existing = subprocess.run(["ip", "link", "show", self._ap_interface], capture_output=True, check=False)
            if existing.returncode == 0:
                logger.info(f"Interface {self._ap_interface} already exists")
                return True

            # Get physical interface name
            assert self._device_path is not None
            device = NetworkDeviceWireless(self._device_path, self._bus)
            phys_name = await device.interface

            # Create virtual interface
            subprocess.run(["iw", "dev", phys_name, "interface", "add", self._ap_interface, "type", "__ap"], check=True)
            logger.info(f"Created virtual AP interface {self._ap_interface}")

            # The kernel copies the physical interface's current address onto the
            # new one. While connected that is a temporary address NetworkManager
            # generated, so restoring the permanent one after a disconnect fails
            # with ENOTUNIQ. Move the AP to an address of its own first.
            try:
                address = self._ap_interface_address(phys_name)
            except Exception as e:
                logger.error(f"Could not derive an address for {self._ap_interface}: {e}")
                return False
            subprocess.run(["ip", "link", "set", self._ap_interface, "address", address], check=True)

            # Set interface up
            subprocess.run(["ip", "link", "set", self._ap_interface, "up"], check=True)

            # Disable power save on both interfaces
            subprocess.run(["iw", phys_name, "set", "power_save", "off"], check=True)
            subprocess.run(["iw", self._ap_interface, "set", "power_save", "off"], check=True)

            return True

        except subprocess.CalledProcessError as e:
            logger.error(f"Failed to create virtual interface: {e}")
            return False

    @staticmethod
    def _ap_interface_address(phys_name: str) -> str:
        """A locally administered address for the AP interface.

        Derived from the physical interface's permanent address, which does not
        change when NetworkManager puts a temporary address on it.
        """
        link = json.loads(
            subprocess.run(["ip", "-j", "link", "show", phys_name], check=True, capture_output=True, text=True).stdout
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
            # Check if interface exists
            existing = subprocess.run(["ip", "link", "show", self._ap_interface], capture_output=True, check=True)

            if existing.returncode != 0:
                return

            # Remove interface
            subprocess.run(["iw", "dev", self._ap_interface, "del"], check=True)
            logger.info(f"Removed virtual AP interface {self._ap_interface}")

        except subprocess.CalledProcessError as e:
            logger.error(f"Failed to remove virtual interface: {e}")

    async def start(self) -> None:
        """Start NetworkManagerWifi with signal handlers"""
        # Set up signal handlers
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, lambda s=sig: asyncio.create_task(self.handle_shutdown(s)))

        # Find WiFi device
        assert self._nm is not None
        devices = await self._nm.get_devices()
        for device_path in devices:
            device = NetworkDeviceWireless(device_path, self._bus)
            if await device.device_type == DeviceType.WIFI:
                self._device_path = device_path
                break

        # Create virtual AP interface if needed
        await self._create_virtual_interface()
        self._tasks.append(asyncio.get_event_loop().create_task(self._autoscan()))
        self._tasks.append(asyncio.get_event_loop().create_task(self.hotspot_watchdog()))

    async def _autoscan(self) -> None:

        while True:
            assert self._device_path is not None
            device = NetworkDeviceWireless(self._device_path, self._bus)
            if await device.last_scan > 10000:
                await device.request_scan({})
                logger.info("Requested WiFi scan")
            await asyncio.sleep(10)

    async def _wpa_supplicant_property(self, path: str, interface: str, name: str) -> Any:
        message = self._bus.new_property_get_message(WPA_SUPPLICANT_SERVICE, path, interface, name)
        return (await self._bus.call_async(message)).get_contents()[1]

    async def _access_point_identities(self) -> Dict[str, AccessPointIdentity]:
        """Identity advertised on the raw information elements, indexed by BSSID.

        NetworkManager trims the scan results down to what it needs, leaving a cloaked network
        with nothing but its BSSID, while wpa_supplicant keeps the raw elements of every BSS.
        """
        identities: Dict[str, AccessPointIdentity] = {}
        bss_interface = f"{WPA_SUPPLICANT_SERVICE}.BSS"

        try:
            interfaces = await self._wpa_supplicant_property(WPA_SUPPLICANT_PATH, WPA_SUPPLICANT_SERVICE, "Interfaces")
        except Exception as error:
            # NetworkManager may be driving the radio without wpa_supplicant on the bus, and
            # that is not going to change while we run, so complain a single time
            if not self._warned_about_wpa_supplicant:
                self._warned_about_wpa_supplicant = True
                logger.warning(f"No identity for the cloaked networks, wpa_supplicant is unreachable: {error}")
            return identities
        self._warned_about_wpa_supplicant = False

        for interface_path in interfaces:
            try:
                bss_paths = await self._wpa_supplicant_property(
                    interface_path, f"{WPA_SUPPLICANT_SERVICE}.Interface", "BSSs"
                )
            except Exception as error:
                logger.debug(f"Unable to list the BSSs of {interface_path}: {error}")
                continue

            for bss_path in bss_paths:
                try:
                    bssid = await self._wpa_supplicant_property(bss_path, bss_interface, "BSSID")
                    information_elements = await self._wpa_supplicant_property(bss_path, bss_interface, "IEs")
                except Exception as error:
                    logger.debug(f"Unable to read BSS {bss_path}: {error}")
                    continue
                address = ":".join(f"{octet:02X}" for octet in bssid)
                identities[address] = parse_information_elements(bytes(information_elements))

        return identities

    # pylint: disable=too-many-locals
    async def get_wifi_available(self) -> List[ScannedWifiNetwork]:
        if not self._device_path or not self._nm:
            return []

        try:
            device = NetworkDeviceWireless(self._device_path, bus=self._bus)
            networks: List[ScannedWifiNetwork] = []
            identities = await self._access_point_identities()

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

                bssid = await ap.hw_address.get_async()
                # A network without a known BSS has no identity at all, which is not the same
                # as one that advertises no name and no Wi-Fi Direct group
                identity = identities.get(bssid.upper())

                networks.append(
                    ScannedWifiNetwork(
                        ssid=ssid,
                        frequency=freq,
                        bssid=bssid,
                        flags=flag_str,
                        signallevel=(await ap.strength.get_async()),
                        **(identity.model_dump() if identity else {}),
                    )
                )

            return networks

        except Exception as e:
            logger.error(f"Error getting available networks: {e}")
            return []

    async def try_connect_to_network(self, credentials: WifiCredentials, hidden: bool = False) -> None:
        # Check for existing connection
        assert self._nm is not None
        assert self._nm_settings is not None

        async def wait_for_connection(timeout: int = 30) -> bool:
            start_time = asyncio.get_event_loop().time()
            while asyncio.get_event_loop().time() - start_time < timeout:
                status = await self.status()
                if status.state == "connected":
                    return True
                await asyncio.sleep(1)
            return False

        existing_connection = await self._find_existing_connection(credentials)
        if existing_connection:
            logger.info(f"Using existing connection for {credentials.ssid}")
            assert self._device_path is not None
            await self._nm.activate_connection(existing_connection, self._device_path, "/")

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
                "interface-name": ("s", "wlan0"),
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
            connection["802-11-wireless-security"] = {"key-mgmt": ("s", "wpa-psk"), "psk": ("s", credentials.password)}
            connection["802-11-wireless"]["security"] = ("s", "802-11-wireless-security")

        # Add and activate connection
        conn_path = await self._nm_settings.add_connection(connection)
        assert self._device_path is not None
        await self._nm.activate_connection(conn_path, self._device_path, "/")

        # If hotspot was running, restart it
        if not await wait_for_connection():
            logger.error(f"Connection timeout for {credentials.ssid}")
            await self.remove_network(credentials.ssid)
            raise TimeoutError(f"Failed to connect to {credentials.ssid} within 30 seconds")

        if self._settings_manager.settings.hotspot_enabled:
            await self.enable_hotspot()

    async def _find_existing_connection(self, credentials: WifiCredentials) -> Optional[str]:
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

                    # If no password provided, we can use any existing connection
                    if not credentials.password:
                        logger.info(f"Found existing connection for {credentials.ssid} (no password check)")
                        return str(conn_path)

                    # If password provided, check if it matches
                    if profile.wireless_security and profile.wireless_security.psk == credentials.password:
                        logger.info(f"Found existing connection for {credentials.ssid} with matching password")
                        return str(conn_path)

                    logger.debug(f"Found connection for {credentials.ssid} but password doesn't match")

                except Exception as e:
                    logger.error(f"Error checking connection {conn_path}: {e}")
                    continue

            return None

        except Exception as e:
            logger.error(f"Error finding existing connection: {e}")
            return None

    # pylint: disable=too-many-branches
    async def enable_hotspot(self, save_settings: bool = True) -> bool:
        if not await self._create_virtual_interface():
            logger.error("Failed to create virtual interface for AP")
            return False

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
        try:
            if self._create_ap_process:
                logger.info("create_ap process already running, cleaning up...")
                self._create_ap_process.terminate()
                self._create_ap_process.wait()
                logger.info("Stopped existing create_ap process")
            # pylint: disable=consider-using-with
            self._create_ap_process = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, bufsize=1
            )
            # pylint: enable=consider-using-with

            # Wait for "Done" or "ERROR" in output
            success = False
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

        except CreateAPException as e:
            raise e
        except Exception as e:
            logger.error(f"Error starting create_ap: {e}")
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

    async def disable_hotspot(self, save_settings: bool = True) -> None:
        if self._create_ap_process:
            self._create_ap_process.terminate()
            self._create_ap_process.wait()
            self._create_ap_process = None
            logger.info("Stopped create_ap process")

        # Cleanup virtual interface
        await self._cleanup_virtual_interface()

        if save_settings:
            self._settings_manager.settings.hotspot_enabled = False
            self._settings_manager.save()

    async def hotspot_is_running(self) -> bool:
        return self._create_ap_process is not None and self._create_ap_process.poll() is None

    async def supports_hotspot(self) -> bool:
        return True

    async def status(self) -> WifiStatus:
        if not self._device_path:
            return WifiStatus(state="unavailable")

        device = NetworkDeviceWireless(self._device_path, self._bus)
        state = await device.state

        if state == DeviceState.ACTIVATED:
            try:
                ap = AccessPoint(await device.active_access_point, self._bus)
                ssid: bytes = await ap.ssid
                ip4_conf_path = await device.ip4_config

                status = {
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
                return WifiStatus(state="disconnected")
        return WifiStatus(state="disconnected")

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

    async def disconnect(self) -> None:
        """Disconnect from current wifi network."""
        assert self._nm is not None
        try:
            # Get active connection
            assert self._device_path is not None
            assert self._bus is not None
            active_connection = await NetworkDeviceWireless(self._device_path, self._bus).active_connection
            if active_connection:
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

    async def hotspot_watchdog(self) -> None:
        """
        This takes care of the smart-hotspot feature. It will enable the hotspot if we stay disconnected for longer than 30 seconds
        """
        if self._settings_manager.settings.hotspot_enabled in [True, None]:
            await asyncio.sleep(5)
            await self.enable_hotspot()
        while True:
            await asyncio.sleep(30)
            if not self._settings_manager.settings.smart_hotspot_enabled:
                continue

            state = await self.status()
            if state.state == "connected":
                continue

            if not await self.hotspot_is_running():
                logger.info("No network connection detected, enabling hotspot")
                await self.enable_hotspot()
