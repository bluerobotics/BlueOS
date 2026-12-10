import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import patch

import pytest
from commonwealth.utils.general import CpuType, HostOs
from test_blueos_startup_update import (
    BOOKWORM,
    BULLSEYE,
    NAVIGATOR_INSTALL_SCRIPTS,
    REPOSITORY_PATH,
    Distribution,
    apply_boot_config_patches,
    blueos_startup_update,
    stock_files,
)

# The boards the CI builds images for. A Pi3 runs the Pi4 image, and the startup update then removes the
# [pi4] section it does not need, so its first boot is not covered here.
BOARD_SCRIPTS = NAVIGATOR_INSTALL_SCRIPTS

# Where the serial step of each board script ends. bcm_2712.sh has no later marker: its last lines edit only
# CMDLINE_FILE, so the step runs to the end of the script on purpose.
SERIAL_STEP_END = {
    CpuType.PI4: "# Update raspberry pi firmware",
    CpuType.PI5: None,
}

STOCK_SYSCTL_CONF = """# /etc/sysctl.conf - Configuration file for setting system variables
#kernel.domainname = example.com
#net.ipv4.ip_forward=1
#net.ipv6.conf.all.forwarding=1
#net.ipv6.conf.all.accept_redirects = 0
"""

STOCK_DPHYS_SWAPFILE = "# /etc/dphys-swapfile\n#CONF_SWAPFILE=/var/swap\nCONF_SWAPSIZE=100\n#CONF_SWAPFACTOR=2\n"

STOCK_WPA_SERVICE = """[Unit]
Description=WPA supplicant
Before=network.target

[Service]
Type=dbus
BusName=fi.w1.wpa_supplicant1
ExecStart=/sbin/wpa_supplicant -u -s -O /run/wpa_supplicant

[Install]
WantedBy=multi-user.target
"""

STOCK_NETWORK_MANAGER_CONF = """[main]
plugins=ifupdown,keyfile

[ifupdown]
managed=false

[device]
wifi.scan-rand-mac-address=no
"""

# Files the base image ships before the BlueOS install scripts run, by distribution
STOCK_HOST_FILES = {
    "bullseye": {
        "/etc/os-release": "VERSION_CODENAME=bullseye\n",
        "/etc/sysctl.conf": STOCK_SYSCTL_CONF,
        "/etc/dphys-swapfile": STOCK_DPHYS_SWAPFILE,
    },
    "bookworm": {
        "/etc/os-release": "VERSION_CODENAME=bookworm\n",
        "/etc/sysctl.conf": STOCK_SYSCTL_CONF,
        "/etc/dphys-swapfile": STOCK_DPHYS_SWAPFILE,
        "/lib/systemd/system/wpa_supplicant.service": STOCK_WPA_SERVICE,
        "/etc/NetworkManager/NetworkManager.conf": STOCK_NETWORK_MANAGER_CONF,
    },
}

HOST_CONFIG_START = 'echo "Configuring the host files that blueos_startup_update patches."'
HOST_CONFIG_END = 'echo "Host files configured."'

FIRST_BOOT_IMAGES = [
    pytest.param(distribution, cpu_type, id=f"{distribution.name}-{cpu_type.name}")
    for distribution in (BULLSEYE, BOOKWORM)
    for cpu_type in distribution.cpu_types
    if cpu_type in BOARD_SCRIPTS
]


def script_part(script_name: str, start: str, end: Optional[str]) -> str:
    content = (REPOSITORY_PATH / script_name).read_text(encoding="utf-8")
    if start not in content:
        # An install script without the step leaves the stock file, and the test reports what the patch then does
        return ""
    part = content[content.index(start) :]
    if end is None:
        return part
    assert end in part, f"{script_name} has no end marker {end!r}: the step would run to the end of the script"
    return part[: part.index(end)]


def image_files(distribution: Distribution, cpu_type: CpuType, root: Path, runs: int = 1) -> Dict[str, str]:
    """Run what the install scripts write to the host files, in bash, on the stock files of the base image."""
    files = {**stock_files(distribution), **STOCK_HOST_FILES[distribution.name]}
    for path, content in files.items():
        (root / path.lstrip("/")).parent.mkdir(parents=True, exist_ok=True)
        (root / path.lstrip("/")).write_text(content, encoding="utf-8")

    board_script = BOARD_SCRIPTS[cpu_type]
    steps = [
        script_part(board_script, 'echo "- Enable I2C, SPI and UART."', 'if [ -f "/etc/modules" ]'),
        script_part(board_script, 'echo "- Configure serial."', SERIAL_STEP_END[cpu_type]),
    ] + [script_part("install/install.sh", HOST_CONFIG_START, HOST_CONFIG_END)] * runs
    # The scripts name the host paths directly, so they are remapped onto the fake root
    script = 'CONFIG_FILE="$1"\nCMDLINE_FILE="$2"\nsudo() { "$@"; }\n' + "\n".join(steps).replace(
        "/etc/", f"{root}/etc/"
    ).replace("/lib/systemd/", f"{root}/lib/systemd/")
    subprocess.run(
        [
            "bash",
            "-ec",
            script,
            "bash",
            root / distribution.config_file.lstrip("/"),
            root / distribution.cmdline_file.lstrip("/"),
        ],
        check=True,
        capture_output=True,
    )
    # A path written into a file went through the same remapping
    return {path: (root / path.lstrip("/")).read_text(encoding="utf-8").replace(str(root), "") for path in files}


# Patches that select_patches() picks and this test does not run, by patch name, with the reason. Every other
# patch runs, so a patch that select_patches() gains and that asks for a restart fails the test.
PATCHES_NOT_RUN = {
    "startup": "startup.json comes from the bootstrap image, not from the host files this test builds",
    "dns": "the relink tests in test_blueos_startup_update.py cover it; no device ran it on a Bullseye first boot",
    "userdata": "never asks for a restart",
    "nginx": "never asks for a restart",
    "ssh": "never asks for a restart",
    "dhcpcd_wait": "never asks for a restart",
    "i2c4": "never asks for a restart",
}


def selected_patches(distribution: Distribution, cpu_type: CpuType) -> List[Tuple[str, Any]]:
    host_os = HostOs[distribution.name.capitalize()]
    return blueos_startup_update.select_patches(cpu_type, host_os)


def patches_of_the_first_boot(distribution: Distribution, cpu_type: CpuType) -> Tuple[Any, ...]:
    return tuple(fn for name, fn in selected_patches(distribution, cpu_type) if name not in PATCHES_NOT_RUN)


def test_patches_not_run_are_still_selected() -> None:
    selected = {
        name
        for distribution, cpu_type in (p.values for p in FIRST_BOOT_IMAGES)
        for name, _ in selected_patches(distribution, cpu_type)
    }
    assert set(PATCHES_NOT_RUN) <= selected, f"PATCHES_NOT_RUN lists {sorted(set(PATCHES_NOT_RUN) - selected)}"


@pytest.mark.parametrize("distribution, cpu_type", FIRST_BOOT_IMAGES)
def test_first_boot_of_a_new_image_needs_no_patch_restart(
    distribution: Distribution, cpu_type: CpuType, tmp_path: Path
) -> None:
    files = image_files(distribution, cpu_type, tmp_path)
    shipped = dict(files)

    def run_command(command: str, *_args: Any, **_kwargs: Any) -> "subprocess.CompletedProcess[str]":
        network_manager = "/etc/NetworkManager/NetworkManager.conf"
        if command.startswith("sudo test -f"):
            return subprocess.CompletedProcess(command, 0 if network_manager in files else 1, "", "")
        if command.startswith("sudo cat"):
            return subprocess.CompletedProcess(command, 0, files[network_manager], "")
        return subprocess.CompletedProcess(command, 0, "", "")

    with patch.object(blueos_startup_update, "run_command", run_command), patch.object(
        blueos_startup_update, "check_available_space", lambda _: True
    ):
        applied = apply_boot_config_patches(
            cpu_type, distribution, files, patches_of_the_first_boot(distribution, cpu_type)
        )

    restarts = {name for name, value in applied.items() if value}
    # The mocked run_command drops the NetworkManager write and answers its reload, so files cannot show that patch
    assert not restarts, f"the first boot would restart for {sorted(restarts)}"
    assert files == shipped


@pytest.mark.parametrize("distribution, cpu_type", FIRST_BOOT_IMAGES)
def test_installing_twice_leaves_the_host_files_as_the_first_install_did(
    distribution: Distribution, cpu_type: CpuType, tmp_path: Path
) -> None:
    assert HOST_CONFIG_START in (REPOSITORY_PATH / "install/install.sh").read_text(encoding="utf-8")
    once = image_files(distribution, cpu_type, tmp_path / "once")
    twice = image_files(distribution, cpu_type, tmp_path / "twice", runs=2)

    assert once == twice
