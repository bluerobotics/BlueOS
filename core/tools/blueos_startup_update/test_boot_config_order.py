import re
from typing import Dict, List

import pytest
from commonwealth.utils.general import CpuType

# Import from test_blueos_startup_update: the tests call update_* through its exec-loaded instance, whose globals
# apply_boot_config_patches patches.
from test_blueos_startup_update import (
    BOOKWORM,
    NAVIGATOR_BOARDS,
    NAVIGATOR_INSTALL_SCRIPTS,
    Distribution,
    apply_boot_config_patches,
    blueos_startup_update,
    install_script_configuration,
    install_script_section,
    section_configuration,
    stock_files,
)


def apply_install_script_section(script_name: str, config_txt: str) -> str:
    """Run the insertion loop of the install script on a config.txt held in memory."""
    section_name = install_script_section(script_name)
    _, insertions = install_script_configuration(script_name)
    lines = config_txt.splitlines()
    if f"[{section_name}]" not in lines:
        lines.append(f"[{section_name}]")
    line_number = lines.index(f"[{section_name}]")
    for string in insertions:
        line_number += 1
        lines.insert(line_number, string)
    return "\n".join(lines) + "\n"


def assert_dtparam_lines_precede_overlays(section_lines: List[str]) -> None:
    seen_overlay = False
    for line in section_lines:
        if line == blueos_startup_update.BOOT_CONFIG_END_OVERLAY_SCOPE:
            seen_overlay = False
            continue
        if line.startswith("dtoverlay="):
            seen_overlay = True
            continue
        if line.startswith("dtparam=") and seen_overlay:
            raise AssertionError(f"dtparam line {line!r} appears after a dtoverlay line in {section_lines}")


SHIPPED_REVERSED_PI5_SECTION = """[pi5]
dtoverlay=dwc2,dr_mode=peripheral
gpio=37=op,pd,dl
gpio=11,24,25=op,pu,dh
dtoverlay=spi1-3cs
dtoverlay=spi0-led
dtparam=spi=on
dtoverlay=i2c-gpio,i2c_gpio_sda=22,i2c_gpio_scl=23,bus=6,i2c_gpio_delay_us=0
dtoverlay=i2c3-pi5.baudrate=400000
dtoverlay=i2c3-pi5,baudrate=400000
dtoverlay=i2c1
dtparam=i2c_arm=on
dtoverlay=uart2-pi5
dtoverlay=uart4-pi5
dtoverlay=uart3-pi5
dtoverlay=uart0-pi5
enable_uart=1
"""

USER_SECTION_LINES = [
    "dtparam=i2c_arm=on",
    "dtoverlay=my-custom-hat",
    "dtparam=spi=off #custom",
    "# plain user comment",
]


def user_section_fixture(distribution: Distribution, cpu_type: CpuType) -> Dict[str, str]:
    section_name = install_script_section(NAVIGATOR_INSTALL_SCRIPTS[cpu_type])
    files = stock_files(distribution)
    files[distribution.config_file] += f"\n[{section_name}]\n" + "\n".join(USER_SECTION_LINES) + "\n"
    return files


@pytest.mark.parametrize("distribution, cpu_type", NAVIGATOR_BOARDS)
def test_install_script_writes_declared_order(distribution: Distribution, cpu_type: CpuType) -> None:
    script_name = NAVIGATOR_INSTALL_SCRIPTS[cpu_type]
    section_name = install_script_section(script_name)
    _, insertions = install_script_configuration(script_name)

    installed_config = apply_install_script_section(script_name, distribution.stock_config)

    assert section_configuration(installed_config, section_name)[: len(insertions)] == insertions


@pytest.mark.parametrize("distribution, cpu_type", NAVIGATOR_BOARDS)
def test_install_script_and_startup_patches_agree(distribution: Distribution, cpu_type: CpuType) -> None:
    script_name = NAVIGATOR_INSTALL_SCRIPTS[cpu_type]
    section_name = install_script_section(script_name)

    installed_config = apply_install_script_section(script_name, distribution.stock_config)
    files = stock_files(distribution)
    apply_boot_config_patches(cpu_type, distribution, files)

    assert section_configuration(files[distribution.config_file], section_name) == section_configuration(
        installed_config, section_name
    )


@pytest.mark.parametrize("distribution, cpu_type", NAVIGATOR_BOARDS)
def test_board_section_keeps_dtparam_before_overlays(distribution: Distribution, cpu_type: CpuType) -> None:
    section_name = install_script_section(NAVIGATOR_INSTALL_SCRIPTS[cpu_type])
    files = stock_files(distribution)

    apply_boot_config_patches(cpu_type, distribution, files)

    assert_dtparam_lines_precede_overlays(section_configuration(files[distribution.config_file], section_name))


@pytest.mark.parametrize("distribution, cpu_type", NAVIGATOR_BOARDS)
def test_board_section_ends_the_overlay_scope(distribution: Distribution, cpu_type: CpuType) -> None:
    section_name = install_script_section(NAVIGATOR_INSTALL_SCRIPTS[cpu_type])
    files = stock_files(distribution)
    assert any(line.startswith("dtoverlay=") for line in distribution.stock_config.splitlines())

    apply_boot_config_patches(cpu_type, distribution, files)

    section_lines = section_configuration(files[distribution.config_file], section_name)
    first_dtparam = next(index for index, line in enumerate(section_lines) if line.startswith("dtparam="))
    assert section_lines.index(blueos_startup_update.BOOT_CONFIG_END_OVERLAY_SCOPE) < first_dtparam


@pytest.mark.parametrize("distribution, cpu_type", NAVIGATOR_BOARDS)
def test_board_section_keeps_the_hat_overlay_loadable(distribution: Distribution, cpu_type: CpuType) -> None:
    section_name = install_script_section(NAVIGATOR_INSTALL_SCRIPTS[cpu_type])
    files = stock_files(distribution)
    files[distribution.config_file] = "# a config.txt with no dtparam and no dtoverlay\n"

    apply_boot_config_patches(cpu_type, distribution, files)

    patched_lines = files[distribution.config_file].splitlines()
    first_directive = next(line for line in patched_lines if line.startswith(("dtparam=", "dtoverlay=")))
    assert (
        first_directive != blueos_startup_update.BOOT_CONFIG_END_OVERLAY_SCOPE
    ), "config.txt opens with the empty dtoverlay=, so the firmware skips the HAT overlay"
    assert_dtparam_lines_precede_overlays(section_configuration(files[distribution.config_file], section_name))


@pytest.mark.parametrize("distribution, cpu_type", NAVIGATOR_BOARDS)
def test_board_section_closes_a_hat_overlay_scope(distribution: Distribution, cpu_type: CpuType) -> None:
    section_name = install_script_section(NAVIGATOR_INSTALL_SCRIPTS[cpu_type])
    files = stock_files(distribution)
    # the firmware loads the HAT overlay before it reads config.txt, and that overlay stays
    # in scope while no line of config.txt opens another one. The firmware trims the line,
    # so this line counts as a directive.
    files[distribution.config_file] = "  dtparam=audio=on\n"

    apply_boot_config_patches(cpu_type, distribution, files)

    section_lines = section_configuration(files[distribution.config_file], section_name)
    assert (
        section_lines[0] == blueos_startup_update.BOOT_CONFIG_END_OVERLAY_SCOPE
    ), "a HAT overlay is in scope here, so the board dtparam lines would be read against the HAT"


@pytest.mark.parametrize("distribution, cpu_type", NAVIGATOR_BOARDS)
def test_board_section_skips_a_line_the_firmware_does_not_read(distribution: Distribution, cpu_type: CpuType) -> None:
    section_name = install_script_section(NAVIGATOR_INSTALL_SCRIPTS[cpu_type])
    files = stock_files(distribution)
    # a space around the equal sign hides the line from the firmware, so the board section
    # holds the first directive of the file
    files[distribution.config_file] = "dtparam = audio=on\n"

    apply_boot_config_patches(cpu_type, distribution, files)

    section_lines = section_configuration(files[distribution.config_file], section_name)
    assert (
        section_lines[0] != blueos_startup_update.BOOT_CONFIG_END_OVERLAY_SCOPE
    ), "config.txt opens with the empty dtoverlay=, so the firmware skips the HAT overlay"


@pytest.mark.parametrize("distribution, cpu_type", NAVIGATOR_BOARDS)
def test_board_section_closes_its_own_overlay_scope(distribution: Distribution, cpu_type: CpuType) -> None:
    section_name = install_script_section(NAVIGATOR_INSTALL_SCRIPTS[cpu_type])
    files = stock_files(distribution)

    apply_boot_config_patches(cpu_type, distribution, files)

    section_lines = section_configuration(files[distribution.config_file], section_name)
    assert not blueos_startup_update.boot_config_overlay_is_open(
        section_lines
    ), "a line written below the board section would go to the last overlay of the board"


@pytest.mark.parametrize(
    "line, overlay_is_open",
    [
        ("dtoverlay=uart1", True),
        ("dtoverlay=", False),
        # the firmware trims the line before it reads the directive
        ("   dtoverlay=   ", False),
        ("\tdtoverlay=uart1", True),
        # the firmware keeps a comment that follows a directive, so the name is "uart1 # a
        # comment". No overlay carries that name, so the line opens nothing. We still answer
        # open, because one empty dtoverlay= too many costs nothing and one too few does.
        ("dtoverlay=uart1 # a comment", True),
        ("dtoverlay= # a comment", True),
        # the firmware reads nothing in these three lines, so the overlay above stays open
        ("dtoverlay = uart1", True),
        ("DTOVERLAY=", True),
        ("#dtoverlay=", True),
    ],
)
def test_overlay_is_open_reads_a_line_like_the_firmware(line: str, overlay_is_open: bool) -> None:
    assert blueos_startup_update.boot_config_overlay_is_open(["dtoverlay=uart0", line]) == overlay_is_open


@pytest.mark.parametrize("distribution, cpu_type", NAVIGATOR_BOARDS)
def test_board_section_keeps_the_scope_end_of_the_user(distribution: Distribution, cpu_type: CpuType) -> None:
    section_name = install_script_section(NAVIGATOR_INSTALL_SCRIPTS[cpu_type])
    user_overlay = "dtoverlay=my-hat"
    user_dtparam = "dtparam=act_led_trigger=heartbeat"
    scope_end = blueos_startup_update.BOOT_CONFIG_END_OVERLAY_SCOPE
    files = stock_files(distribution)
    files[distribution.config_file] += f"\n[{section_name}]\n{user_overlay}\n{scope_end}\n{user_dtparam}\n"

    apply_boot_config_patches(cpu_type, distribution, files)

    section_lines = section_configuration(files[distribution.config_file], section_name)
    above_dtparam = section_lines[: section_lines.index(user_dtparam)]
    assert user_overlay in above_dtparam
    assert not blueos_startup_update.boot_config_overlay_is_open(
        above_dtparam
    ), "the patch removed the empty dtoverlay= of the user, so the dtparam goes to the overlay of the user"

    patched = dict(files)
    applied = apply_boot_config_patches(cpu_type, distribution, files)
    assert not any(applied.values()), "the second run asked for a restart, so it changed something"
    assert files == patched, "the second run rewrote a boot file"


def test_startup_patches_repair_a_reversed_board_section() -> None:
    _, insertions = install_script_configuration(NAVIGATOR_INSTALL_SCRIPTS[CpuType.PI5])
    files = stock_files(BOOKWORM)
    files[BOOKWORM.config_file] = BOOKWORM.stock_config + SHIPPED_REVERSED_PI5_SECTION

    applied = apply_boot_config_patches(CpuType.PI5, BOOKWORM, files)

    restarting = [name for name, wants_restart in applied.items() if wants_restart]
    assert restarting, "repairing a reversed section has to ask for a restart"
    assert section_configuration(files[BOOKWORM.config_file], "pi5")[: len(insertions)] == insertions
    assert_dtparam_lines_precede_overlays(section_configuration(files[BOOKWORM.config_file], "pi5"))


def test_startup_patches_converge_after_repairing_a_reversed_board_section() -> None:
    files = stock_files(BOOKWORM)
    files[BOOKWORM.config_file] = BOOKWORM.stock_config + SHIPPED_REVERSED_PI5_SECTION
    apply_boot_config_patches(CpuType.PI5, BOOKWORM, files)
    patched = dict(files)

    applied = apply_boot_config_patches(CpuType.PI5, BOOKWORM, files)

    restarting = [name for name, wants_restart in applied.items() if wants_restart]
    assert not restarting, f"{restarting} did not converge after repairing the reversed section"
    assert files == patched


@pytest.mark.parametrize("distribution, cpu_type", NAVIGATOR_BOARDS)
def test_board_section_rewrite_keeps_each_user_line_once(distribution: Distribution, cpu_type: CpuType) -> None:
    section_name = install_script_section(NAVIGATOR_INSTALL_SCRIPTS[cpu_type])
    files = user_section_fixture(distribution, cpu_type)

    apply_boot_config_patches(cpu_type, distribution, files)

    section_lines = section_configuration(files[distribution.config_file], section_name)
    for user_line in USER_SECTION_LINES:
        assert section_lines.count(user_line) == 1, f"{user_line!r} appeared {section_lines.count(user_line)} times"


@pytest.mark.parametrize("distribution, cpu_type", NAVIGATOR_BOARDS)
def test_board_section_rewrite_converges_with_user_lines(distribution: Distribution, cpu_type: CpuType) -> None:
    files = user_section_fixture(distribution, cpu_type)

    apply_boot_config_patches(cpu_type, distribution, files)
    patched = dict(files)

    for run in (2, 3):
        applied = apply_boot_config_patches(cpu_type, distribution, files)
        restarting = [name for name, wants_restart in applied.items() if wants_restart]
        assert not restarting, f"run {run} requested restart for {restarting}"
        assert files == patched, f"run {run} changed the boot files"


@pytest.mark.parametrize("distribution, cpu_type", NAVIGATOR_BOARDS)
def test_board_section_rewrite_drops_a_protected_line(distribution: Distribution, cpu_type: CpuType) -> None:
    section_name = install_script_section(NAVIGATOR_INSTALL_SCRIPTS[cpu_type])
    protected_spi = "dtparam=spi=off #custom"
    files = stock_files(distribution)
    files[distribution.config_file] += f"\n[{section_name}]\n{protected_spi}\n"

    apply_boot_config_patches(cpu_type, distribution, files)

    section_lines = section_configuration(files[distribution.config_file], section_name)
    assert section_lines.count(protected_spi) == 1
    assert section_lines.count("dtparam=spi=on") == 0
    above_protected = section_lines[: section_lines.index(protected_spi)]
    assert not blueos_startup_update.boot_config_overlay_is_open(
        above_protected
    ), "the protected dtparam goes to the overlay above it instead of to the board"


@pytest.mark.parametrize("distribution, cpu_type", NAVIGATOR_BOARDS)
def test_board_section_rewrite_keeps_a_protected_line_and_a_plain_one(
    distribution: Distribution, cpu_type: CpuType
) -> None:
    section_name = install_script_section(NAVIGATOR_INSTALL_SCRIPTS[cpu_type])
    protected = "dtoverlay=i2c1 # custom"
    user_line = "hdmi_force_hotplug=1"
    files = stock_files(distribution)
    files[distribution.config_file] += f"\n[{section_name}]\n{protected}\n{user_line}\n"

    apply_boot_config_patches(cpu_type, distribution, files)

    section_lines = section_configuration(files[distribution.config_file], section_name)
    assert section_lines.count(protected) == 1
    assert section_lines.count(user_line) == 1


@pytest.mark.parametrize("distribution, cpu_type", NAVIGATOR_BOARDS)
def test_board_section_closes_the_scope_of_an_overlay_the_user_keeps(
    distribution: Distribution, cpu_type: CpuType
) -> None:
    section_name = install_script_section(NAVIGATOR_INSTALL_SCRIPTS[cpu_type])
    files = stock_files(distribution)
    files[distribution.config_file] += f"\n[{section_name}]\ndtoverlay=my-hat\n[all]\ndtparam=audio=on\n"

    apply_boot_config_patches(cpu_type, distribution, files)
    patched = dict(files)

    section_lines = section_configuration(files[distribution.config_file], section_name)
    assert "dtoverlay=my-hat" in section_lines
    assert not blueos_startup_update.boot_config_overlay_is_open(
        section_lines
    ), "the dtparam lines written below the section would go to dtoverlay=my-hat"
    applied = apply_boot_config_patches(cpu_type, distribution, files)
    assert not any(applied.values()) and files == patched, "closing the overlay did not converge"


@pytest.mark.parametrize("distribution, cpu_type", NAVIGATOR_BOARDS)
def test_board_section_puts_a_protected_line_in_the_slot_of_the_board_line(
    distribution: Distribution, cpu_type: CpuType
) -> None:
    section_name = install_script_section(NAVIGATOR_INSTALL_SCRIPTS[cpu_type])
    protected_spi = "dtparam=spi=off #custom"
    files = stock_files(distribution)
    files[distribution.config_file] += f"\n[{section_name}]\ndtoverlay=my-hat\n{protected_spi}\n"

    apply_boot_config_patches(cpu_type, distribution, files)

    section_lines = section_configuration(files[distribution.config_file], section_name)
    assert section_lines.index(protected_spi) < section_lines.index("dtoverlay=my-hat")
    assert not blueos_startup_update.boot_config_overlay_is_open(section_lines[: section_lines.index(protected_spi)])


@pytest.mark.parametrize("distribution, cpu_type", NAVIGATOR_BOARDS)
def test_first_start_closes_a_user_overlay_after_the_install_without_a_reboot(
    distribution: Distribution, cpu_type: CpuType
) -> None:
    script_name = NAVIGATOR_INSTALL_SCRIPTS[cpu_type]
    section_name = install_script_section(script_name)
    deletions, _ = install_script_configuration(script_name)
    user_lines = [
        line
        for line in distribution.stock_config.splitlines()
        if not any(re.search(string, line) for string in deletions)
    ]
    _, section_end = blueos_startup_update.boot_config_get_or_append_section(user_lines, section_name)
    user_lines.insert(section_end, "dtoverlay=my-hat")
    user_config = "\n".join(user_lines) + "\n"
    files = stock_files(distribution)
    files[distribution.config_file] = apply_install_script_section(script_name, user_config)
    # The install also writes these cmdline.txt entries, which update_cgroups and update_dwc2 look for
    files[distribution.cmdline_file] = (
        distribution.stock_cmdline.rstrip("\n")
        + " cgroup_enable=cpuset cgroup_memory=1 cgroup_enable=memory modules-load=dwc2,g_ether\n"
    )

    first_start = apply_boot_config_patches(cpu_type, distribution, files)

    section_lines = section_configuration(files[distribution.config_file], section_name)
    assert section_lines[-2:] == ["dtoverlay=my-hat", blueos_startup_update.BOOT_CONFIG_END_OVERLAY_SCOPE]
    assert not any(first_start.values()), first_start
    installed_files = dict(files)
    second_start = apply_boot_config_patches(cpu_type, distribution, files)
    assert files == installed_files
    assert not any(second_start.values())


def test_board_section_keeps_a_protected_line_that_matches_two_entries_once() -> None:
    protected = "gpio=37,11 #custom"
    config = ["[pi5]", protected, "[all]"]
    entries = blueos_startup_update.navigator_managed_entries(CpuType.PI5)

    for _ in range(3):
        blueos_startup_update.boot_config_normalize_section_order(config, "pi5", entries)

    assert config.count(protected) == 1


def test_board_section_keeps_two_identical_protected_lines() -> None:
    protected = "dtparam=spi=off #custom"
    config = ["[pi5]", protected, protected, "[all]"]
    entries = blueos_startup_update.navigator_managed_entries(CpuType.PI5)

    for _ in range(3):
        blueos_startup_update.boot_config_normalize_section_order(config, "pi5", entries)

    assert config.count(protected) == 2


# Each patch writes the closing line when it runs first
@pytest.mark.parametrize("patch_name", ["update_navigator_overlays", "update_dwc2"])
@pytest.mark.parametrize("distribution, cpu_type", NAVIGATOR_BOARDS)
def test_closing_the_overlay_scope_alone_does_not_ask_for_a_reboot(
    distribution: Distribution, cpu_type: CpuType, patch_name: str
) -> None:
    section_name = install_script_section(NAVIGATOR_INSTALL_SCRIPTS[cpu_type])
    files = stock_files(distribution)
    apply_boot_config_patches(cpu_type, distribution, files)
    lines = files[distribution.config_file].splitlines()
    _, section_end = blueos_startup_update.boot_config_get_or_append_section(lines, section_name)
    lines.insert(section_end, "dtoverlay=my-hat")
    files[distribution.config_file] = "\n".join(lines) + "\n"

    applied = apply_boot_config_patches(
        cpu_type, distribution, files, patches=(getattr(blueos_startup_update, patch_name),)
    )

    section_lines = section_configuration(files[distribution.config_file], section_name)
    assert not blueos_startup_update.boot_config_overlay_is_open(section_lines)
    assert not any(applied.values()), "the closing dtoverlay= only matters at the next boot"


@pytest.mark.parametrize("distribution, cpu_type", [board for board in NAVIGATOR_BOARDS if board.values[0] is BOOKWORM])
def test_closing_the_overlay_above_the_board_section_asks_for_a_reboot(
    distribution: Distribution, cpu_type: CpuType
) -> None:
    section_name = install_script_section(NAVIGATOR_INSTALL_SCRIPTS[cpu_type])
    files = stock_files(distribution)
    apply_boot_config_patches(cpu_type, distribution, files)
    lines = files[distribution.config_file].splitlines()
    section_start, _ = blueos_startup_update.boot_config_get_or_append_section(lines, section_name)
    assert (
        lines[section_start + 1] == blueos_startup_update.BOOT_CONFIG_END_OVERLAY_SCOPE
    ), "stock config has an overlay above"
    del lines[section_start + 1]
    files[distribution.config_file] = "\n".join(lines) + "\n"

    applied = apply_boot_config_patches(cpu_type, distribution, files)

    assert any(applied.values()), "the board dtparam lines went to the overlay above until the reboot"


@pytest.mark.parametrize("patch_name", ["update_navigator_overlays", "update_dwc2"])
@pytest.mark.parametrize("distribution, cpu_type", NAVIGATOR_BOARDS)
def test_closing_an_overlay_after_a_blank_line_of_the_board_section(
    distribution: Distribution, cpu_type: CpuType, patch_name: str
) -> None:
    section_name = install_script_section(NAVIGATOR_INSTALL_SCRIPTS[cpu_type])
    files = stock_files(distribution)
    apply_boot_config_patches(cpu_type, distribution, files)
    lines = files[distribution.config_file].splitlines()
    _, section_end = blueos_startup_update.boot_config_get_or_append_section(lines, section_name)
    # The firmware keeps the board filter until the next header, so the overlay below the blank line is in it
    lines[section_end:section_end] = ["", "dtoverlay=my-hat", "# next section", "[all]", "dtparam=audio=on"]
    files[distribution.config_file] = "\n".join(lines) + "\n"
    opened = dict(files)

    applied = apply_boot_config_patches(
        cpu_type, distribution, files, patches=(getattr(blueos_startup_update, patch_name),)
    )

    patched = files[distribution.config_file].splitlines()
    overlay = patched.index("dtoverlay=my-hat")
    assert patched[overlay + 1 : overlay + 3] == [blueos_startup_update.BOOT_CONFIG_END_OVERLAY_SCOPE, "# next section"]
    assert not any(applied.values()), "the closing dtoverlay= only matters at the next boot"
    assert files != opened
    closed = dict(files)
    second_start = apply_boot_config_patches(cpu_type, distribution, files)
    assert files == closed and not any(second_start.values()), "closing the overlay did not converge"


def test_close_open_overlay_ends_the_scope_at_the_next_header_or_the_end_of_the_file() -> None:
    close = blueos_startup_update.BOOT_CONFIG_END_OVERLAY_SCOPE
    last_section = ["[all]", "x=1", "[pi5]", "dtoverlay=a", "", "# c"]
    blueos_startup_update.boot_config_close_open_overlay(last_section, "pi5")
    assert last_section == ["[all]", "x=1", "[pi5]", "dtoverlay=a", close, "", "# c"]

    twice = ["[pi5]", "dtoverlay=a", "[pi5]", "dtparam=spi=on", "", "dtoverlay=b", "[all]"]
    blueos_startup_update.boot_config_close_open_overlay(twice, "pi5")
    assert twice == ["[pi5]", "dtoverlay=a", close, "[pi5]", "dtparam=spi=on", "", "dtoverlay=b", "[all]"]

    closed = ["[pi5]", "dtoverlay=a", "", close, "[all]"]
    blueos_startup_update.boot_config_close_open_overlay(closed, "pi5")
    assert closed == ["[pi5]", "dtoverlay=a", "", close, "[all]"]
