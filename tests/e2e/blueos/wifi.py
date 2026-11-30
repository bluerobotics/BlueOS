import urllib.parse
from typing import Any, TypedDict

from blueos.http import request
from utils.retry import wait_until


# Mirrors core/services/wifi/typedefs.py
class WifiStatus(TypedDict):
    bssid: str | None
    freq: str | None
    ssid: str | None
    id: str | None
    mode: str | None
    wifi_generation: str | None
    pairwise_cipher: str | None
    group_cipher: str | None
    key_mgmt: str | None
    wpa_state: str | None
    ip_address: str | None
    p2p_device_address: str | None
    address: str | None
    uuid: str | None
    ieee80211ac: str | None
    state: str | None
    disabled: str | None


class ScannedWifiNetwork(TypedDict):
    ssid: str | None
    bssid: str
    flags: str
    frequency: int
    signallevel: int


class SavedWifiNetwork(TypedDict):
    networkid: int
    ssid: str
    bssid: str | None
    flags: str | None
    nm_id: str | None
    nm_uuid: str | None


class WifiCredentials(TypedDict):
    ssid: str
    password: str


class Wifi:
    def __init__(self, base_url: str) -> None:
        self.url = f"{base_url}/wifi-manager/v1.0"

    def wait_ready(self, timeout: float = 300) -> None:
        wait_until(self.status, timeout, errors=(OSError, RuntimeError), description="wifi-manager")

    def scan(self) -> list[ScannedWifiNetwork]:
        result: list[ScannedWifiNetwork] = self._request("GET", "/scan")
        return result

    def status(self) -> WifiStatus:
        result: WifiStatus = self._request("GET", "/status")
        return result

    def wait_scanned(self, ssid: str, timeout: float = 60) -> None:
        def scanned() -> None:
            assert ssid in [network["ssid"] for network in self.scan()]

        wait_until(scanned, timeout, errors=(AssertionError, RuntimeError), description=f"BlueOS scanning {ssid}")

    def connect(self, ssid: str, password: str, hidden: bool = False) -> None:
        """An empty password uses the saved one"""
        self._request("POST", f"/connect?hidden={str(hidden).lower()}", {"ssid": ssid, "password": password})

    def disconnect(self) -> None:
        self._request("GET", "/disconnect")

    def saved(self) -> list[SavedWifiNetwork]:
        result: list[SavedWifiNetwork] = self._request("GET", "/saved")
        return result

    def hotspot_enabled(self) -> bool:
        return bool(self._request("GET", "/hotspot"))

    def enable_hotspot(self) -> bool:
        return bool(self._request("POST", "/hotspot?enable=true"))

    def disable_hotspot(self) -> None:
        self._request("POST", "/hotspot?enable=false")

    def hotspot_credentials(self) -> WifiCredentials:
        result: WifiCredentials = self._request("GET", "/hotspot_credentials")
        return result

    def set_hotspot_credentials(self, ssid: str, password: str) -> None:
        self._request("POST", "/hotspot_credentials", {"ssid": ssid, "password": password})

    def smart_hotspot_enabled(self) -> bool:
        return bool(self._request("GET", "/smart_hotspot"))

    def set_smart_hotspot(self, enable: bool) -> None:
        self._request("POST", f"/smart_hotspot?enable={str(enable).lower()}")

    def remove(self, ssid: str) -> None:
        self._request("POST", f"/remove?{urllib.parse.urlencode({'ssid': ssid})}")

    def _request(self, method: str, path: str, body: dict[str, str] | None = None) -> Any:
        return request(method, f"{self.url}{path}", body)
