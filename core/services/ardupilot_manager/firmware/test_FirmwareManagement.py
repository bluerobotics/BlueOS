import pathlib

import pytest
from firmware.FirmwareManagement import FirmwareManager
from typedefs import Platform, PlatformType


@pytest.mark.parametrize(
    "platform, firmware_name",
    [
        (Platform(name="Navigator", platform_type=PlatformType.Linux), "ardupilot_navigator"),
        (Platform(name="Navigator64", platform_type=PlatformType.Linux), "ardupilot_navigator64"),
        (Platform(name="Argonot", platform_type=PlatformType.Linux), "ardupilot_argonot"),
        (Platform(name="SITL_x86_64_linux_gnu", platform_type=PlatformType.SITL), "ardupilot_sitl_x86_64_linux_gnu"),
        (
            Platform(name="SITL_arm_linux_gnueabihf", platform_type=PlatformType.SITL),
            "ardupilot_sitl_arm_linux_gnueabihf",
        ),
        (Platform(name="Pixhawk1", platform_type=PlatformType.Serial), "ardupilot_pixhawk1"),
        (Platform(name="CubeOrange-bdshot", platform_type=PlatformType.Serial), "ardupilot_cubeorange-bdshot"),
        (Platform(name="PX4 FMU v6U.x", platform_type=PlatformType.Serial), "ardupilot_px4_fmu_v6u_x"),
        (Platform(name="../../etc/passwd", platform_type=PlatformType.Serial), "ardupilot_______etc_passwd"),
    ],
)
def test_firmware_name_is_a_safe_file_name(platform: Platform, firmware_name: str) -> None:
    assert FirmwareManager.firmware_name(platform) == firmware_name


def serial(name: str) -> Platform:
    return Platform(name=name, platform_type=PlatformType.Serial)


NAVIGATOR = Platform(name="Navigator", platform_type=PlatformType.Linux)


@pytest.fixture(name="manager")
def fixture_manager(tmp_path: pathlib.Path) -> FirmwareManager:
    for folder in ("firmware", "defaults", "user_defaults"):
        (tmp_path / folder).mkdir()
    for shipped in ("ardupilot_pixhawk1", "ardupilot_pixhawk4", "ardupilot_navigator"):
        (tmp_path / "defaults" / shipped).write_text(shipped)
    return FirmwareManager(tmp_path / "firmware", tmp_path / "defaults", tmp_path / "user_defaults")


def save_user_default(manager: FirmwareManager, name: str) -> pathlib.Path:
    path = manager.user_defaults_folder / f"{name}_default"
    path.write_text(name)
    return path


@pytest.mark.parametrize(
    "platform, legacy_name",
    [
        (serial("MatekH743"), "ardupilot_genericserial"),
        (serial("CubeOrangePlus"), "ardupilot_cubeorange"),
        (serial("CubeOrange"), "ardupilot_cubeorange"),
        (serial("Pixhawk6X"), "ardupilot_pixhawk6x"),
        (serial("Pixhawk6X"), "ardupilot_genericserial"),
    ],
)
def test_user_default_saved_under_legacy_name_is_found(
    manager: FirmwareManager, platform: Platform, legacy_name: str
) -> None:
    saved = save_user_default(manager, legacy_name)
    assert manager.is_default_firmware_available(platform)
    assert manager.default_firmware_path(platform) == saved


def test_user_default_saved_under_new_name_comes_first(manager: FirmwareManager) -> None:
    save_user_default(manager, "ardupilot_cubeorange")
    saved = save_user_default(manager, "ardupilot_cubeorangeplus")
    assert manager.default_firmware_path(serial("CubeOrangePlus")) == saved


def test_shipped_defaults_ignore_other_boards_legacy_defaults(manager: FirmwareManager) -> None:
    save_user_default(manager, "ardupilot_genericserial")
    assert manager.default_firmware_path(serial("Pixhawk1")) == manager.defaults_folder / "ardupilot_pixhawk1"
    assert manager.default_firmware_path(NAVIGATOR) == manager.defaults_folder / "ardupilot_navigator"


def test_no_default_firmware_available(manager: FirmwareManager) -> None:
    save_user_default(manager, "ardupilot_cubeorange")
    assert not manager.is_default_firmware_available(serial("MatekH743"))
    assert not manager.is_default_firmware_available(Platform(name="Argonot", platform_type=PlatformType.Linux))


def test_default_firmware_is_saved_under_new_name(manager: FirmwareManager, tmp_path: pathlib.Path) -> None:
    save_user_default(manager, "ardupilot_genericserial")
    firmware = tmp_path / "MatekH743.apj"
    firmware.write_text("new")
    manager.save_default_firmware(firmware, serial("MatekH743"))
    assert manager.default_firmware_path(serial("MatekH743")) == manager.default_user_firmware_path(serial("MatekH743"))
    assert manager.default_firmware_path(serial("MatekH743")).read_text() == "new"
