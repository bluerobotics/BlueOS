import urllib.parse
from typing import TypedDict

from blueos.http import request


# Mirrors core/services/ardupilot_manager/typedefs.py
class FlightController(TypedDict):
    name: str
    manufacturer: str | None
    platform: str
    path: str | None
    flags: list[str]


class Serial(TypedDict):
    port: str
    endpoint: str


class FirmwareInfo(TypedDict):
    version: str
    type: str


class ArdupilotManager:
    def __init__(self, base_url: str) -> None:
        self.url = f"{base_url}/ardupilot-manager/v1.0"

    def board(self) -> FlightController:
        board: FlightController = request("GET", f"{self.url}/board")
        return board

    def available_boards(self) -> list[FlightController]:
        boards: list[FlightController] = request("GET", f"{self.url}/available_boards")
        return boards

    def firmware_info(self) -> FirmwareInfo:
        info: FirmwareInfo = request("GET", f"{self.url}/firmware_info")
        return info

    def install_firmware_from_url(self, url: str) -> None:
        request("POST", f"{self.url}/install_firmware_from_url?url={urllib.parse.quote(url, safe='')}")

    def restart(self) -> None:
        request("POST", f"{self.url}/restart")

    def serials(self) -> list[Serial]:
        serials: list[Serial] = request("GET", f"{self.url}/serials")
        return serials

    def set_serials(self, serials: list[Serial]) -> None:
        request("PUT", f"{self.url}/serials", serials)
