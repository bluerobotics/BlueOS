import contextlib
import time
from typing import TypedDict

from blueos.ardupilot import ArdupilotManager
from blueos.cable_guy import CableGuy
from blueos.helper import Helper
from blueos.http import request
from blueos.mavlink import Mavlink2Rest
from blueos.wifi import Wifi
from utils.retry import wait_until


# Mirrors core/services/versionchooser/utils/chooser.py
class LocalVersion(TypedDict):
    repository: str
    tag: str
    last_modified: str
    sha: str
    parent_sha: str | None


# Mirrors TagMetadata in core/services/versionchooser/utils/dockerhub.py
class RemoteVersion(TypedDict):
    repository: str
    image: str
    tag: str
    last_modified: str
    sha: str | None
    digest: str


class AvailableVersions(TypedDict):
    local: list[LocalVersion]
    remote: list[RemoteVersion]
    error: str | None


class BlueOS:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url
        self.ardupilot = ArdupilotManager(base_url)
        self.cable_guy = CableGuy(base_url)
        self.helper = Helper(base_url)
        self.mavlink = Mavlink2Rest(base_url)
        self.wifi = Wifi(base_url)

    def wait_ready(self, timeout: float = 600) -> None:
        wait_until(self.version, timeout, errors=(OSError, RuntimeError), description=f"BlueOS at {self.base_url}")

    def version(self) -> dict[str, str]:
        version: dict[str, str] = request("GET", f"{self.base_url}/version-chooser/v1.0/version/current")
        return version

    def available_versions(self, repository: str) -> AvailableVersions:
        versions: AvailableVersions = request(
            "GET", f"{self.base_url}/version-chooser/v1.0/version/available/{repository}"
        )
        return versions

    def restart(self) -> None:
        """Restarts the core like the UI does, returns once it is back"""
        # version-chooser kills the core it runs in, so the answer may never arrive
        with contextlib.suppress(OSError):
            request("POST", f"{self.base_url}/version-chooser/v1.0/version/restart")

        def stopped() -> None:
            with contextlib.suppress(OSError, RuntimeError):
                self.version()
                raise AssertionError("BlueOS is still running")

        wait_until(stopped, 60, interval=0.5, errors=(AssertionError,), description="BlueOS stopping")
        self.wait_ready()

    def restart_firmware(self, timeout: float = 240) -> None:
        """Restarts the autopilot through ardupilot_manager, returns once the new firmware sends messages"""
        started = time.monotonic()
        uptime = self.mavlink.message("SYSTEM_TIME")["time_boot_ms"]
        self.ardupilot.restart()

        # mavlink2rest keeps the last message of the old firmware until the new one sends its own, with a lower uptime
        # shortcut: this misses a restart of a firmware younger than the first message of the new one, use a boot id then
        def restarted() -> None:
            nonlocal uptime
            now = self.mavlink.message("SYSTEM_TIME")["time_boot_ms"]
            uptime, before = max(uptime, now), uptime
            assert now < before, "the firmware did not restart"

        wait_until(
            restarted,
            max(timeout - (time.monotonic() - started), 1),
            interval=0.5,
            errors=(AssertionError, OSError, RuntimeError),
            description="the firmware",
        )
