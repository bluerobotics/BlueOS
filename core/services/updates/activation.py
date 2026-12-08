"""Switching the host to another generation, and fetching published closures.

Both go through the commands `nixos-rebuild` uses, so the rollback pre-switch
check arms itself as it does for a manual deploy. Everything here runs as root:
the system profile is root's to move, and the switch restarts system units.
"""

import shlex
import time
from dataclasses import dataclass
from enum import Enum
from typing import Optional

from generations import SWITCH_LOG, SYSTEM_PROFILE
from host_commands import STORE_PATH, HostError, run_script, tool

# A switch that hangs must not hold the machine hostage.
SWITCH_TIMEOUT = "15min"

REALISE_TIMEOUT_SECONDS = 30 * 60


class ActivationMode(str, Enum):
    """`switch` activates now; `boot` installs the generation for the next boot."""

    SWITCH = "switch"
    BOOT = "boot"


class Selection(str, Enum):
    """Which profile link the switch starts from."""

    # A generation link that already exists, reused rather than duplicated.
    GENERATION = "generation"
    # A store path with no generation link yet, which gains one.
    STORE = "store"


@dataclass(frozen=True)
class Activation:
    toplevel: str
    reboot_required: bool
    log: str


def switch_command(toplevel: str, mode: ActivationMode, unit: str) -> str:
    """The `systemd-run` line that activates a generation.

    `--no-block` keeps the switch out of this process's cgroup and stops this
    process from waiting on it, which is what lets the switch restart the service
    that started it. Output goes to a file rather than `--pipe`: `--pipe` hands
    the unit's streams to the caller, so the caller dying would take the switch
    with it.
    """
    properties = [
        "--description=BlueOS update activation",
        f"--property=TimeoutStartSec={SWITCH_TIMEOUT}",
        # Exit 100 means the generation is installed and needs a reboot, which is
        # a completed update rather than a failure.
        "--property=SuccessExitStatus=100",
        # Truncates rather than appends, so the log always describes the
        # activation the status endpoint currently reports.
        f"--property=StandardOutput=file:{SWITCH_LOG}",
        f"--property=StandardError=file:{SWITCH_LOG}",
        # A transient unit starts with systemd's own PATH, which lacks coreutils,
        # and the rollback pre-switch check runs readlink before anything else.
        f"--setenv=PATH={STORE_PATH}",
    ]
    arguments = [
        "--quiet",
        "--no-block",
        "--collect",
        "--service-type=oneshot",
        # The switch restarts system units, so it must not be scoped to a caller's session.
        "--system",
        *properties,
        f"--unit={unit}",
    ]
    return f"{tool('systemd-run', *arguments)} {shlex.quote(toplevel)}/bin/switch-to-configuration {mode.value}"


async def is_system_closure(toplevel: str) -> bool:
    """Whether a realised store path is a NixOS system rather than an arbitrary closure."""
    result = await run_script('test -e "$1/init" && test -e "$1/bin/switch-to-configuration"', toplevel)
    return result.ok


async def set_profile(toplevel: str, selection: Selection, number: Optional[int] = None) -> None:
    """Point the system profile at `toplevel`.

    `nix-env --set` appends a generation whenever the store path differs from the
    profile's current target, so pointing the profile at a build that is already
    there would duplicate it. Going back to an installed version is the common
    case for a vehicle, so that switches the existing link instead.
    """
    if selection is Selection.GENERATION:
        if number is None:
            raise HostError("selecting a generation needs its number")
        command = tool("nix-env", "--profile", SYSTEM_PROFILE, "--switch-generation", str(number))
    else:
        command = tool("nix-env", "--profile", SYSTEM_PROFILE, "--set", toplevel)

    result = await run_script(command, root=True)
    if not result.ok:
        raise HostError(f"nix-env could not point the system profile at {toplevel}: {result.error_detail}")


async def activate(
    toplevel: str,
    selection: Selection,
    mode: ActivationMode,
    reboot_required: bool,
    number: Optional[int] = None,
) -> Activation:
    """Point the profile at a generation and start activating it.

    The order is the one nixos-rebuild uses: set the profile, then let the
    generation activate itself. The rollback check compares the incoming toplevel
    against the *running* system rather than the profile, so it still arms despite
    the profile having already moved.
    """
    await set_profile(toplevel, selection, number)

    unit = f"blueos-activate-{time.time_ns()}"
    result = await run_script(switch_command(toplevel, mode, unit), root=True)
    if not result.ok:
        raise HostError(f"the activation could not be started: {result.error_detail}")

    # `boot` only installs the generation, so nothing takes effect until the
    # machine reboots, whatever the incoming kernel looks like.
    return Activation(
        toplevel=toplevel,
        reboot_required=mode is ActivationMode.BOOT or reboot_required,
        log=SWITCH_LOG,
    )


async def realise(toplevel: str) -> None:
    """Substitute a closure from the binary cache: no Nix evaluation, just the store path."""
    result = await run_script(tool("nix-store", "--realise", toplevel), root=True, timeout=REALISE_TIMEOUT_SECONDS)
    if not result.ok:
        raise HostError(f"{toplevel} is not available from the binary cache: {result.error_detail}")


async def delete_generation(number: int) -> None:
    """Drop a generation from the profile, which also deletes its store path.

    `nix-env` is the only writer of the profile, so going through it keeps the
    numbering and the `system` link consistent.
    """
    command = tool("nix-env", "--profile", SYSTEM_PROFILE, "--delete-generations", str(number))
    result = await run_script(command, root=True)
    if not result.ok:
        raise HostError(f"nix-env could not delete generation {number}: {result.error_detail}")
