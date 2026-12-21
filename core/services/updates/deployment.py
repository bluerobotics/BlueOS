"""What kind of update this vehicle can take.

Three deployments run this service: native, where the services run on the NixOS
host itself; a guest, where BlueOS is a container on a NixOS host; and a
Raspbian card, where BlueOS is a container and the host is not NixOS. Only the
first two have generations, and only the last two have a BlueOS image to choose.

The NixOS question is asked of the host rather than of this process, because a
container cannot see the host's /nix while commander reaches it the same way
from all three. Whether the local filesystem has a profile is what tells native
apart from the two container deployments.
"""

import os
from dataclasses import dataclass
from typing import Final

import host_commands
from loguru import logger

SYSTEM_PROFILE: Final = "/nix/var/nix/profiles/system"

# The frontend asks this before it renders, so a host that does not answer
# quickly has to be treated as one without generations rather than stall startup.
PROBE_TIMEOUT_SECONDS: Final = 5.0


@dataclass(frozen=True)
class Deployment:
    generations: bool
    images: bool


async def detect() -> Deployment:
    if os.path.exists(SYSTEM_PROFILE):
        return Deployment(generations=True, images=False)

    try:
        result = await host_commands.run_script(f"test -e {SYSTEM_PROFILE}", timeout=PROBE_TIMEOUT_SECONDS)
        return Deployment(generations=result.ok, images=True)
    except host_commands.HostError as error:
        logger.debug(f"cannot tell whether the host keeps generations: {error}")
        return Deployment(generations=False, images=True)
