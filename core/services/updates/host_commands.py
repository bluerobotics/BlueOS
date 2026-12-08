"""Running commands on the BlueOS host.

The update service has to act as root on the host: NixOS generations only exist
there, so the profile, the boot files and systemd are all the host's. Commander
is what reaches it, and every command here goes through its `/command/host`
endpoint.

Commander opens an SSH session as an ordinary user, so nothing it runs is
privileged by default and the PATH is whatever a login shell got. Both are
settled here rather than in each caller: every command runs under `sh` with the
system's own bin directories in front, and the ones that write to the profile or
talk to systemd additionally go through sudo.
"""

import ast
import os
import shlex
from dataclasses import dataclass

import aiohttp
from loguru import logger

# Where a NixOS system keeps its tools, and the setuid wrappers that include
# sudo. Prepended rather than replacing PATH so the session's own entries survive.
SYSTEM_PATH = "/run/wrappers/bin:/run/current-system/sw/bin"
STORE_PATH = "/run/current-system/sw/bin"
SHELL = "/bin/sh"
# Named by path because commander's SSH session does not necessarily have the
# wrappers directory on its PATH.
SUDO = "/run/wrappers/bin/sudo"

COMMANDER_URL = os.environ.get("BLUEOS_COMMANDER_URL", "http://127.0.0.1/commander")
COMMAND_TIMEOUT_SECONDS = 60.0


class HostError(Exception):
    """The host could not run a command, or it ran and failed."""


@dataclass(frozen=True)
class CommandResult:
    stdout: str
    stderr: str
    returncode: int

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    @property
    def error_detail(self) -> str:
        """What a failed command said, or a placeholder when it said nothing."""
        return self.stderr.strip() or self.stdout.strip() or "no output"


def decode(raw: str) -> str:
    """Undo the `repr` commander wraps a stream in."""
    try:
        text = ast.literal_eval(raw)
    except (ValueError, SyntaxError):
        return raw
    return text if isinstance(text, str) else raw


def tool(name: str, *arguments: str) -> str:
    """A NixOS tool by absolute path, quoted for use inside a script."""
    return " ".join(shlex.quote(part) for part in [f"{STORE_PATH}/{name}", *arguments])


def script(body: str, *arguments: str, root: bool = False) -> str:
    """`body` as a command line with the system PATH, `arguments` as $1..$n.

    Interpolation rather than environment so a caller never has to think about
    quoting, and so the command reads the same in a log as it does on the host.
    """
    prelude = f'export PATH={SYSTEM_PATH}:"$PATH"\n'
    invocation = [SHELL, "-c", shlex.quote(prelude + body), "sh"]
    invocation += [shlex.quote(argument) for argument in arguments]
    return " ".join([SUDO, *invocation]) if root else " ".join(invocation)


def _describe(body: object) -> str:
    if isinstance(body, dict):
        return str(body.get("detail") or body.get("message") or body)
    return str(body)


def _result(status_code: int, body: object) -> CommandResult:
    if status_code != 200:
        raise HostError(f"commander refused the command ({status_code}): {_describe(body)}")
    if not isinstance(body, dict):
        raise HostError("commander answered with something other than a command result")

    stdout = body.get("stdout", "")
    stderr = body.get("stderr", "")
    returncode = body.get("return_code", 0)
    return CommandResult(
        stdout=decode(stdout if isinstance(stdout, str) else ""),
        stderr=decode(stderr if isinstance(stderr, str) else ""),
        returncode=returncode if isinstance(returncode, int) else 0,
    )


async def run(command: str, timeout: float = COMMAND_TIMEOUT_SECONDS) -> CommandResult:
    url = f"{COMMANDER_URL}/v1.0/command/host"
    logger.debug(f"host: {command}")

    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as session:
            async with session.post(
                url, params={"command": command, "i_know_what_i_am_doing": "true"}
            ) as response:
                return _result(response.status, await response.json(content_type=None))
    except aiohttp.ClientError as error:
        raise HostError(f"commander is unreachable at {url}: {error}") from error
    except TimeoutError as error:
        raise HostError(f"commander did not answer within {timeout:.0f}s") from error


async def run_script(
    body: str, *arguments: str, root: bool = False, timeout: float = COMMAND_TIMEOUT_SECONDS
) -> CommandResult:
    """Run a shell script on the host, with `arguments` as its positional ones."""
    return await run(script(body, *arguments, root=root), timeout=timeout)
