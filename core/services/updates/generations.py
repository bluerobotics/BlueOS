"""NixOS generations of the system profile, as the host reports them.

A BlueOS version is a NixOS generation, so everything here is a view over the
host's system profile. None of it exists inside the BlueOS container, so each
read is one script on the host that prints the whole picture as tab separated
records: the profile directory is small, and asking for all of it at once keeps
the round trips to commander down to one per request.
"""

import base64
import binascii
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Optional

from api_models import GenerationInfo
from host_commands import HostError, run_script

PROFILE_DIR = "/nix/var/nix/profiles"
SYSTEM_PROFILE = f"{PROFILE_DIR}/system"
CURRENT_SYSTEM = "/run/current-system"
BOOTED_SYSTEM = "/run/booted-system"
KNOWN_GOOD_ROOT = "/nix/var/nix/gcroots/blueos/known-good"

STATE_FILE = "/var/lib/blueos/updates/state.json"
SWITCH_LOG = "/var/lib/blueos/updates/last-switch.log"

# How much of the switch log is reported. The interesting part of a failed
# switch is where it stopped, which is at the end.
SWITCH_LOG_TAIL_BYTES = 4096

# NixOS decides whether an activation can happen in place by comparing these.
BOOT_FILES = ("kernel", "initrd", "kernel-modules")

# The field a guest generation records its image store in. Two generations can
# boot the same kernel and still ship different BlueOS, and the store that holds
# it is replaced on disk rather than in place, so it needs a reboot the kernel
# comparison cannot see.
IMAGE_KEY = "container"


@dataclass(frozen=True)
class BootIdentity:
    """What a generation boots, which is what the reboot comparison is made of."""

    kernel: str = ""
    initrd: str = ""
    modules: str = ""
    interface: str = ""

    @classmethod
    def parse(cls, fields: List[str]) -> "BootIdentity":
        padded = (fields + [""] * 4)[:4]
        return cls(kernel=padded[0], initrd=padded[1], modules=padded[2], interface=padded[3].strip())

    def differs_from(self, other: "BootIdentity") -> bool:
        return any(
            new and old and new != old
            for new, old in (
                (self.kernel, other.kernel),
                (self.initrd, other.initrd),
                (self.modules, other.modules),
            )
        )


@dataclass(frozen=True)
class Generation:
    id: int
    toplevel: str
    created: datetime
    release: Dict[str, str] = field(default_factory=dict)
    boot: BootIdentity = field(default_factory=BootIdentity)

    @property
    def version(self) -> str:
        return str(self.release.get("version", "unknown"))

    @property
    def channel(self) -> str:
        return str(self.release.get("channel", ""))

    @property
    def revision(self) -> str:
        return str(self.release.get("revision", ""))


def _release(raw: Optional[str]) -> Dict[str, str]:
    if not raw:
        return {}
    try:
        loaded = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return {str(key): str(value) for key, value in loaded.items()} if isinstance(loaded, dict) else {}


def _decode(raw: str) -> Optional[str]:
    if not raw:
        return None
    try:
        return base64.b64decode(raw).decode("utf-8", "replace").strip() or None
    except (binascii.Error, ValueError):
        return None


def _image_differs(candidate: str, running: str) -> bool:
    """Whether two generations ship different BlueOS images.

    Both empty means neither is a guest, and the kernel comparison is the whole
    answer. One empty means the candidate is not a container deployment, which is
    a different deployment rather than a moved image.
    """
    if not candidate and not running:
        return False
    return candidate != running


@dataclass(frozen=True)
class Snapshot:  # pylint: disable=too-many-instance-attributes
    current_toplevel: Optional[str] = None
    profile_toplevel: Optional[str] = None
    known_good_toplevel: Optional[str] = None
    current_release: Dict[str, str] = field(default_factory=dict)
    current_boot: BootIdentity = field(default_factory=BootIdentity)
    booted: BootIdentity = field(default_factory=BootIdentity)
    generations: List[Generation] = field(default_factory=list)
    state: Dict[str, str] = field(default_factory=dict)
    last_switch_log: Optional[str] = None

    def generation_of(self, toplevel: Optional[str]) -> Optional[Generation]:
        return next((generation for generation in self.generations if generation.toplevel == toplevel), None)

    @property
    def known_good(self) -> Optional[Generation]:
        return self.generation_of(self.known_good_toplevel)

    def generation(self, number: int) -> Optional[Generation]:
        return next((generation for generation in self.generations if generation.id == number), None)

    def current(self) -> Generation:
        """The running generation.

        Normally one of the profile's own; an ad-hoc `nix-env --set` is reported
        anyway rather than failing.
        """
        running = self.generation_of(self.current_toplevel)
        if running is not None:
            return running
        return Generation(
            id=0,
            toplevel=self.current_toplevel or "",
            created=datetime.now(timezone.utc),
            release=self.current_release,
            boot=self.current_boot,
        )

    def known_good_generation(self) -> Optional[int]:
        """The one generation to present as the rollback target.

        Several links can point at a single closure, so matching on the closure
        alone would badge every one of them. Exactly one is chosen instead: the
        running generation when it is the recorded one, otherwise the newest
        that is.
        """
        target = self.known_good_toplevel
        if not target:
            return None
        running = self.generation_of(self.current_toplevel)
        if running is not None and running.toplevel == target:
            return running.id
        match = self.generation_of(target)
        return match.id if match is not None else None

    def reboot_required(self, generation: Generation) -> bool:
        """Whether activating `generation` needs a reboot before it takes effect.

        Mirrors what nixos-rebuild compares, plus the init interface version that
        `switch-to-configuration` refuses to activate across, plus the image the
        generation ships: a guest replaces its image store on disk rather than in
        place, so a new BlueOS under one kernel still needs a reboot.
        """
        if generation.boot.differs_from(self.booted):
            return True
        if bool(generation.boot.interface) and generation.boot.interface != self.current_boot.interface:
            return True
        return _image_differs(str(generation.release.get(IMAGE_KEY, "")), str(self.current_release.get(IMAGE_KEY, "")))

    def info(self, generation: Generation) -> GenerationInfo:
        return GenerationInfo(
            generation=generation.id,
            toplevel=generation.toplevel,
            version=generation.version,
            channel=generation.channel,
            revision=generation.revision,
            created=generation.created,
            current=self.current_toplevel == generation.toplevel,
            known_good=self.known_good_generation() == generation.id,
            reboot_required=self.reboot_required(generation),
        )

    def installed(self) -> Optional[GenerationInfo]:
        """What the profile points at, when that is not what is running.

        `nixos-rebuild boot` and this service's own `boot` mode move the profile
        without changing what runs, so the two only differ while a reboot is owed.
        """
        if not self.profile_toplevel or self.profile_toplevel == self.current_toplevel:
            return None
        installed = self.generation_of(self.profile_toplevel)
        return self.info(installed) if installed is not None else None


SHELL_HELPERS = """
set -u

resolve() { readlink -f "$1" 2>/dev/null || true; }
first_line() { head -n 1 "$1" 2>/dev/null || true; }

# Base64 keeps the JSON on one record whatever it contains. The read is what
# names a missing file, so it goes through cat: `base64 < missing` reports to
# the shell rather than to this command, which `2> /dev/null` cannot silence.
encode() { cat -- "$1" 2> /dev/null | base64 -w0 || true; }

# What a closure boots: the files NixOS compares, and the init interface version
# it refuses to activate across.
boot_identity() {
    printf '%s|%s|%s|%s' \\
        "$(resolve "$1/kernel")" \\
        "$(resolve "$1/initrd")" \\
        "$(resolve "$1/kernel-modules")" \\
        "$(first_line "$1/init-interface-version")"
}
"""


INSPECT_SCRIPT = (
    SHELL_HELPERS
    + f"""
printf 'running\\t%s\\t%s\\t%s\\t%s\\t%s\\n' \\
    "$(resolve {CURRENT_SYSTEM})" \\
    "$(resolve {SYSTEM_PROFILE})" \\
    "$(resolve {KNOWN_GOOD_ROOT})" \\
    "$(encode {CURRENT_SYSTEM}/etc/blueos/release.json)" \\
    "$(boot_identity {CURRENT_SYSTEM})"

printf 'booted\\t%s\\n' "$(boot_identity {BOOTED_SYSTEM})"
printf 'state\\t%s\\n' "$(encode {STATE_FILE})"
printf 'log\\t%s\\n' \\
    "$(tail -c {SWITCH_LOG_TAIL_BYTES} {SWITCH_LOG} 2> /dev/null | base64 -w0 || true)"

for link in {PROFILE_DIR}/system-*-link; do
    [ -L "$link" ] || continue
    name=${{link##*/}}
    id=${{name#system-}}
    id=${{id%-link}}
    case "$id" in '' | *[!0-9]*) continue ;; esac
    toplevel=$(resolve "$link")
    [ -n "$toplevel" ] || continue
    created=$(stat -c %Y "$link" 2>/dev/null) || continue
    printf 'gen\\t%s\\t%s\\t%s\\t%s\\n' "$id" "$created" "$toplevel" \\
        "$(encode "$toplevel/etc/blueos/release.json")"
    printf 'gen-boot\\t%s\\t%s\\n' "$id" "$(boot_identity "$toplevel")"
done
"""
)


def _split(fields: List[str], count: int) -> List[str]:
    return (fields + [""] * count)[:count]


@dataclass
class Inspection:  # pylint: disable=too-many-instance-attributes
    """The host's answer, still as the records it printed."""

    running: List[str] = field(default_factory=list)
    booted: BootIdentity = field(default_factory=BootIdentity)
    state: Dict[str, str] = field(default_factory=dict)
    last_switch_log: Optional[str] = None
    releases: Dict[int, Dict[str, str]] = field(default_factory=dict)
    created: Dict[int, str] = field(default_factory=dict)
    toplevels: Dict[int, str] = field(default_factory=dict)
    boots: Dict[int, BootIdentity] = field(default_factory=dict)

    def feed(self, kind: str, fields: List[str]) -> None:
        if kind == "running":
            self.running = _split(fields, 5)
        elif kind == "booted":
            self.booted = BootIdentity.parse((fields[0] if fields else "").split("|"))
        elif kind == "state":
            self.state = _release(_decode(fields[0] if fields else ""))
        elif kind == "log":
            self.last_switch_log = _decode(fields[0] if fields else "")
        elif kind == "gen" and len(fields) >= 4 and fields[0].isdigit():
            number = int(fields[0])
            self.toplevels[number] = fields[2]
            self.created[number] = fields[1]
            self.releases[number] = _release(_decode(fields[3]))
        elif kind == "gen-boot" and len(fields) >= 2 and fields[0].isdigit():
            self.boots[int(fields[0])] = BootIdentity.parse(fields[1].split("|"))

    def generations(self) -> List[Generation]:
        generations = []
        for number, toplevel in self.toplevels.items():
            try:
                created = datetime.fromtimestamp(int(self.created[number]), tz=timezone.utc)
            except ValueError:
                created = datetime.fromtimestamp(0, tz=timezone.utc)
            generations.append(
                Generation(
                    id=number,
                    toplevel=toplevel,
                    created=created,
                    release=self.releases.get(number, {}),
                    boot=self.boots.get(number, BootIdentity()),
                )
            )
        generations.sort(key=lambda generation: generation.id, reverse=True)
        return generations

    def build(self) -> Snapshot:
        toplevel, profile, known_good, release, boot = _split(self.running, 5)
        return Snapshot(
            current_toplevel=toplevel or None,
            profile_toplevel=profile or None,
            known_good_toplevel=known_good or None,
            current_release=_release(_decode(release)),
            current_boot=BootIdentity.parse(boot.split("|")),
            booted=self.booted,
            generations=self.generations(),
            state=self.state,
            last_switch_log=self.last_switch_log,
        )


def parse_inspection(stdout: str) -> Snapshot:
    inspection = Inspection()
    for line in stdout.splitlines():
        kind, _, rest = line.partition("\t")
        inspection.feed(kind, rest.split("\t"))
    return inspection.build()


async def snapshot() -> Snapshot:
    try:
        result = await run_script(INSPECT_SCRIPT, root=True)
    except HostError as error:
        raise HostError(f"cannot read the system profile: {error}") from error
    if not result.ok:
        raise HostError(f"cannot read the system profile: {result.error_detail}")
    return parse_inspection(result.stdout)


CANDIDATE_SCRIPT = (
    SHELL_HELPERS
    + f"""
printf 'candidate\\t%s\\n' "$(boot_identity "$1")"
printf 'candidate-release\\t%s\\n' "$(encode "$1/etc/blueos/release.json")"
printf 'running-release\\t%s\\n' "$(encode {CURRENT_SYSTEM}/etc/blueos/release.json)"
printf 'booted\\t%s\\n' "$(boot_identity {BOOTED_SYSTEM})"
printf 'running\\t%s\\n' "$(boot_identity {CURRENT_SYSTEM})"
"""
)


async def candidate_reboot_required(toplevel: str) -> bool:
    """Whether activating `toplevel` needs a reboot before it takes effect."""
    result = await run_script(CANDIDATE_SCRIPT, toplevel, root=True)
    if not result.ok:
        raise HostError(f"cannot compare {toplevel} with the running system: {result.error_detail}")

    candidate = BootIdentity()
    booted = BootIdentity()
    running = BootIdentity()
    images: Dict[str, str] = {}
    for line in result.stdout.splitlines():
        kind, _, rest = line.partition("\t")
        if kind.endswith("-release"):
            images[kind.removesuffix("-release")] = _release(_decode(rest or "")).get(IMAGE_KEY, "")
            continue
        identity = BootIdentity.parse((rest or "").split("|"))
        if kind == "candidate":
            candidate = identity
        elif kind == "booted":
            booted = identity
        elif kind == "running":
            running = identity

    if candidate.differs_from(booted) or (bool(candidate.interface) and candidate.interface != running.interface):
        return True

    return _image_differs(images.get("candidate", ""), images.get("running", ""))
