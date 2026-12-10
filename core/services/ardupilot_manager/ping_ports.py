import asyncio
import os
from pathlib import Path
from typing import List, Optional

import aiohttp
from config import SERVICE_NAME
from loguru import logger
from typedefs import FlightController

# The ping service port, as in core/tools/nginx/nginx.conf
PING_IGNORED_PORTS_URL = "http://127.0.0.1:9110/v1.0/ignored_ports"
# The bootloader patterns of ardupilot_fw_uploader.py, and the name of the old PX4 bootloader. A bootloader never
# has a sonar.
BOOTLOADER_PORTS = [
    "/dev/serial/by-id/usb-*-BL_*",
    "/dev/serial/by-id/usb-*_BL_*",
    "/dev/serial/by-id/usb-*BOOTLOADER*",
]


def by_id_path(device: str) -> Optional[str]:
    """The /dev/serial/by-id link of a device, which stays the same after a replug, unlike /dev/ttyACMn"""
    real = os.path.realpath(device)
    return next(
        (str(link) for link in sorted(Path("/dev/serial/by-id").glob("*")) if os.path.realpath(link) == real), None
    )


def autopilot_ports(board: Optional[FlightController]) -> List[str]:
    """Ports that ardupilot-manager uses and so a Ping cannot use. The UARTs of a Linux board are not here: a Ping
    can use one when its SERIALn_PROTOCOL is None, and ArduPilot can own the Ping with protocol 9."""
    ports = list(BOOTLOADER_PORTS)
    if board is not None and board.path and (link := by_id_path(board.path)):
        ports.append(link)
    return ports


async def sync_ping_ignored_ports(ports: List[str]) -> None:
    """Make the ports owned by ardupilot-manager in the ping service the given ones, and leave the others alone"""
    try:
        # 2 s for the GET and the POST together, as the autopilot start waits for this with the lifecycle lock held
        async with asyncio.timeout(2), aiohttp.ClientSession() as session:
            async with session.get(PING_IGNORED_PORTS_URL) as response:
                response.raise_for_status()
                current = await response.json()
            others = [entry for entry in current if entry["owner"] != SERVICE_NAME]
            taken = {entry["path"] for entry in others}
            own = [{"path": port, "owner": SERVICE_NAME} for port in ports if port not in taken]
            if {entry["path"] for entry in current if entry["owner"] == SERVICE_NAME} == {
                entry["path"] for entry in own
            }:
                return
            async with session.post(PING_IGNORED_PORTS_URL, json=others + own) as response:
                response.raise_for_status()
    # An answer in another shape must not stop an autopilot start or a firmware install
    except (aiohttp.ClientError, asyncio.TimeoutError, KeyError, TypeError, ValueError) as error:
        logger.warning(f"Could not update the ports ignored by the ping service: {error}")
