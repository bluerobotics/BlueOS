"""Text handling for the Raspberry Pi boot files, with no I/O and no board detection.

The startup patches read a file, rewrite it with the helpers here, and write it back. Everything in
this module is a function of the lines it is given, so the patches stay about what a board needs and
the config.txt and cmdline.txt semantics they all share live in one place.
"""
import re
from typing import Dict, List, NamedTuple, Optional, Tuple

# To prevent deletion of user configuration lines in config.txt, users can
# include an inline comment immediately after each configuration line using the specified word.
# However, it is important to note that conflicting configurations can happen, potentially impacting
# the kernel's loading process or causing harm to BlueOS.
CONFIG_USER_PROTECTION_WORD = "custom"

# The model filters a board with this CPU may read, following the "also sees" column of the firmware's
# conditional filter table: a Pi 4, a Pi 400 and a Compute Module 4/4S all read [pi4], and each narrower
# filter only on the board it names. See https://www.raspberrypi.com/documentation/computers/config_txt.html
# (the table is also in raspberrypi/documentation, computers/config_txt/conditional.adoc).
#
# get_cpu_type() reads /proc/cpuinfo, which reports every BCM2711 the same way, so which of these boards
# is plugged in cannot be told from the CPU type. Every filter the board may read is therefore treated as
# applying, which errs toward an extra reboot, never toward a repair being thrown away: a section counted
# as applying is one whose conflict is removed, and the guard then agrees that removing it was a change.
# Only the boards that carry a Navigator appear here, since only those reach the comparison.
BOARD_SECTION_ALIASES = {
    "pi4": ("pi4", "pi400", "cm4", "cm4s"),
    "pi5": ("pi5", "pi500", "cm5"),
}

BOOT_CONFIG_END_OVERLAY_SCOPE = "dtoverlay="


class BootConfigOverlay(NamedTuple):
    name: str
    parameters: Tuple[str, ...]


class OpenBootConfigOverlay(NamedTuple):
    name: str
    line: str
    parameters: List[str]


class BootConfigView(NamedTuple):
    overlays: List[BootConfigOverlay]
    settings: List[Tuple[str, str]]
    # Whether the last line the board reads leaves a dtoverlay open, so a dtparam below it would land
    # in that overlay instead of on the board
    overlay_is_open: bool


def boot_config_get_or_append_section(config_content: List[str], section_name: str) -> Tuple[int, int]:
    regex_flags = re.IGNORECASE | re.DOTALL | re.MULTILINE

    section_match_pattern = r"^\[" + section_name + r"\].*$"
    section_start_line_number = next(
        (i for (i, line) in enumerate(config_content) if re.match(section_match_pattern, line, regex_flags)), None
    )
    if section_start_line_number is None:
        config_content.extend(["", f"[{section_name}]"])
        section_start_line_number = len(config_content) - 1

    any_section_match_pattern = r"^\[.*\].*$"
    section_end_line_number = next(
        (
            (i + section_start_line_number + 1)
            for (i, line) in enumerate(config_content[section_start_line_number + 1 :])
            if line == "" or re.match(any_section_match_pattern, line, regex_flags)
        ),
        None,
    )
    if section_end_line_number is None:
        section_end_line_number = len(config_content)

    return (section_start_line_number, section_end_line_number)


def boot_config_merge_duplicated_sections(config_content: List[str], section_name: str) -> None:
    regex_flags = re.IGNORECASE | re.DOTALL | re.MULTILINE

    section_match_pattern = r"^\[" + re.escape(section_name) + r"\].*$"
    any_section_match_pattern = r"^\[.*\].*$"

    # A board filter is applied until the next one, so config.txt is a run of sections, each starting
    # at its header, with the configuration that applies to every board ahead of the first header
    sections: List[List[str]] = [[]]
    for line in config_content:
        if re.match(any_section_match_pattern, line, regex_flags):
            sections.append([])
        sections[-1].append(line)

    duplicated = [
        index
        for (index, section) in enumerate(sections[1:], start=1)
        if re.match(section_match_pattern, section[0], regex_flags)
    ]
    if len(duplicated) < 2:
        return

    # A duplicate header just reopens the same filter, so every stray's configuration is already in
    # force, and the firmware applies whatever comes last. The strays are emptied into the end of the
    # first section's run of non-blank lines, which keeps that order and keeps them where the helpers
    # above, that read a section as ending at the first blank line, will find them
    (survivor, *strays) = duplicated
    body_end = next((index for index, line in enumerate(sections[survivor]) if index > 0 and line == ""), None)
    if body_end is None:
        body_end = len(sections[survivor])
    sections[survivor][body_end:body_end] = [line for index in strays for line in sections[index][1:] if line != ""]
    for index in strays:
        sections[index] = []

    config_content[:] = [line for section in sections for line in section]


def boot_config_remove_section(config_content: List[str], section_name: str) -> None:
    if section_name not in boot_config_get_available_section(config_content):
        return

    (section_start, section_end) = boot_config_get_or_append_section(config_content, section_name)
    del config_content[section_start:section_end]


def boot_config_get_available_section(config_content: List[str]) -> List[str]:
    regex_flags = re.IGNORECASE | re.DOTALL | re.MULTILINE

    section_match_pattern = r"^\[(?P<section>\w+)\].*$"

    section = []
    for line in config_content:
        match = re.match(section_match_pattern, line, regex_flags)
        if match:
            section.append(match.group("section"))

    return section


def boot_config_filter_conflicting_configuration_at_section(
    config_content: List[str], config_pattern_match: str, config: str, section_name: str
) -> List[str]:
    regex_flags = re.IGNORECASE | re.DOTALL | re.MULTILINE

    (section_start, section_end) = boot_config_get_or_append_section(config_content, section_name)

    kept: List[str] = []
    applicable = True
    for (i, line) in enumerate(config_content):
        header = re.match(r"^\[(?P<name>[^\]]*)\]", line.strip())
        if header:
            applicable = boot_config_section_applies_to(header.group("name"), section_name)
            kept.append(line)
            continue
        # A section another board selects is left untouched: the firmware here never reads it, and the
        # comparison ignores it, so rewriting it would change the file without changing what the board
        # is configured with, and would only happen on the boots where something else needed a rewrite.
        if not applicable:
            kept.append(line)
            continue
        if boot_config_line_is_protected(line):
            kept.append(line)
            continue
        if not re.match(config_pattern_match, line, regex_flags):
            kept.append(line)
            continue
        # Except if it's the correct one and lives inside the correct section.
        if re.match(f"^{re.escape(config)}.*$", line, regex_flags) and (section_start < i < section_end):
            kept.append(line)
    return kept


def boot_config_line_is_protected(line: str) -> bool:
    regex_flags = re.IGNORECASE | re.DOTALL | re.MULTILINE
    return bool(re.match(f"^.*#.*{CONFIG_USER_PROTECTION_WORD}.*$", line, regex_flags))


def boot_config_overlay_is_open(lines: List[str]) -> bool:
    overlay_is_open = False
    for line in lines:
        # the firmware trims the line, and it reads nothing else: a comment after the directive,
        # a space around the equal sign and an upper case name all stay part of the overlay name
        overlay = re.match(r"^dtoverlay=(.*)$", line.strip())
        if overlay:
            overlay_is_open = bool(overlay.group(1).strip())
    return overlay_is_open


def boot_config_setting_of(parameter: str) -> str:
    """An overlay parameter, with a bare name and `=on` read as the same setting.

    `=1` is not folded into that, since a bus number or a rate may legitimately be 1."""
    (name, _, setting) = parameter.partition("=")
    return f"{name}=on" if setting in ("", "on") else f"{name}={setting}"


def boot_config_parameters_of(value: str) -> List[str]:
    """The parameters of a `dtparam=`, which the firmware also accepts several of on one line.

    The overlay README writes `dtparam=i2c=on,i2s=on,spi=on`, so splitting on the comma is what the
    firmware does, and a line holding two of them sets the same things as two lines holding one each."""
    return [boot_config_setting_of(parameter.strip()) for parameter in value.split(",") if parameter.strip()]


def boot_config_line_settings(line: str) -> Dict[str, str]:
    """What a config.txt line sets, keyed by the thing it configures, for the last-one-wins directives.

    The firmware accepts only a lower case directive with no space before the `=`, so `DTPARAM=spi=on`
    is inert and must not stand in for `dtparam=spi=on`. `gpio=` is read per pin, so a list or a
    range sets each of its pins."""
    (directive, separator, value) = line.strip().partition("=")
    if not separator or directive == "dtoverlay" or not re.fullmatch(r"[a-z0-9_]+", directive):
        return {}
    if directive == "dtparam":
        return {f"dtparam:{parameter.partition('=')[0]}": parameter for parameter in boot_config_parameters_of(value)}
    if directive == "gpio":
        (pins, _, function) = value.partition("=")
        settings: Dict[str, str] = {}
        for pin in pins.split(","):
            bounds = re.fullmatch(r"\s*(\d+)(?:\s*-\s*(\d+))?\s*", pin)
            if bounds:
                first = int(bounds.group(1))
                last = int(bounds.group(2) or first)
                settings.update({f"gpio:{number}": function.strip() for number in range(first, last + 1)})
        return settings
    return {f"{directive}:": value.strip()}


def boot_config_section_applies_to(section: str, section_name: str) -> bool:
    """Whether a section header may select a board this one is.

    Answered for the unconditional filters only: `[all]`, the board's own, and the narrower model filters
    that also apply to it. The CPU type cannot tell a Pi 4 from a Pi 400 or a Compute Module, so this
    answers for every board `section_name` covers, which over-approximates rather than risks discarding a
    repair. A conditional one (`[tryboot]`, `[gpioN=...]`, ...) depends on the boot and is not recognised
    here, which leaves its lines out of the comparison instead of guessing at them."""
    name = section.strip().lower()
    return name == "all" or name in BOARD_SECTION_ALIASES.get(section_name.lower(), (section_name.lower(),))


def boot_config_applicable_configuration(
    config_content: List[str], section_name: str, managed_entries: List[Tuple[str, str]]
) -> BootConfigView:
    """What this board is configured with, limited to the entries the board's patterns own.

    Only the regions this board reads are collected: the pre-header lines, `[all]`, and every section
    that selects this board, including its aliases. A `[pi5]` line never applies on a Pi 4. A
    conditional filter (`[tryboot]`, `[gpioN=...]`, `[EDID=...]`, ...) cannot be decided from the file
    alone and is not read, so a conflict that only lives there is filtered out of the patched content
    without a rewrite, and the file is left as-is.

    Only a `dtoverlay=` ends an overlay, like in `boot_config_normalize_section_order`: neither a header,
    which only skips the lines of a section that does not apply, nor another directive does. A `dtparam=`
    below them still goes to the overlay left open before it, so a trailing `dtoverlay=` that closes the
    last one is part of what the board is configured with.

    Overlays stay a multiset keyed by name, so a stale copy the patch would delete still counts, and a
    stale copy matching `^dtoverlay=spi1.*` counts even though its name differs from the wanted one.
    The order they load in is not compared, which is a decision about the Navigator set only: those
    overlays each drive their own bus or pin group and do not depend on each other's load order, and the
    patch's own list is a fixed sequence, so a card listing them in another order already configures the
    board and is left alone rather than rewritten into the script's order. Overlays that do share a node
    (several touch pinctrl or an alias) are not in that set; for them the order is important and this
    comparison would not be the right one.

    Every other directive is last-one-wins, as the firmware reads a repeated key, and only keys the
    board itself sets are compared, so a `dtparam=` the patch leaves orphaned is not a difference. An
    overlay's own parameters follow the same rule: a repeated name keeps its last value, and the
    remaining names are compared as a set, since the firmware applies all of them."""
    keys = {key for (board_line, _) in managed_entries for key in boot_config_line_settings(board_line)}

    overlays: List[BootConfigOverlay] = []
    settings: Dict[str, str] = {}
    open_overlay: Optional[OpenBootConfigOverlay] = None
    applicable = True

    def close_overlay() -> None:
        nonlocal open_overlay
        if open_overlay is None:
            return
        if any(re.match(pattern, open_overlay.line) for (_, pattern) in managed_entries):
            # A repeated parameter name is last-one-wins, as the firmware reads it, so only the
            # surviving value is kept; the names are then ordered so that writing the same set in
            # another order is not a difference, as the firmware applies them all.
            parameters: Dict[str, str] = {}
            for parameter in open_overlay.parameters:
                parameters[parameter.partition("=")[0]] = parameter
            overlays.append(BootConfigOverlay(open_overlay.name, tuple(sorted(parameters.values()))))
        open_overlay = None

    def open_scope(line: str) -> None:
        nonlocal open_overlay
        close_overlay()
        (name, *inline) = line.partition("=")[2].split(",")
        if name.strip():
            open_overlay = OpenBootConfigOverlay(
                name.strip(), line, [boot_config_setting_of(p) for p in inline if p.strip()]
            )

    for line in config_content:
        stripped = line.strip()
        # The firmware reads the filter up to the closing bracket and ignores what follows it, so a
        # header carrying a trailing comment still selects the board, like in the helpers above
        header = re.match(r"^\[(?P<name>[^\]]*)\]", stripped)
        if header:
            applicable = boot_config_section_applies_to(header.group("name"), section_name)
            continue
        if not stripped or not applicable:
            continue
        # A protected line is the user's, so what it sets is not compared. A protected `dtoverlay=` still
        # ends the overlay above it, and a `dtparam=` below it goes to that overlay rather than to the
        # board, so the scope has to follow the file here even though the line itself is not counted.
        if boot_config_line_is_protected(stripped):
            if re.match(r"^dtoverlay=", stripped):
                open_scope(stripped)
            continue
        if re.match(r"^dtoverlay=", stripped):
            open_scope(stripped)
            continue
        if open_overlay is not None and re.match(r"^dtparam=", stripped):
            open_overlay.parameters.extend(boot_config_parameters_of(stripped.partition("=")[2]))
            continue
        settings.update({key: setting for (key, setting) in boot_config_line_settings(stripped).items() if key in keys})

    overlay_is_open = open_overlay is not None
    close_overlay()
    return BootConfigView(sorted(overlays), sorted(settings.items()), overlay_is_open)


def boot_config_applies_differently(
    before: List[str], after: List[str], section_name: str, managed_entries: List[Tuple[str, str]]
) -> bool:
    return boot_config_applicable_configuration(
        before, section_name, managed_entries
    ) != boot_config_applicable_configuration(after, section_name, managed_entries)


def boot_config_normalize_section_order(
    config_content: List[str], section_name: str, managed_entries: List[Tuple[str, str]]
) -> None:
    regex_flags = re.IGNORECASE | re.DOTALL | re.MULTILINE
    (section_start, section_end) = boot_config_get_or_append_section(config_content, section_name)
    section_body = config_content[section_start + 1 : section_end]
    # The user also writes an empty dtoverlay=, so the patch does not own every copy of it.
    match_patterns = [pattern for board_line, pattern in managed_entries if board_line != BOOT_CONFIG_END_OVERLAY_SCOPE]

    def is_managed(line: str) -> bool:
        if boot_config_line_is_protected(line):
            return False
        return any(re.match(pattern, line, regex_flags) for pattern in match_patterns)

    user_lines = [line for line in section_body if line and not is_managed(line)]

    # Write the empty dtoverlay= only when a dtparam or a dtoverlay comes before the board section.
    # When config.txt starts with dtoverlay=, the firmware skips the HAT overlay.
    # This match drops regex_flags on purpose: the firmware reads dtparam= and dtoverlay= in lower
    # case only, so DTPARAM= is not a directive and must not count as one.
    earlier_directive_present = any(
        re.match(r"^dt(param|overlay)=", line.strip()) for line in config_content[:section_start]
    )

    board_lines: List[str] = []
    for board_line, pattern in managed_entries:
        if board_line == BOOT_CONFIG_END_OVERLAY_SCOPE and not earlier_directive_present:
            continue
        if any(boot_config_line_is_protected(line) and re.match(pattern, line, regex_flags) for line in section_body):
            continue
        board_lines.append(board_line)

    # Close the last dtoverlay of the board. A dtparam below an open overlay goes to that overlay.
    if boot_config_overlay_is_open(board_lines):
        board_lines.append(BOOT_CONFIG_END_OVERLAY_SCOPE)

    # First the board lines, in the order of the list. Then the lines the user added.
    # Keep an empty dtoverlay= that closes an overlay. Drop one that closes nothing.
    for user_line in user_lines:
        if user_line == BOOT_CONFIG_END_OVERLAY_SCOPE and not boot_config_overlay_is_open(board_lines):
            continue
        board_lines.append(user_line)

    config_content[section_start + 1 : section_end] = board_lines


def boot_cmdline_add_modules(cmdline_content: List[str], config_key: str, desired_config: List[str]):
    regex_flags = re.IGNORECASE | re.DOTALL | re.MULTILINE

    # Get each configs line indexes, if any
    config_indexes = [i for i, line in enumerate(cmdline_content) if re.match(f"^{config_key}=.*", line, regex_flags)]

    # Combine all config lines into a single one, starting from desired configs
    first_config_line = None
    for config_index in config_indexes:
        config_line = cmdline_content[config_index].split(f"{config_key}=")[-1].split(",")

        desired_config.extend([config for config in config_line if config not in desired_config])

        if first_config_line is None:
            first_config_line = config_index
        else:
            cmdline_content.remove(cmdline_content[config_index])

    # Replace the first configs line with the combined, append if none
    if first_config_line is not None:
        cmdline_content[first_config_line] = f"{config_key}=" + ",".join(desired_config)
    else:
        config_line = f"{config_key}=" + ",".join(desired_config)
        cmdline_content.append(config_line)


def boot_cmdline_add_config(cmdline_content: List[str], config_key: str, config_value: str):
    regex_flags = re.IGNORECASE | re.DOTALL | re.MULTILINE

    # Get each configs line indexes, if any
    config_indexes = [
        i
        for i, line in enumerate(cmdline_content)
        if re.match(f"^{config_key}={config_value}(,.*)*$", line, regex_flags)
    ]

    found = False
    config_line = f"{config_key}={config_value}"
    for config_index in config_indexes:
        if not found:
            if config_value == cmdline_content[config_index].split(f"{config_key}=")[-1]:
                found = True
                continue

            cmdline_content[config_index] = config_line
            found = True
        else:
            cmdline_content.remove(cmdline_content[config_index])

    if not found:
        config_line = f"{config_key}={config_value}"
        cmdline_content.append(config_line)
