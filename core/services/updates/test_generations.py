import base64
import json
import sys
from datetime import timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import generations

STORE = "/nix/store"
SYSTEM_ONE = f"{STORE}/{'1' * 32}-nixos-system-blueos-1.4.0"
SYSTEM_TWO = f"{STORE}/{'2' * 32}-nixos-system-blueos-1.5.0"
STORE_ONE = f"{STORE}/{'1' * 32}-blueos-podman-store-1"
STORE_TWO = f"{STORE}/{'2' * 32}-blueos-podman-store-1"


def encoded(document: dict[str, object]) -> str:
    return base64.b64encode(json.dumps(document).encode()).decode()


def release(version: str, channel: str = "stable", revision: str = "abc1234") -> str:
    return encoded({"version": version, "channel": channel, "revision": revision})


def inspection(  # pylint: disable=too-many-arguments
    running: str = SYSTEM_TWO,
    profile: str = SYSTEM_TWO,
    known_good: str = SYSTEM_ONE,
    state: str = "",
    log: str = "",
    generations_lines: str = "",
    current_release: str = "",
) -> str:
    # /run/current-system and /run/booted-system are symlinks into the store, so
    # resolving a file in either names the generation it came from.
    return "\n".join(
        [
            f"running\t{running}\t{profile}\t{known_good}\t{current_release or release('1.5.0')}\t"
            f"{SYSTEM_TWO}/kernel|{SYSTEM_TWO}/initrd|{SYSTEM_TWO}/kernel-modules|systemd 2",
            f"booted\t{SYSTEM_TWO}/kernel|{SYSTEM_TWO}/initrd|{SYSTEM_TWO}/kernel-modules|systemd 2",
            f"state\t{state}",
            f"log\t{log}",
            generations_lines,
        ]
    )


def generation_lines() -> str:
    return "\n".join(
        [
            f"gen\t2\t1700000000\t{SYSTEM_TWO}\t{release('1.5.0')}",
            f"gen-boot\t2\t{SYSTEM_TWO}/kernel|{SYSTEM_TWO}/initrd|{SYSTEM_TWO}/kernel-modules|systemd 2",
            f"gen\t1\t1690000000\t{SYSTEM_ONE}\t{release('1.4.0', 'beta', 'def5678')}",
            f"gen-boot\t1\t{SYSTEM_ONE}/kernel|{SYSTEM_ONE}/initrd|{SYSTEM_ONE}/kernel-modules|systemd 2",
        ]
    )


def test_parses_the_running_generation_and_the_profile() -> None:
    state = generations.parse_inspection(inspection(generations_lines=generation_lines()))

    assert state.current_toplevel == SYSTEM_TWO
    assert state.profile_toplevel == SYSTEM_TWO
    assert state.known_good_toplevel == SYSTEM_ONE
    assert [generation.id for generation in state.generations] == [2, 1]
    assert [generation.version for generation in state.generations] == ["1.5.0", "1.4.0"]
    assert state.generations[1].channel == "beta"
    assert state.generations[1].revision == "def5678"
    assert state.generations[0].created.tzinfo == timezone.utc


def test_badges_the_recorded_generation_as_known_good() -> None:
    state = generations.parse_inspection(inspection(generations_lines=generation_lines()))

    assert state.known_good_generation() == 1
    assert state.info(state.current()).current is True
    assert state.info(state.current()).known_good is False
    assert state.info(state.generations[1]).known_good is True


def test_known_good_prefers_the_running_generation_when_links_share_a_closure() -> None:
    lines = "\n".join(
        [
            f"gen\t3\t1700000000\t{SYSTEM_TWO}\t{release('1.5.0')}",
            f"gen\t2\t1690000000\t{SYSTEM_TWO}\t{release('1.5.0')}",
            f"gen\t1\t1680000000\t{SYSTEM_ONE}\t{release('1.4.0')}",
        ]
    )
    state = generations.parse_inspection(inspection(known_good=SYSTEM_TWO, generations_lines=lines))

    assert state.known_good_generation() == 3


def test_known_good_is_none_without_a_recorded_generation() -> None:
    state = generations.parse_inspection(inspection(known_good="", generations_lines=generation_lines()))

    assert state.known_good_generation() is None
    assert state.known_good is None


def test_installed_is_reported_while_the_profile_differs_from_the_running_system() -> None:
    state = generations.parse_inspection(inspection(profile=SYSTEM_ONE, generations_lines=generation_lines()))

    installed = state.installed()
    assert installed is not None
    assert installed.version == "1.4.0"


def test_installed_is_absent_when_the_profile_is_what_runs() -> None:
    state = generations.parse_inspection(inspection(generations_lines=generation_lines()))

    assert state.installed() is None


def test_reports_the_rollback_state_and_the_switch_log() -> None:
    state = generations.parse_inspection(
        inspection(
            state=encoded({"pending": SYSTEM_TWO, "mode": "boot", "rolledBackFrom": SYSTEM_ONE}),
            log=base64.b64encode(b"switching...\n").decode(),
            generations_lines=generation_lines(),
        )
    )

    assert state.state["pending"] == SYSTEM_TWO
    assert state.state["mode"] == "boot"
    assert state.state["rolledBackFrom"] == SYSTEM_ONE
    assert state.last_switch_log == "switching..."


def test_an_unreadable_state_file_reads_as_nothing() -> None:
    state = generations.parse_inspection(inspection(state="", generations_lines=generation_lines()))

    assert state.state == {}
    assert state.last_switch_log is None


def test_a_generation_that_is_not_on_the_profile_is_still_reported_as_running() -> None:
    ad_hoc = f"{STORE}/{'3' * 32}-nixos-system-blueos-branch"
    state = generations.parse_inspection(inspection(running=ad_hoc, generations_lines=generation_lines()))

    current = state.current()
    assert (current.id, current.toplevel) == (0, ad_hoc)
    assert current.version == "1.5.0"


def test_reboot_is_not_required_when_the_boot_identity_matches() -> None:
    state = generations.parse_inspection(inspection(generations_lines=generation_lines()))

    assert state.reboot_required(state.generations[0]) is False


def test_reboot_is_required_when_the_kernel_differs() -> None:
    state = generations.parse_inspection(inspection(generations_lines=generation_lines()))
    generation = state.generations[0]

    replacement = generations.Generation(
        id=generation.id,
        toplevel=generation.toplevel,
        created=generation.created,
        boot=generations.BootIdentity(
            kernel=f"{SYSTEM_TWO}/kernel-new",
            initrd=generation.boot.initrd,
            modules=generation.boot.modules,
            interface=generation.boot.interface,
        ),
    )
    assert state.reboot_required(replacement) is True


def test_reboot_is_required_across_an_init_interface_version() -> None:
    state = generations.parse_inspection(inspection(generations_lines=generation_lines()))
    generation = state.generations[0]

    newer = generations.Generation(
        id=generation.id,
        toplevel=generation.toplevel,
        created=generation.created,
        boot=generations.BootIdentity(
            kernel=generation.boot.kernel,
            initrd=generation.boot.initrd,
            modules=generation.boot.modules,
            interface="systemd 3",
        ),
    )
    assert state.reboot_required(newer) is True


def test_missing_boot_files_do_not_imply_a_reboot() -> None:
    booted = generations.BootIdentity(kernel="/k", initrd="/i", modules="/m", interface="systemd 2")
    unknown = generations.BootIdentity()

    assert unknown.differs_from(booted) is False


def test_reboot_is_required_when_only_the_shipped_image_differs() -> None:
    """A guest swapping its image store changes no boot file, but still needs one."""
    running = encoded({"version": "1.5.0", "container": STORE_ONE})
    candidate = encoded({"version": "1.5.0", "container": STORE_TWO})
    lines = f"gen\t2\t1700000000\t{SYSTEM_TWO}\t{candidate}"
    state = generations.parse_inspection(inspection(current_release=running, generations_lines=lines))

    assert state.reboot_required(state.generations[0]) is True


def test_reboot_is_not_required_when_the_shipped_image_is_the_same() -> None:
    same = encoded({"version": "1.5.0", "container": STORE_ONE})
    state = generations.parse_inspection(
        inspection(current_release=same, generations_lines=f"gen\t2\t1700000000\t{SYSTEM_TWO}\t{same}")
    )

    assert state.reboot_required(state.generations[0]) is False


def test_a_service_deployment_has_no_image_to_compare() -> None:
    state = generations.parse_inspection(inspection(generations_lines=generation_lines()))

    assert state.reboot_required(state.generations[0]) is False


def test_a_release_that_is_not_blueos_json_is_reported_as_unknown() -> None:
    lines = f"gen\t1\t1690000000\t{SYSTEM_ONE}\tnot json"
    state = generations.parse_inspection(inspection(generations_lines=lines))

    assert state.generations[0].version == "unknown"
    assert state.generations[0].channel == ""


@pytest.mark.parametrize("line", ["gen\tx\t1700000000\t/toplevel", "gen\t1\t1700000000\t/toplevel", "gen-boot\tx\t"])
def test_malformed_generation_lines_are_skipped(line: str) -> None:
    state = generations.parse_inspection(inspection(generations_lines=line))

    assert state.generations == []


def test_an_empty_profile_reads_as_an_empty_snapshot() -> None:
    state = generations.parse_inspection("")

    assert state.generations == []
    assert state.current_toplevel is None
    assert isinstance(state.current(), generations.Generation)


def test_generation_info_mirrors_the_running_system() -> None:
    state: generations.Snapshot = generations.parse_inspection(inspection(generations_lines=generation_lines()))

    info = state.info(state.generations[0])
    assert info.generation == 2
    assert info.toplevel == SYSTEM_TWO
    assert info.reboot_required is False
