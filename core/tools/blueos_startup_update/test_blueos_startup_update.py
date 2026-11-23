# pylint: disable=too-many-lines
import configparser
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Set, Tuple, Type
from unittest.mock import patch

import pytest

REPOSITORY_PATH = Path(__file__).parents[3]
assert (REPOSITORY_PATH / "install" / "boards").is_dir(), f"the repository root is not at {REPOSITORY_PATH}"

# blueos_startup_update.py is a standalone script installed into /usr/bin, not a package,
# so it has to be loaded by path, and commonwealth has to be reachable for its imports
sys.path.append(str(REPOSITORY_PATH / "core" / "libs" / "commonwealth" / "src"))
MODULE_PATH = Path(__file__).parent / "blueos_startup_update.py"
blueos_startup_update = ModuleType("blueos_startup_update")
blueos_startup_update.__file__ = str(MODULE_PATH)
# Loading through importlib caches bytecode next to the script, keyed on its size and its mtime in
# whole seconds, so an edit that changes neither is silently ignored on the next run
exec(  # pylint: disable=exec-used
    compile(MODULE_PATH.read_text(encoding="utf-8"), str(MODULE_PATH), "exec"), blueos_startup_update.__dict__
)

from commonwealth.utils.general import CpuType, HostOs


class Distribution(NamedTuple):
    name: str
    config_file: str
    cmdline_file: str
    stock_config: str
    stock_cmdline: str
    # Boards this release runs on, whether or not a Navigator can be used with them
    cpu_types: Tuple[CpuType, ...]
    host_os: HostOs


# Boards a Navigator can be used with, and the install script that sets them up while building the
# image. The install scripts are the reference for what each board needs, and the startup patches
# have to reach the same result on devices installed before a given overlay was added. The hat sits
# on a different pinout on each board, so the two sets of overlays are not interchangeable.
NAVIGATOR_INSTALL_SCRIPTS = {
    CpuType.PI4: "install/boards/bcm_27xx.sh",
    CpuType.PI5: "install/boards/bcm_2712.sh",
}

# Configures every board at once for an image that can't know which board it will boot on, so it
# writes one section per board instead of a single one
MULTI_BOARD_INSTALL_SCRIPT = "install/boards/bcm_multi.sh"

ALL_INSTALL_SCRIPTS = sorted(
    str(script.relative_to(REPOSITORY_PATH)) for script in (REPOSITORY_PATH / "install" / "boards").glob("*.sh")
)

# The scripts that write to the boot partition, and so have to work out where it is. Picked by what
# they name rather than by their name, so a new board script is enrolled on its own and a script
# that drops its boot partition probe stays enrolled.
BOOT_FILE_INSTALL_SCRIPTS = [
    script for script in ALL_INSTALL_SCRIPTS if "config.txt" in (REPOSITORY_PATH / script).read_text(encoding="utf-8")
]
assert set(NAVIGATOR_INSTALL_SCRIPTS.values()) <= set(BOOT_FILE_INSTALL_SCRIPTS), "an install script went missing"

WORKFLOW_PATH = REPOSITORY_PATH / ".github" / "workflows" / "test-and-deploy.yml"

# Stock config.txt of the Bullseye image BlueOS builds from, taken from
# RPi-Distro/pi-gen stage1/00-boot-files/files/config.txt on the bullseye branch.
# The board section already exists here, sits in the middle of the file, and is followed by a
# second [all] section, so patching it has to stay inside its own bounds.
BULLSEYE_STOCK_CONFIG_TXT = """# For more options and information see
# http://rpf.io/configtxt
# Some settings may impact device functionality. See link above for details

# uncomment if you get no picture on HDMI for a default "safe" mode
#hdmi_safe=1

# uncomment to force a HDMI mode rather than DVI. This can make audio work in
# DMT (computer monitor) modes
#hdmi_drive=2

# uncomment for composite PAL
#sdtv_mode=2

#uncomment to overclock the arm. 700 MHz is the default.
#arm_freq=800

# Uncomment some or all of these to enable the optional hardware interfaces
#dtparam=i2c_arm=on
#dtparam=i2s=on
#dtparam=spi=on

# Uncomment this to enable infrared communication.
#dtoverlay=gpio-ir,gpio_pin=17
#dtoverlay=gpio-ir-tx,gpio_pin=18

# Additional overlays and parameters are documented /boot/overlays/README

# Enable audio (loads snd_bcm2835)
dtparam=audio=on

# Automatically load overlays for detected cameras
camera_auto_detect=1

# Automatically load overlays for detected DSI displays
display_auto_detect=1

# Enable DRM VC4 V3D driver
dtoverlay=vc4-kms-v3d
max_framebuffers=2

# Disable compensation for displays with overscan
disable_overscan=1

[cm4]
# Enable host mode on the 2711 built-in XHCI USB controller.
# This line should be removed if the legacy DWC2 controller is required
# (e.g. for USB device mode) or if USB support is not required.
otg_mode=1

[all]

[pi4]
# Run as fast as firmware / board allows
arm_boost=1

[all]
"""

# Stock config.txt of a Bookworm device, read back from a Raspberry Pi 4 before BlueOS touched it.
# There is no board section to patch here, so one has to be created.
BOOKWORM_STOCK_CONFIG_TXT = """# For more options and information see
# http://rptl.io/configtxt
# Some settings may impact device functionality. See link above for details

# Uncomment some or all of these to enable the optional hardware interfaces
#dtparam=i2c_arm=on
#dtparam=i2s=on
#dtparam=spi=on

# Enable audio (loads snd_bcm2835)
dtparam=audio=on

# Additional overlays and parameters are documented
# /boot/firmware/overlays/README

# Automatically load overlays for detected cameras
camera_auto_detect=1

# Automatically load overlays for detected DSI displays
display_auto_detect=1

# Automatically load initramfs files, if found
auto_initramfs=1

# Enable DRM VC4 V3D driver
dtoverlay=vc4-kms-v3d
max_framebuffers=2

# Don't have the firmware create an initial video= setting in cmdline.txt.
# Use the kernel's default instead.
disable_fw_kms_setup=1

# Disable compensation for displays with overscan
disable_overscan=1

# Run as fast as firmware / board allows
arm_boost=1

[cm4]
# Enable host mode on the 2711 built-in XHCI USB controller.
# This line should be removed if the legacy DWC2 controller is required
# (e.g. for USB device mode) or if USB support is not required.
otg_mode=1

[cm5]
dtoverlay=dwc2,dr_mode=host

[all]
"""

# Stock config.txt of a Trixie 64-bit image, read back from the Raspberry Pi OS image before BlueOS touched it.
# It already holds a [pi5] section, and enables the 64-bit kernel for every board.
TRIXIE_STOCK_CONFIG_TXT = """# For more options and information see
# http://rptl.io/configtxt
# Some settings may impact device functionality. See link above for details

# Uncomment some or all of these to enable the optional hardware interfaces
#dtparam=i2c_arm=on
#dtparam=i2s=on
#dtparam=spi=on

# Enable audio (loads snd_bcm2835)
dtparam=audio=on

# Additional overlays and parameters are documented
# /boot/firmware/overlays/README

# Automatically load overlays for detected cameras
camera_auto_detect=1

# Automatically load overlays for detected DSI displays
display_auto_detect=1

# Automatically load initramfs files, if found
auto_initramfs=1

# Enable DRM VC4 V3D driver
dtoverlay=vc4-kms-v3d
max_framebuffers=2

# Don't have the firmware create an initial video= setting in cmdline.txt.
# Use the kernel's default instead.
disable_fw_kms_setup=1

# Run in 64-bit mode
arm_64bit=1

# Disable compensation for displays with overscan
disable_overscan=1

# Run as fast as firmware / board allows
arm_boost=1

[cm4]
# Enable host mode on the 2711 built-in XHCI USB controller.
# This line should be removed if the legacy DWC2 controller is required
# (e.g. for USB device mode) or if USB support is not required.
otg_mode=1

[cm5]
dtoverlay=dwc2,dr_mode=host

[pi5]
dtoverlay=nospi10

[all]
"""

STOCK_CMDLINE_TXT = (
    "console=serial0,115200 console=tty1 root=PARTUUID=41964984-02 rootfstype=ext4 fsck.repair=yes rootwait\n"
)

# Bullseye keeps the boot partition at /boot, Bookworm moved it to /boot/firmware and left plain
# text stubs behind at /boot. A Pi5 is newer than Bullseye, so it only ever runs Bookworm.
BULLSEYE = Distribution(
    name="bullseye",
    config_file="/boot/config.txt",
    cmdline_file="/boot/cmdline.txt",
    stock_config=BULLSEYE_STOCK_CONFIG_TXT,
    stock_cmdline=STOCK_CMDLINE_TXT,
    cpu_types=(CpuType.PI3, CpuType.PI4),
    host_os=HostOs.Bullseye,
)

BOOKWORM = Distribution(
    name="bookworm",
    config_file="/boot/firmware/config.txt",
    cmdline_file="/boot/firmware/cmdline.txt",
    stock_config=BOOKWORM_STOCK_CONFIG_TXT,
    stock_cmdline=STOCK_CMDLINE_TXT,
    cpu_types=(CpuType.PI3, CpuType.PI4, CpuType.PI5),
    host_os=HostOs.Bookworm,
)

TRIXIE = Distribution(
    name="trixie",
    config_file="/boot/firmware/config.txt",
    cmdline_file="/boot/firmware/cmdline.txt",
    stock_config=TRIXIE_STOCK_CONFIG_TXT,
    stock_cmdline=STOCK_CMDLINE_TXT,
    cpu_types=(CpuType.PI3, CpuType.PI4, CpuType.PI5),
    host_os=HostOs.Trixie,
)

# Every distribution and Navigator capable board combination that can reach a user
NAVIGATOR_BOARDS = [
    pytest.param(distribution, cpu_type, id=f"{distribution.name}-{cpu_type.name}")
    for distribution in (BULLSEYE, BOOKWORM, TRIXIE)
    for cpu_type in distribution.cpu_types
    if cpu_type in NAVIGATOR_INSTALL_SCRIPTS
]

DISTRIBUTIONS = [pytest.param(distribution, id=distribution.name) for distribution in (BULLSEYE, BOOKWORM, TRIXIE)]

# What Bookworm leaves at /boot once it has moved the boot partition to /boot/firmware. Writing to
# it configures nothing, and the write still succeeds, which is how the original bug shipped.
BOOT_STUBS = {
    "config.txt": "DO NOT EDIT THIS FILE\n\nThe file you are looking for has moved to /boot/firmware/config.txt\n",
    "cmdline.txt": "DO NOT EDIT THIS FILE\n\nThe file you are looking for has moved to /boot/firmware/cmdline.txt\n",
}

MOUNTED_BOOT_PARTITION = {"config.txt": BOOKWORM_STOCK_CONFIG_TXT, "cmdline.txt": STOCK_CMDLINE_TXT}

# Boot partition layouts an install script has to tell apart, as directories of a fake root, and the
# one it has to settle on. None means it has to refuse to guess rather than configure a stub.
BOOT_LAYOUTS = [
    pytest.param({"boot/firmware": MOUNTED_BOOT_PARTITION, "boot": BOOT_STUBS}, "boot/firmware", id="bookworm"),
    pytest.param({"boot": MOUNTED_BOOT_PARTITION}, "boot", id="bullseye"),
    pytest.param({"boot": BOOT_STUBS}, None, id="bookworm-boot-partition-unmounted"),
    pytest.param({}, None, id="no-boot-partition"),
]


def bash_words(word_list: str) -> List[str]:
    """Expand a bash word list with bash, so quoting style and line continuations do not matter."""
    result = subprocess.run(
        ["bash", "-c", f'for STRING in {word_list}; do printf "%s\\n" "$STRING"; done'],
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.splitlines()


def multi_board_sections() -> Dict[str, List[str]]:
    content = (REPOSITORY_PATH / MULTI_BOARD_INSTALL_SCRIPT).read_text(encoding="utf-8")
    calls = re.findall(r"^write_board_section (\w+) \\\n((?:\s+\"[^\n]*\n?)+)", content, re.MULTILINE)
    return {name: bash_words(lines.replace("\\\n", " ").strip()) for name, lines in calls}


def install_script_section(script_name: str) -> str:
    """Board section an install script tags its configuration with."""
    content = (REPOSITORY_PATH / script_name).read_text(encoding="utf-8")

    section_match = re.search(r"""grep -q\w* ['"]\\\[(\w+)\\\]['"]""", content)
    assert section_match, f"{script_name} does not tag its configuration with a board section"

    return section_match.group(1)


def installed_section(insertions: List[str], distribution_configuration: List[str]) -> List[str]:
    """Section after an install script, which also closes a distribution overlay that would stay open."""
    closing = [blueos_startup_update.BOOT_CONFIG_END_OVERLAY_SCOPE]
    return (
        insertions
        + distribution_configuration
        + (closing * blueos_startup_update.boot_config_overlay_is_open(distribution_configuration))
    )


def install_script_configuration(script_name: str) -> Tuple[List[str], List[str]]:
    """Configuration an install script deletes from, then inserts into, config.txt."""
    content = (REPOSITORY_PATH / script_name).read_text(encoding="utf-8")

    # Selecting the loops by what they do rather than by where they are keeps reformatting, requoting
    # and reordering the scripts out of the test results
    loops = [
        (bash_words(words), body)
        for words, body in re.findall(r"for STRING in\b(.*?);?\s*do\s*\\?\n(.*?)\ndone", content, re.DOTALL)
        if "$CONFIG_FILE" in body
    ]
    deleting = [words for words, body in loops if re.search(r"sed -i .?/\$STRING/d", body)]
    inserting = [words for words, body in loops if not re.search(r"sed -i .?/\$STRING/d", body)]
    assert len(deleting) == 1, f"{script_name}: expected one loop deleting from $CONFIG_FILE, got {len(deleting)}"
    assert len(inserting) == 1, f"{script_name}: expected one loop writing to $CONFIG_FILE, got {len(inserting)}"

    return deleting[0], inserting[0]


def boot_path_probe(content: str) -> Optional[str]:
    """The `if ... fi` block that derives BOOT_PATH, whatever shape the test it uses has."""
    return next(
        (
            match.group(0)
            for match in re.finditer(r"^if .*\n(?:.*\n)*?^fi$", content, re.MULTILINE)
            if "BOOT_PATH=" in match.group(0)
        ),
        None,
    )


def apply_boot_config_patches(
    cpu_type: CpuType,
    distribution: Distribution,
    files: Dict[str, str],
    patches: Tuple[Callable[[], bool], ...] = (),
    overlay_compiled: bool = True,
) -> Dict[str, bool]:
    """Run startup patches against in-memory boot files, returning which of them want a restart."""

    def fake_load_file(file_name: str) -> str:
        return files[file_name]

    def fake_save_file(file_name: str, file_content: str, _backup_identifier: str, ensure_newline: bool = True) -> None:
        files[file_name] = file_content if not ensure_newline or file_content.endswith("\n") else f"{file_content}\n"

    # dwc2 owns its own overlay inside the same board section, and cgroups shares cmdline.txt and
    # the line merging with it, so all three are needed to get what the install scripts describe
    patches = patches or (
        blueos_startup_update.update_navigator_overlays,
        blueos_startup_update.update_dwc2,
        blueos_startup_update.update_cgroups,
    )

    blueos_startup_update.config_file = distribution.config_file
    blueos_startup_update.cmdline_file = distribution.cmdline_file
    with patch.object(blueos_startup_update, "load_file", fake_load_file), patch.object(
        blueos_startup_update, "save_file", fake_save_file
    ), patch.object(blueos_startup_update, "get_cpu_type", lambda: cpu_type), patch.object(
        blueos_startup_update, "overlay_is_compiled", lambda _: overlay_compiled
    ), patch.object(
        blueos_startup_update, "get_host_os", lambda: distribution.host_os
    ):
        # Every patch has to run, the startup script does not stop at the first one that applies
        return {patch_function.__name__: patch_function() for patch_function in patches}


def stock_files(distribution: Distribution) -> Dict[str, str]:
    return {
        distribution.config_file: distribution.stock_config,
        distribution.cmdline_file: distribution.stock_cmdline,
    }


def section_names(config_txt: str) -> List[str]:
    """Section headers in file order, keeping repetitions."""
    return [line for line in config_txt.splitlines() if line.startswith("[")]


def root_configuration(config_txt: str) -> List[str]:
    """Lines before the first section header, which apply to every board."""
    lines = config_txt.splitlines()
    end = next((i for i, line in enumerate(lines) if line.startswith("[")), len(lines))
    return [line for line in lines[:end] if line]


def section_configuration(config_txt: str, section_name: str) -> List[str]:
    """Lines of a section, which ends at the first blank line or the next section header."""
    lines = config_txt.splitlines()
    if f"[{section_name}]" not in lines:
        return []
    start = lines.index(f"[{section_name}]")
    end = next(
        (start + 1 + i for i, line in enumerate(lines[start + 1 :]) if not line or line.startswith("[")),
        len(lines),
    )
    return lines[start + 1 : end]


@pytest.mark.parametrize("distribution, cpu_type", NAVIGATOR_BOARDS)
def test_startup_patches_match_install_script(distribution: Distribution, cpu_type: CpuType) -> None:
    section_name = install_script_section(NAVIGATOR_INSTALL_SCRIPTS[cpu_type])
    _, insertions = install_script_configuration(NAVIGATOR_INSTALL_SCRIPTS[cpu_type])
    # What the distribution already put in the board section is not ours to remove
    distribution_configuration = section_configuration(distribution.stock_config, section_name)
    files = stock_files(distribution)

    applied = apply_boot_config_patches(cpu_type, distribution, files)

    assert any(applied.values()), "a fresh install has to ask for a restart"
    patched_config = files[distribution.config_file]
    headers = patched_config.count(f"[{section_name}]")
    assert headers == 1, f"expected exactly one [{section_name}] in config.txt, found {headers}"
    assert sorted(section_configuration(patched_config, section_name)) == sorted(
        installed_section(insertions, distribution_configuration)
    )

    # An overlay of another board would drive the wrong pins of the Navigator
    for other_cpu_type, other_script in NAVIGATOR_INSTALL_SCRIPTS.items():
        if other_cpu_type == cpu_type:
            continue
        _, other_insertions = install_script_configuration(other_script)
        for line in set(other_insertions) - set(insertions):
            assert line not in patched_config.splitlines(), f"{line!r} belongs to {other_cpu_type.name}"


@pytest.mark.parametrize("distribution, cpu_type", NAVIGATOR_BOARDS)
def test_startup_patches_keep_distribution_configuration(distribution: Distribution, cpu_type: CpuType) -> None:
    section_name = install_script_section(NAVIGATOR_INSTALL_SCRIPTS[cpu_type])
    deletions, _ = install_script_configuration(NAVIGATOR_INSTALL_SCRIPTS[cpu_type])
    files = stock_files(distribution)

    apply_boot_config_patches(cpu_type, distribution, files)

    # The install scripts delete these with `sed /STRING/d`, so anything containing one of them is
    # configuration BlueOS owns. Every other line the distribution shipped has to survive, including
    # the commented hardware hints and the sections of boards we are not running on.
    patched_lines = files[distribution.config_file].splitlines()
    for line in distribution.stock_config.splitlines():
        if not line or any(deletion in line for deletion in deletions):
            continue
        assert line in patched_lines, f"{distribution.name} lost {line!r}"

    assert section_names(files[distribution.config_file]) == section_names(distribution.stock_config) + (
        [] if f"[{section_name}]" in section_names(distribution.stock_config) else [f"[{section_name}]"]
    ), "patching moved, dropped or duplicated a section"


@pytest.mark.parametrize("distribution, cpu_type", NAVIGATOR_BOARDS)
def test_startup_patches_converge_on_first_run(distribution: Distribution, cpu_type: CpuType) -> None:
    files = stock_files(distribution)
    apply_boot_config_patches(cpu_type, distribution, files)
    patched = dict(files)

    applied = apply_boot_config_patches(cpu_type, distribution, files)

    restarting = [name for name, wants_restart in applied.items() if wants_restart]
    assert not restarting, f"{restarting} did not converge, a reboot loop would follow"
    for file_name, content in patched.items():
        assert files[file_name] == content, f"{file_name} kept changing after the first run"


@pytest.mark.parametrize("distribution, cpu_type", NAVIGATOR_BOARDS)
def test_startup_patches_replace_conflicting_configuration(distribution: Distribution, cpu_type: CpuType) -> None:
    section_name = install_script_section(NAVIGATOR_INSTALL_SCRIPTS[cpu_type])
    _, insertions = install_script_configuration(NAVIGATOR_INSTALL_SCRIPTS[cpu_type])
    distribution_configuration = section_configuration(distribution.stock_config, section_name)
    conflicting = "enable_uart=0\ndtparam=spi=off\ndtoverlay=spi1-1cs\ndtoverlay=dwc2,dr_mode=host\n"
    # The same configuration outside the board section applies to boards it was never meant for,
    # so it has to be removed even though the value itself is the one we want. The empty dtoverlay=
    # is the exception. It drives no pin, and a copy the user wrote protects the dtparam lines
    # below it.
    misplaced = [line for line in insertions if line != blueos_startup_update.BOOT_CONFIG_END_OVERLAY_SCOPE][:2]
    protected = "dtoverlay=i2c1 # custom\n"
    files = stock_files(distribution)
    files[distribution.config_file] += conflicting + "\n".join(misplaced) + "\n" + protected

    apply_boot_config_patches(cpu_type, distribution, files)

    patched_lines = files[distribution.config_file].splitlines()
    assert sorted(section_configuration(files[distribution.config_file], section_name)) == sorted(
        installed_section(insertions, distribution_configuration)
    )
    for conflicting_line in conflicting.splitlines():
        assert conflicting_line not in patched_lines
    for misplaced_line in misplaced:
        assert patched_lines.count(misplaced_line) == 1, f"{misplaced_line!r} was left outside [{section_name}]"
    assert protected.strip() in patched_lines, "a line the user protected was removed"


@pytest.mark.parametrize("distribution, cpu_type", NAVIGATOR_BOARDS)
def test_every_patch_asks_for_the_restart_its_own_writes_need(distribution: Distribution, cpu_type: CpuType) -> None:
    files = stock_files(distribution)

    applied = apply_boot_config_patches(cpu_type, distribution, files)

    # Reading the patches through any() hides the one that rewrote a boot file and reported no
    # change, which is the field symptom: overlays written, no reboot asked for, no Navigator
    silent = sorted(name for name, wants_restart in applied.items() if not wants_restart)
    assert not silent, f"{silent} rewrote the boot files of a fresh install without asking for a restart"


@pytest.mark.parametrize("distribution, cpu_type", NAVIGATOR_BOARDS)
@pytest.mark.parametrize("modules_first", [True, False], ids=["modules-load-first", "modules-load-mid-line"])
def test_startup_patches_load_usb_ethernet_modules(
    distribution: Distribution, cpu_type: CpuType, modules_first: bool
) -> None:
    files = stock_files(distribution)
    # A device that already loads modules keeps them, the dwc2 ones are merged into the same
    # parameter. Index 0 of cmdline.txt is its own code path, a falsy index used to append instead.
    files[distribution.cmdline_file] = (
        f"modules-load=i2c-dev {distribution.stock_cmdline}"
        if modules_first
        else distribution.stock_cmdline.replace("rootwait", "rootwait modules-load=i2c-dev")
    )

    apply_boot_config_patches(cpu_type, distribution, files)

    parameters = files[distribution.cmdline_file].split()
    modules = [parameter for parameter in parameters if parameter.startswith("modules-load=")]
    assert len(modules) == 1, f"cmdline.txt ended up with {len(modules)} modules-load parameters, only the first loads"
    assert sorted(modules[0].removeprefix("modules-load=").split(",")) == ["dwc2", "g_ether", "i2c-dev"]
    for parameter in distribution.stock_cmdline.split():
        assert parameter in parameters, f"cmdline.txt lost {parameter!r}"

    apply_boot_config_patches(cpu_type, distribution, files)

    assert files[distribution.cmdline_file].split() == parameters, "cmdline.txt kept changing, a reboot loop follows"


@pytest.mark.parametrize("distribution, cpu_type", NAVIGATOR_BOARDS)
def test_startup_patches_merge_stray_board_sections(distribution: Distribution, cpu_type: CpuType) -> None:
    section_name = install_script_section(NAVIGATOR_INSTALL_SCRIPTS[cpu_type])
    # A release that appended a board section on every boot left devices with a run of empty
    # headers, of which only the first is ever configured, and the user kept configuring the others
    user_configuration = ["hdmi_force_hotplug=1", "force_turbo=1", "usb_max_current_enable=1"]
    files = stock_files(distribution)
    files[distribution.config_file] += f"\n[{section_name}]\n" * 27 + "".join(
        f"\n[{section_name}]\n{line}\n" for line in user_configuration
    )

    applied = apply_boot_config_patches(cpu_type, distribution, files)

    patched_config = files[distribution.config_file]
    headers = patched_config.count(f"[{section_name}]")
    assert headers == 1, f"a device in the field kept {headers} [{section_name}] headers, only the first is configured"
    for line in user_configuration:
        found = patched_config.splitlines().count(line)
        assert found == 1, f"merging the stray headers left {found} copies of the user configuration {line!r}"
        assert line in section_configuration(
            patched_config, section_name
        ), f"{line!r} was left outside [{section_name}], the user configuration stopped applying"
    assert any(applied.values()), "the boot files were repaired without asking for the restart that applies them"

    applied = apply_boot_config_patches(cpu_type, distribution, files)

    restarting = [name for name, wants_restart in applied.items() if wants_restart]
    assert not restarting, f"{restarting} did not converge on a repaired device, a reboot loop would follow"


def test_merging_board_sections_leaves_a_single_section_alone() -> None:
    config_content = ["[all]", "arm_boost=1", "", "[pi4]", "enable_uart=1", "", "[cm4]", "otg_mode=1"]
    untouched = config_content.copy()

    blueos_startup_update.boot_config_merge_duplicated_sections(config_content, "pi4")

    assert config_content == untouched, "a config.txt with one board section was rewritten, forcing a needless restart"


def test_merging_board_sections_keeps_the_order_the_firmware_applies() -> None:
    # A duplicate header reopens the same filter, so the firmware already reads the strays' lines
    # after the survivor's. Hoisting them above it would flip the effective value of any key the user
    # set under both headers, and two headers is what one boot on the bad release leaves behind
    config_content = ["[pi4]", "arm_freq=1500", "", "[pi4]", "arm_freq=1800"]

    blueos_startup_update.boot_config_merge_duplicated_sections(config_content, "pi4")

    headers = config_content.count("[pi4]")
    assert headers == 1, f"a device with two stray headers kept {headers} of them, the merge skipped the pair"
    settings = [line for line in config_content if line.startswith("arm_freq=")]
    assert settings == ["arm_freq=1500", "arm_freq=1800"], (
        f"the merge left the user configuration as {settings}: the firmware applies the last line of a "
        "filter, so the effective value changed while repairing the file"
    )
    (start, end) = blueos_startup_update.boot_config_get_or_append_section(config_content, "pi4")
    assert set(settings) <= set(config_content[start:end]), (
        f"the merged configuration landed outside [pi4] at {config_content[start:end]}, so the patches "
        "would not see it and would append their own copy on every boot"
    )


def test_appended_board_section_index_points_at_its_header() -> None:
    config_content = ["arm_boost=1"]

    (start, end) = blueos_startup_update.boot_config_get_or_append_section(config_content, "pi4")

    # An index past the header left the section empty and appended another one on the next boot,
    # so the overlays only ever landed one reboot late
    assert start < len(config_content) and config_content[start] == "[pi4]", (
        f"the appended section starts at index {start} of {len(config_content)} lines, which is not its header, "
        "so the overlays would land outside the section"
    )
    assert start < end <= len(config_content), f"the section bounds ({start}, {end}) cannot hold any configuration"
    assert blueos_startup_update.boot_config_get_or_append_section(config_content, "pi4") == (
        start,
        end,
    ), "looking the section up again did not find the one just appended"
    assert config_content.count("[pi4]") == 1, f"config.txt collected {config_content.count('[pi4]')} board sections"


def test_removing_a_section_that_is_not_there_changes_nothing() -> None:
    config_content = ["[all]", "arm_boost=1"]
    untouched = config_content.copy()

    blueos_startup_update.boot_config_remove_section(config_content, "pi4")

    assert config_content == untouched, "removing an absent section rewrote config.txt and asked for a restart"


def test_pi5_replaces_the_malformed_navigator_i2c_overlay() -> None:
    malformed = "dtoverlay=i2c3-pi5.baudrate=400000"
    written = "dtoverlay=i2c3-pi5,baudrate=400000"
    files = stock_files(BOOKWORM)
    files[BOOKWORM.config_file] += f"\n[pi5]\n{malformed}\n"

    apply_boot_config_patches(CpuType.PI5, BOOKWORM, files)

    section = section_configuration(files[BOOKWORM.config_file], "pi5")
    assert malformed not in section, "the firmware reads the dot as part of the overlay name and skips the line"
    assert section.count(written) == 1, f"the Navigator I2C bus would not come up: {section}"


@pytest.mark.parametrize("distribution", DISTRIBUTIONS)
def test_navigator_configuration_is_never_applied_to_a_pi3(distribution: Distribution) -> None:
    """A Navigator cannot be used on a Pi3, the hat expects a pinout the board does not have."""
    files = stock_files(distribution)

    # Reaching these at all takes a bad board detection, which has happened before, so neither may
    # write anything of its own accord
    patches = (blueos_startup_update.update_navigator_overlays, blueos_startup_update.update_dwc2)
    applied = apply_boot_config_patches(CpuType.PI3, distribution, files, patches=patches)

    assert not any(applied.values()), "a Pi3 was told to restart for configuration it cannot use"
    assert files == stock_files(distribution), "boot files were patched for a board without a Navigator"


@pytest.mark.parametrize("distribution", DISTRIBUTIONS)
def test_pi3_cleanup_keeps_distribution_sections(distribution: Distribution) -> None:
    """A Pi3 got Navigator sections it cannot use, and only those may be cleaned up."""
    files = stock_files(distribution)

    apply_boot_config_patches(CpuType.PI3, distribution, files, patches=(blueos_startup_update.clean_config_pi3,))

    patched_lines = files[distribution.config_file].splitlines()
    # A filter the firmware does not recognise evaluates to true rather than false, so a section of
    # a board newer than the running firmware is not merely useless on a Pi3, its contents are
    # applied. Only the filters a Pi3 answers to may survive the cleanup.
    pi3_filters = {"all", "pi3", "pi3+", "cm3", "cm3+"}
    remaining = {name.strip("[]") for name in section_names(files[distribution.config_file])}
    assert remaining <= pi3_filters, f"a Pi3 would apply the contents of {sorted(remaining - pi3_filters)}"
    assert section_names(files[distribution.config_file]).count("[all]") == section_names(
        distribution.stock_config
    ).count("[all]")
    # Configuration outside a board section applies to a Pi3 as much as to any other board
    for line in root_configuration(distribution.stock_config):
        assert line in patched_lines, f"{distribution.name} lost {line!r}"

    applied = apply_boot_config_patches(
        CpuType.PI3, distribution, files, patches=(blueos_startup_update.clean_config_pi3,)
    )

    assert not any(applied.values()), "the cleanup did not converge, a reboot loop would follow"


def boot_patches(cpu_type: CpuType) -> Tuple[Callable[[], bool], ...]:
    boot_patch_names = {"revert_update_dwc2", "clean_config_pi3", "navigator", "dwc2", "cgroups"}
    selected = blueos_startup_update.select_patches(cpu_type, HostOs.Trixie)
    return tuple(patch_function for name, patch_function in selected if name in boot_patch_names)


def test_trixie_boards_leave_each_others_sections_alone() -> None:
    """The same SD card moves between a Pi3, a Pi4 and a Pi5, each boot must keep the other boards' sections."""
    files = stock_files(TRIXIE)
    files[TRIXIE.config_file] += "\n[pi3]\ndtoverlay=uart1\n[all]\n\n[pi4]\ndtoverlay=uart3\n[all]\n"
    files[TRIXIE.config_file] = files[TRIXIE.config_file].replace("[pi5]\n", "[pi5]\ndtoverlay=uart3-pi5\n", 1)

    for cpu_type in (CpuType.PI5, CpuType.PI3, CpuType.PI4, CpuType.PI3, CpuType.PI4):
        apply_boot_config_patches(cpu_type, TRIXIE, files, boot_patches(cpu_type))
        assert section_configuration(files[TRIXIE.config_file], "pi3") == ["dtoverlay=uart1"]
        assert "dtoverlay=uart3" in section_configuration(files[TRIXIE.config_file], "pi4")
        assert "dtoverlay=uart3-pi5" in section_configuration(files[TRIXIE.config_file], "pi5")

    applied = apply_boot_config_patches(CpuType.PI4, TRIXIE, files, boot_patches(CpuType.PI4))
    assert not any(applied.values()), "swapping boards would reboot forever"


def test_trixie_boards_ignore_filter_headers_that_are_not_boards() -> None:
    files = stock_files(TRIXIE)
    files[TRIXIE.config_file] += "\n[HDMI:0]\ndtoverlay=vc4-kms-v3d,cma-128\n[gpio4=1]\ndtparam=audio=off\n[all]\n"

    for cpu_type in (CpuType.PI4, CpuType.PI5):
        apply_boot_config_patches(cpu_type, TRIXIE, files)
        assert "dtoverlay=vc4-kms-v3d,cma-128" in section_configuration(files[TRIXIE.config_file], "HDMI:0")

    applied = apply_boot_config_patches(CpuType.PI4, TRIXIE, files)
    assert not any(applied.values())


def test_bcm28xx_enables_the_peripherals_a_pi3_needs() -> None:
    # Pi zero/1/2/3 have no startup patch to cross-check this script against, so these lines
    # are the only description of what the onboard peripherals need
    deletions, insertions = install_script_configuration("install/boards/bcm_28xx.sh")

    assert sorted(insertions) == [
        # one empty dtoverlay= opens the block and one closes it
        blueos_startup_update.BOOT_CONFIG_END_OVERLAY_SCOPE,
        blueos_startup_update.BOOT_CONFIG_END_OVERLAY_SCOPE,
        "dtoverlay=spi1-3cs",
        "dtoverlay=uart1",
        "dtparam=i2c_arm=on",
        "dtparam=spi=on",
    ], f"bcm_28xx.sh no longer enables I2C, SPI and UART on a Pi3: {sorted(insertions)}"
    assert (
        insertions[-1] == blueos_startup_update.BOOT_CONFIG_END_OVERLAY_SCOPE
    ), "the block ends with an overlay, so a dtparam written below it goes to that overlay"
    assert "^dtoverlay=$" in deletions, "the empty dtoverlay= is written but never cleaned out first"
    for insertion in insertions:
        if insertion == blueos_startup_update.BOOT_CONFIG_END_OVERLAY_SCOPE:
            continue
        assert any(
            deletion in insertion for deletion in deletions
        ), f"{insertion!r} is written but never cleaned out first, so reinstalling would stack duplicates"


@pytest.mark.parametrize("script_name", sorted(NAVIGATOR_INSTALL_SCRIPTS.values()))
def test_install_scripts_insert_below_the_first_board_section(script_name: str, tmp_path: Path) -> None:
    section_name = install_script_section(script_name)
    content = (REPOSITORY_PATH / script_name).read_text(encoding="utf-8")
    lookup = next((line for line in content.splitlines() if line.startswith("line_number=")), None)
    assert lookup, f"{script_name} no longer looks up where to insert the Navigator configuration"

    # Devices on the release that appended a board section on every boot carry a run of stray
    # headers. One line number per match makes every insertion `sed` fail, and the deletions have
    # already run by then, so the board is left with no configuration at all and the script exits 0.
    config_file = tmp_path / "config.txt"
    config_file.write_text(f"[all]\n[{section_name}]\n\n[{section_name}]\n", encoding="utf-8")
    result = subprocess.run(
        ["bash", "-c", f'CONFIG_FILE="{config_file}"\n{lookup}\nprintf "%s" "$line_number"'],
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout == "2", (
        f"{script_name} resolved the insertion point to {result.stdout!r} on a config.txt carrying stray "
        f"[{section_name}] headers, so reinstalling would strip the Navigator configuration and report success"
    )


@pytest.mark.parametrize("script_name", BOOT_FILE_INSTALL_SCRIPTS)
@pytest.mark.parametrize("layout, expected", BOOT_LAYOUTS)
def test_install_scripts_probe_selects_the_real_boot_partition(
    script_name: str, layout: Dict[str, Dict[str, str]], expected: Optional[str], tmp_path: Path
) -> None:
    probe = boot_path_probe((REPOSITORY_PATH / script_name).read_text(encoding="utf-8"))
    assert probe, f"{script_name} no longer probes for the boot partition, /boot may be an inert Bookworm stub"

    # A Pi5 is newer than Bullseye, so boot files at /boot are never its boot partition
    if expected == "boot" and script_name in (NAVIGATOR_INSTALL_SCRIPTS[CpuType.PI5], MULTI_BOARD_INSTALL_SCRIPT):
        expected = None

    for directory, boot_files in layout.items():
        (tmp_path / directory).mkdir(parents=True, exist_ok=True)
        for name, content in boot_files.items():
            (tmp_path / directory / name).write_text(content, encoding="utf-8")

    # The sibling test guarantees the probe is the only place naming /boot, so remapping that
    # literal onto a fake root is safe, and running it under bash keeps any branch shape working
    result = subprocess.run(
        ["bash", "-c", f'{probe.replace("/boot", f"{tmp_path}/boot")}\nprintf "%s" "$BOOT_PATH"'],
        capture_output=True,
        text=True,
        check=False,
    )
    resolved = result.stdout.replace(str(tmp_path), "") or "nothing"

    if expected is None:
        assert result.returncode != 0, (
            f"{script_name} resolved BOOT_PATH to {resolved} with no boot partition mounted, so the install "
            "would configure a plain text file and still report success"
        )
        return
    assert result.returncode == 0, f"{script_name} refused a valid boot partition: {result.stderr.strip()}"
    assert result.stdout == f"{tmp_path}/{expected}", (
        f"{script_name} resolved BOOT_PATH to {resolved} instead of /{expected}, so the Navigator "
        "configuration would never reach the boot partition"
    )


@pytest.mark.parametrize("script_name", ALL_INSTALL_SCRIPTS)
def test_install_scripts_reach_boot_files_only_through_boot_path(script_name: str) -> None:
    content = (REPOSITORY_PATH / script_name).read_text(encoding="utf-8")
    code = "\n".join(re.sub(r"\s+#.*$", "", line) for line in content.splitlines() if not line.lstrip().startswith("#"))
    probe = boot_path_probe(code)

    # Bookworm keeps the boot partition at /boot/firmware and leaves plain text stubs at /boot, so
    # every boot file has to be reached through BOOT_PATH rather than a hardcoded prefix. Only the
    # probe that decides which layout this is may name a path directly.
    outside_probe = code.replace(probe, "") if probe else code
    hardcoded = sorted(set(re.findall(r"/boot[\w./$-]*", outside_probe)))
    assert not hardcoded, f"{script_name} reaches boot files without BOOT_PATH: {hardcoded}"


def test_image_build_checks_what_the_install_scripts_write() -> None:
    # An install script that configures a stub still exits 0, so the built image is the only place
    # the mistake shows. That check only runs on the upstream repository, where nobody reads it
    # until a release ships, so it stopping matching the install scripts has to fail here instead.
    workflow = WORKFLOW_PATH.read_text(encoding="utf-8")
    # A board section header starts the lines the image has to hold in that section
    written: Dict[Tuple[str, str], List[str]] = {}
    for board in ("bcm_27xx", "bcm_2712"):
        script_name = f"install/boards/{board}.sh"
        written[(board, install_script_section(script_name))] = install_script_configuration(script_name)[1]
    for section_name, lines in multi_board_sections().items():
        written[("bcm_multi", section_name)] = lines

    checked = []
    for board, words in re.findall(r"^\s*(bcm_\w+)\)\n(?:[^\n]*\n)*?\s*EXPECTED=\((.*?)\)", workflow, re.MULTILINE):
        section_name = ""
        for line in bash_words(words):
            if line.startswith("["):
                section_name = line.strip("[]")
                assert (board, section_name) in written, f"{board} does not write a [{section_name}] section"
                checked.append((board, section_name))
            else:
                assert line in written[(board, section_name)], f"{board} does not write {line!r}"

    assert sorted(checked) == sorted(written), f"{sorted(written)} are built as images, {sorted(checked)} are checked"

    # cmdline.txt is reached through a path of its own, so it is checked separately, and every board
    # script writes the same two things to it whether or not a Navigator can be used with the board
    for configuration in ("cgroup_enable=memory", "console=serial"):
        assert f'"{configuration}" /mnt/piboot/cmdline.txt' in workflow, f"the image is not checked for {configuration}"
        for script_name in BOOT_FILE_INSTALL_SCRIPTS:
            content = (REPOSITORY_PATH / script_name).read_text(encoding="utf-8")
            assert configuration in content, f"{script_name} no longer writes {configuration!r}"


@pytest.mark.parametrize("boot_file", ["config.txt", "cmdline.txt"])
def test_startup_patches_prefer_the_bookworm_boot_partition(boot_file: str) -> None:
    source = MODULE_PATH.read_text(encoding="utf-8")

    # On Bookworm both paths exist, but /boot holds a plain text stub, so it may only ever be the
    # fallback of the two.
    candidates = re.findall(rf'"(/boot[^"]*{re.escape(boot_file)})"', source)
    assert candidates == [f"/boot/firmware/{boot_file}", f"/boot/{boot_file}"]


def fake_host_run_command(host_files: Dict[str, str]) -> Callable[..., "subprocess.CompletedProcess[str]"]:
    """A run_command that answers the patcher's own probe from a fake host, so the guard is exercised
    as written instead of against a stubbed return value."""

    def run_command(command: str, _check: bool = True, _log_output: bool = True) -> "subprocess.CompletedProcess[str]":
        match = re.fullmatch(r'head -n 1 "(?P<path>[^"]+)"', command)
        assert match, f"the guard ran an unexpected command on the host: {command}"
        lines = host_files.get(match["path"], "").splitlines()
        return subprocess.CompletedProcess(command, 0, stdout=f"{lines[0]}\n" if lines else "", stderr="")

    return run_command


def locate_boot_file_on_host(host_files: Dict[str, str], candidates: List[str]) -> Optional[str]:
    located = next((path for path in candidates if path in host_files), None)
    with patch.object(blueos_startup_update, "locate_file", lambda _candidates: located):
        with patch.object(blueos_startup_update, "run_command", fake_host_run_command(host_files)):
            return blueos_startup_update.locate_boot_file(candidates)


def test_equivalent_link_detection_follows_the_inode(tmp_path: Path) -> None:
    # is_same_file() leans on `-ef`, so its answer is only as good as what bash does for the states
    # a resolv conf bind can be in on a host. Pinning them here keeps the patch from drifting into
    # either rebuilding a bind that is fine or trusting one that has gone stale.
    live = tmp_path / "resolv.conf"
    bind = tmp_path / "resolv.conf.host"
    live.write_text("nameserver 192.0.2.1\n", encoding="utf-8")

    def same_file() -> bool:
        result = subprocess.run(["bash", "-c", f"[ '{bind}' -ef '{live}' ]"], capture_output=True, check=False)
        return result.returncode == 0

    assert not same_file(), "a bind that does not exist yet has to count as missing"

    os.symlink(live, bind)
    assert same_file(), "a symlink the init system manages already serves as the bind"

    bind.unlink()
    os.link(live, bind)
    assert same_file(), "a hard link is the bind this patch creates, so it has to be recognised"

    # resolvconf replaces the file by rename, which leaves an existing bind on the previous inode.
    # Missing that would leave the container reading a file the host no longer updates.
    replacement = tmp_path / "resolv.conf.new"
    replacement.write_text("nameserver 198.51.100.7\n", encoding="utf-8")
    os.replace(replacement, live)
    assert not same_file(), "a bind left on the previous inode has to be rebuilt"

    bind.unlink()
    os.symlink(tmp_path / "gone", bind)
    assert not same_file(), "a dangling symlink has to count as missing"


def test_dns_patch_leaves_an_equivalent_link_alone() -> None:
    # The bind only has to point at the live resolv conf. On a host that manages it with a symlink
    # the link count stays at one, so a count-based check rebuilt it every boot and reported a
    # restart every boot. Driving the real patch proves the equivalence check is what decides.
    commands: List[str] = []
    equivalent: Set[str] = set()

    def run_command(command: str, _check: bool = True, _log_output: bool = True) -> "subprocess.CompletedProcess[str]":
        commands.append(command)
        match = re.fullmatch(r"\[ '(?P<dest>[^']+)' -ef '(?P<src>[^']+)' \]", command)
        if not match:
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(command, 0 if match["dest"] in equivalent else 1, stdout="", stderr="")

    def apply(host_points_bind_at_live_file: bool) -> bool:
        equivalent.clear()
        commands.clear()
        if host_points_bind_at_live_file:
            equivalent.add("/etc/resolv.conf.host")
        with patch.object(blueos_startup_update, "run_command", run_command):
            return blueos_startup_update.create_dns_conf_host_link()

    assert apply(True) is False, (
        "a bind that already points at the live file reports a restart, so every boot rebuilds it and "
        "reboots the board again"
    )
    assert not any("ln " in command for command in commands), "an equivalent bind was rebuilt instead of left alone"

    assert apply(False) is True, "a missing bind has to be patched, or the bind never gets created"
    assert any("ln " in command for command in commands), "a missing bind was reported without being created"


@pytest.mark.parametrize("boot_file", ["config.txt", "cmdline.txt"])
def test_startup_patcher_refuses_the_bookworm_boot_stub(boot_file: str) -> None:
    # When /boot/firmware is not mounted on a Bookworm host, find(1) settles on the /boot stub. The
    # install scripts refuse it by its marker; the patcher has to as well, or it writes the board
    # section into a file the firmware never reads, reboots, and finds its own work in place forever.
    candidates = [f"/boot/firmware/{boot_file}", f"/boot/{boot_file}"]
    at_boot = f"/boot/{boot_file}"

    assert locate_boot_file_on_host({at_boot: BOOT_STUBS[boot_file]}, candidates) is None

    # A real config.txt at /boot is a Bullseye boot partition, not a stub, and has to be accepted
    assert locate_boot_file_on_host({at_boot: BULLSEYE_STOCK_CONFIG_TXT}, candidates) == at_boot

    # The marker in a comment does not make a mounted boot partition a stub. Refusing it would leave
    # the board with no overlays, no cgroups and no OTG ethernet while main() still reported success,
    # which is the very bug this guard exists to prevent
    managed = f"# DO NOT EDIT THIS FILE - it is managed by provisioning\n{BULLSEYE_STOCK_CONFIG_TXT}"
    assert locate_boot_file_on_host({at_boot: managed}, candidates) == at_boot


def test_startup_patcher_resolves_both_boot_files_through_the_stub_guard() -> None:
    # The guard only protects the board if main() resolves through it. Reverting these two call sites
    # to locate_file reproduces the original bug verbatim, so pin them by driving main() itself.
    host_files = {f"/boot/{name}": stub for name, stub in BOOT_STUBS.items()}

    with patch.object(blueos_startup_update, "locate_file", lambda candidates: candidates[-1]), patch.object(
        blueos_startup_update, "run_command", fake_host_run_command(host_files)
    ), patch.object(blueos_startup_update, "run_command_is_working", lambda: False), patch.object(
        blueos_startup_update, "BOOT_LOOP_DETECTOR", "/tmp/a-boot-loop-detector-that-is-not-there"
    ), patch.object(
        blueos_startup_update, "config_file", None
    ), patch.object(
        blueos_startup_update, "cmdline_file", None
    ), patch.dict(
        os.environ, {"GIT_DESCRIBE_TAGS": "1.4.0-1-gabcdef0"}
    ):
        assert blueos_startup_update.main() == 0

        resolved_files = [
            ("config.txt", blueos_startup_update.config_file),
            ("cmdline.txt", blueos_startup_update.cmdline_file),
        ]
        for name, resolved in resolved_files:
            assert resolved is None, (
                f"main() resolved {name} to {resolved!r} on a host whose boot partition is not mounted, so the "
                "board section goes into a file the firmware never reads and the Navigator never appears"
            )


@pytest.mark.parametrize("distribution, cpu_type", NAVIGATOR_BOARDS)
def test_overlay_that_is_not_compiled_is_not_configured(distribution: Distribution, cpu_type: CpuType) -> None:
    with_overlays = stock_files(distribution)
    apply_boot_config_patches(cpu_type, distribution, with_overlays)
    without_overlays = stock_files(distribution)
    apply_boot_config_patches(cpu_type, distribution, without_overlays, overlay_compiled=False)

    skipped = [f"dtoverlay={name}" for name in blueos_startup_update.INSTALL_ONLY_OVERLAYS]
    expected = [line for line in with_overlays[distribution.config_file].splitlines() if line not in skipped]
    assert without_overlays[distribution.config_file].splitlines() == expected


NM_CONF = "/etc/NetworkManager/NetworkManager.conf"
NM_BACKUP = f"{NM_CONF}.before_networkmanager_fix.bak"
NM_EXISTS_CMD = f"sudo test -f {NM_CONF}"
NM_READ_CMD = f"sudo cat {NM_CONF}"
NM_READ_ONLY = [NM_EXISTS_CMD, NM_READ_CMD]


def configure_network_manager_on(
    existing: Optional[str], write_fails: bool = False, backup_fails: bool = False, read_fails: bool = False
) -> Tuple[bool, List[str]]:
    commands: List[str] = []

    def run_command(command: str, **_kwargs: Any) -> "subprocess.CompletedProcess[str]":
        commands.append(command)
        if command == NM_EXISTS_CMD:
            return subprocess.CompletedProcess(command, 0 if existing is not None else 1, "", "")
        if command == NM_READ_CMD:
            if existing is None or read_fails:
                return subprocess.CompletedProcess(command, 1, "", "cat: permission denied")
            return subprocess.CompletedProcess(command, 0, existing, "")
        failed = (write_fails and "sudo tee" in command) or (backup_fails and command.startswith("sudo cp"))
        return subprocess.CompletedProcess(command, 1 if failed else 0, "", "boom" if failed else "")

    with patch.object(blueos_startup_update, "run_command", run_command):
        changed = blueos_startup_update.configure_network_manager()
    assert len([command for command in commands if "sudo tee" in command]) <= 1
    return changed, commands


def written_content(commands: List[str]) -> str:
    writes = [command for command in commands if "sudo tee" in command]
    if not writes:
        return ""
    words = shlex.split(writes[0])
    assert words[:2] == ["printf", "%s"]
    assert words[3:] == ["|", "sudo", "tee", NM_CONF]
    return words[2]


def backups(commands: List[str]) -> List[str]:
    return [command for command in commands if command.startswith("sudo cp")]


def test_missing_network_manager_conf_writes_template_with_valid_device_specs() -> None:
    changed, commands = configure_network_manager_on(None)

    assert changed
    assert "unmanaged-devices=interface-name:eth0;interface-name:usb0" in written_content(commands)
    assert not backups(commands)


def test_network_manager_conf_that_exists_but_cannot_be_read_is_not_overwritten() -> None:
    messages: List[str] = []
    sink_id = blueos_startup_update.logger.add(
        lambda message: messages.append(str(message)), filter=lambda record: record["level"].name == "ERROR"
    )
    try:
        changed, commands = configure_network_manager_on(
            "[main]\ndns=none\n[keyfile]\nunmanaged-devices=interface:eth0\n", read_fails=True
        )
    finally:
        blueos_startup_update.logger.remove(sink_id)

    assert not changed
    assert commands == NM_READ_ONLY
    assert any("Unable to read" in message and "leaving it unchanged" in message for message in messages)


def test_network_manager_conf_with_the_old_device_specs_is_fixed_after_a_backup() -> None:
    changed, commands = configure_network_manager_on(
        "[main]\ndns=none\n\n[keyfile]\nunmanaged-devices=interface:eth0;interface:usb0\n"
    )
    written = written_content(commands)

    assert changed
    assert "unmanaged-devices=interface-name:eth0;interface-name:usb0" in written
    assert "interface:" not in written
    assert backups(commands) == [f"sudo cp {NM_CONF} {NM_BACKUP}"]
    assert commands.index(backups(commands)[0]) < commands.index(next(c for c in commands if "sudo tee" in c))


def warnings_while_configuring_network_manager(
    existing: Optional[str], write_fails: bool = False, raises: Optional[Type[Exception]] = None
) -> List[str]:
    messages: List[str] = []
    sink_id = blueos_startup_update.logger.add(
        lambda message: messages.append(str(message)), filter=lambda record: record["level"].name == "WARNING"
    )
    try:
        if raises:
            with pytest.raises(raises):
                configure_network_manager_on(existing)
        else:
            configure_network_manager_on(existing, write_fails=write_fails)
    finally:
        blueos_startup_update.logger.remove(sink_id)
    return messages


@pytest.mark.parametrize(
    "existing",
    [
        "[main]\ndns=none\n[keyfile]\nunmanaged-devices=interface:eth0",
        "[keyfile]\nunmanaged-devices=interface:eth0\n",
    ],
    ids=["early_return_branch", "configparser_fallback_branch"],
)
def test_network_manager_conf_migration_warns_once_about_the_restart_and_the_backup(existing: str) -> None:
    messages = warnings_while_configuring_network_manager(existing)

    assert len(messages) == 1
    assert "Migrated" in messages[0]
    assert "restart" in messages[0]
    assert NM_BACKUP in messages[0]


def test_network_manager_conf_migration_does_not_warn_when_the_write_fails() -> None:
    existing = "[main]\ndns=none\n[keyfile]\nunmanaged-devices=interface:eth0"

    assert not warnings_while_configuring_network_manager(existing, write_fails=True)
    assert not warnings_while_configuring_network_manager(
        "[keyfile]\nunmanaged-devices=interface:eth0", write_fails=True
    )


def test_network_manager_conf_migration_does_not_warn_when_the_conf_cannot_be_parsed() -> None:
    existing = "[main]\ndns=none\ndns=none\n[keyfile]\nunmanaged-devices=interface:eth0\n"

    assert not warnings_while_configuring_network_manager(existing, raises=configparser.DuplicateOptionError)


@pytest.mark.parametrize("existing", [None, "[main]\ndns=none\n[keyfile]\nunmanaged-devices=interface-name:eth0"])
def test_network_manager_conf_without_an_old_device_spec_does_not_warn(existing: Optional[str]) -> None:
    assert not warnings_while_configuring_network_manager(existing)


def test_network_manager_conf_with_the_right_device_specs_is_left_alone() -> None:
    changed, commands = configure_network_manager_on(
        "[main]\ndns=none\n\n[keyfile]\nunmanaged-devices=interface-name:eth0;interface-name:usb0\n"
    )

    assert not changed
    assert commands == NM_READ_ONLY


@pytest.mark.parametrize("existing", [None, "[main]\ndns=none\n\n[keyfile]\nunmanaged-devices=interface:eth0\n"])
def test_network_manager_conf_that_cannot_be_written_does_not_ask_for_a_restart(existing: Optional[str]) -> None:
    changed, _ = configure_network_manager_on(existing, write_fails=True)

    assert not changed


def test_network_manager_conf_is_still_written_when_the_backup_fails() -> None:
    changed, commands = configure_network_manager_on(
        "[main]\ndns=none\n\n[keyfile]\nunmanaged-devices=interface:eth0\n", backup_fails=True
    )

    assert changed
    assert backups(commands)
    assert "interface-name:eth0" in written_content(commands)


def test_network_manager_conf_migration_only_changes_the_unmanaged_devices_line() -> None:
    existing = (
        "# managed by the user\n[main]\nPlugins=ifupdown,keyfile\nDNS=none\n\n"
        "[keyfile]\n# do not touch\nunmanaged-devices = interface:eth0;interface:usb0;interface-name:wlan1\n"
    )
    expected = existing.replace(
        "devices = interface:eth0;interface:usb0;", "devices = interface-name:eth0;interface-name:usb0;"
    )

    changed, commands = configure_network_manager_on(existing)

    assert changed
    assert written_content(commands) == expected


def test_network_manager_conf_migration_keeps_a_missing_trailing_newline() -> None:
    changed, commands = configure_network_manager_on("[main]\ndns=none\n[keyfile]\nunmanaged-devices=interface:eth0")

    assert changed
    assert written_content(commands) == "[main]\ndns=none\n[keyfile]\nunmanaged-devices=interface-name:eth0"


def test_network_manager_conf_with_old_device_specs_and_no_dns_gets_both_fixes() -> None:
    changed, commands = configure_network_manager_on("[keyfile]\nunmanaged-devices=interface:eth0\n")
    written = written_content(commands)

    assert changed
    assert "interface-name:eth0" in written
    assert "interface:" not in written
    assert "dns=none" in written
    assert backups(commands)


def test_network_manager_conf_with_a_single_quote_is_passed_through_verbatim() -> None:
    changed, commands = configure_network_manager_on("[device]\nwifi.note=it's here\n")

    assert changed
    assert written_content(commands) == (
        "[device]\nwifi.note=it's here\n\n"
        "[main]\ndns=none\n\n"
        "[keyfile]\nunmanaged-devices=interface-name:eth0;interface-name:usb0\n\n"
    )


def test_network_manager_conf_with_a_percent_sign_is_passed_through_verbatim() -> None:
    changed, commands = configure_network_manager_on("[main]\nplugins=ifupdown,keyfile\n\n[device]\nwifi.foo=100%\n")

    assert changed
    assert written_content(commands) == (
        "[main]\nplugins=ifupdown,keyfile\ndns=none\n\n"
        "[device]\nwifi.foo=100%\n\n"
        "[keyfile]\nunmanaged-devices=interface-name:eth0;interface-name:usb0\n\n"
    )


# NetworkManager keys are case-sensitive, so a miscased key is ignored by NM and left alone here (existing behavior).
def test_network_manager_conf_keys_are_case_sensitive_for_the_migration() -> None:
    changed, commands = configure_network_manager_on(
        "[main]\ndns=none\n\n[keyfile]\nUnmanaged-Devices=interface:eth0\n"
    )

    assert not changed
    assert commands == NM_READ_ONLY


PATCHES_FOR_EVERY_HOST = [
    "startup",
    "userdata",
    "nginx",
    "dns",
    "ssh",
    "noIPV6",
    "cgroups",
    "dhcpcd_wait",
]
PATCHES_FOR_CPU = {
    CpuType.PI3: ["revert_update_dwc2", "clean_config_pi3"],
    CpuType.PI4: ["navigator", "dwc2", "i2c4"],
    CpuType.PI5: ["navigator", "dwc2", "i2c4"],
    CpuType.Other: [],
}
PATCHES_FOR_OS = {
    HostOs.Bullseye: [],
    HostOs.Bookworm: ["wpa", "networkmanager"],
    HostOs.Trixie: ["networkmanager"],
    HostOs.Other: [],
}


@pytest.mark.parametrize("host_os", PATCHES_FOR_OS)
@pytest.mark.parametrize("host_cpu", PATCHES_FOR_CPU)
def test_select_patches_by_host(host_cpu: CpuType, host_os: HostOs) -> None:
    selected = [name for name, _ in blueos_startup_update.select_patches(host_cpu, host_os)]
    common = list(PATCHES_FOR_EVERY_HOST)
    if host_os != HostOs.Trixie:
        common.insert(PATCHES_FOR_EVERY_HOST.index("noIPV6") + 1, "swap")
    for_cpu = list(PATCHES_FOR_CPU[host_cpu])
    if host_os == HostOs.Trixie and host_cpu == CpuType.PI3:
        for_cpu = []
    assert selected == common + for_cpu + PATCHES_FOR_OS[host_os]


def run_ipv6_patch(host_os: HostOs, files: Dict[str, str]) -> Tuple[bool, Dict[str, str]]:
    def fake_load_file(path: str) -> str:
        if path not in files:
            raise blueos_startup_update.HostFileError(f"Failed to read {path}")
        return files[path]

    def fake_save_file(path: str, content: str, _backup_identifier: str) -> None:
        files[path] = content

    with patch.object(blueos_startup_update, "load_file", fake_load_file), patch.object(
        blueos_startup_update, "save_file", fake_save_file
    ), patch.object(blueos_startup_update, "get_host_os", lambda: host_os):
        return blueos_startup_update.ensure_ipv6_disabled(), files


def test_ipv6_is_disabled_through_sysctl_d_on_trixie() -> None:
    needs_restart, files = run_ipv6_patch(HostOs.Trixie, {"/etc/sysctl.conf": ""})
    assert needs_restart
    assert files["/etc/sysctl.d/99-blueos.conf"].split() == [
        "net.ipv6.conf.all.disable_ipv6=1",
        "net.ipv6.conf.default.disable_ipv6=1",
        "net.ipv6.conf.lo.disable_ipv6=1",
    ]
    assert files["/etc/sysctl.conf"] == ""
    assert not run_ipv6_patch(HostOs.Trixie, files)[0], "the patch did not converge"


def test_ipv6_sysctl_conf_stays_required_before_trixie() -> None:
    with pytest.raises(blueos_startup_update.HostFileError):
        run_ipv6_patch(HostOs.Bookworm, {})
    needs_restart, files = run_ipv6_patch(HostOs.Bookworm, {"/etc/sysctl.conf": ""})
    assert needs_restart and "/etc/sysctl.d/99-blueos.conf" not in files


def provision_script_heredoc(tag: str) -> str:
    provision_script = (REPOSITORY_PATH / "deploy/pimod/provision_trixie.sh").read_text(encoding="utf-8")
    heredoc = re.search(rf"<< '{tag}'\n(.*?)\n{tag}\n", provision_script, re.DOTALL)
    assert heredoc, f"provision_trixie.sh no longer writes the {tag} file"
    return heredoc.group(1) + "\n"


def test_image_provisioning_writes_the_network_manager_template() -> None:
    assert provision_script_heredoc("CONF") == blueos_startup_update.NETWORK_MANAGER_CONF_TEMPLATE


def test_image_provisioning_writes_what_the_ipv6_patch_requires() -> None:
    _, files = run_ipv6_patch(HostOs.Trixie, {})
    assert provision_script_heredoc("SYSCTL").split() == files["/etc/sysctl.d/99-blueos.conf"].split()
    needs_restart, _ = run_ipv6_patch(
        HostOs.Trixie, {"/etc/sysctl.d/99-blueos.conf": provision_script_heredoc("SYSCTL")}
    )
    assert not needs_restart, "the image would reboot once on its first boot"


# Output of `apt-get -s purge` in a debian:trixie container. A simulated purge prints Purg, a simulated remove Remv
APT_SIMULATED_PURGE = """Reading package lists...
The following packages will be REMOVED:
  cloud-init* rpi-cloud-init-mods*
0 upgraded, 0 newly installed, 2 to remove and 0 not upgraded.
Purg cloud-init [25.1-1]
Purg rpi-cloud-init-mods [1.0]
"""


@pytest.mark.parametrize(
    "simulation, unexpected",
    [
        (APT_SIMULATED_PURGE, ""),
        (APT_SIMULATED_PURGE + "Purg netplan.io [1.1]\n", "netplan.io"),
        (APT_SIMULATED_PURGE.replace("Purg", "Remv") + "Remv netplan.io [1.1]\n", "netplan.io"),
        ("Reading package lists...\n", ""),
    ],
)
def test_image_provisioning_purge_guard_reads_what_apt_prints(simulation: str, unexpected: str) -> None:
    script = (REPOSITORY_PATH / "deploy/pimod/provision_trixie.sh").read_text(encoding="utf-8")
    function = re.search(r"^unexpected_removals\(\) \{\n.*?^\}\n", script, re.DOTALL | re.MULTILINE)
    assert function, "provision_trixie.sh no longer checks what the purge removes"
    result = subprocess.run(
        ["bash", "-c", f"{function.group(0)}\nunexpected_removals"],
        input=simulation,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == unexpected
