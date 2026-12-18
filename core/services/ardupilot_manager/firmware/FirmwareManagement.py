import pathlib
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Awaitable, Callable, List, Optional

from exceptions import (
    FirmwareInstallFail,
    NoDefaultFirmwareAvailable,
    NoVersionAvailable,
    UnsupportedPlatform,
)
from firmware.FirmwareDownload import FirmwareDownloader
from firmware.FirmwareInstall import FirmwareInstaller
from loguru import logger
from typedefs import (
    Firmware,
    FirmwareFormat,
    FlightController,
    Parameters,
    Platform,
    PlatformType,
    Vehicle,
    platform_to_legacy,
)

# The former platform enum matched these in the USB product of serial boards, any other one was GenericSerial. Its
# Pixhawk6X and Pixhawk6C only came from PX4 products, ArduPilot builds for them were GenericSerial too
LEGACY_PRODUCT_PLATFORMS = ["Pixhawk1", "Pixhawk4", "CubeOrange"]
LEGACY_GENERIC_SERIAL_PLATFORM = "GenericSerial"


class FirmwareManager:
    def __init__(
        self, firmware_folder: pathlib.Path, defaults_folder: pathlib.Path, user_defaults_folder: pathlib.Path
    ) -> None:
        self.firmware_folder = firmware_folder
        self.defaults_folder = defaults_folder
        self.user_defaults_folder = user_defaults_folder
        self.firmware_download = FirmwareDownloader()
        self.firmware_installer = FirmwareInstaller()

    @staticmethod
    def firmware_name(platform: Platform) -> str:
        """Get consistent firmware name for given platform."""
        # Serial platform names may come from USB product strings, which can contain spaces or slashes
        return f"ardupilot_{re.sub(r'[^a-z0-9_-]', '_', platform.name.lower())}"

    def firmware_path(self, platform: Platform) -> pathlib.Path:
        """Get firmware's path for given platform. This is the path where we expect to find
        a valid Ardupilot binary for Linux boards."""
        return pathlib.Path.joinpath(self.firmware_folder, self.firmware_name(platform))

    def default_user_firmware_path(self, platform: Platform) -> pathlib.Path:
        """Get path of user-defined default firmware for given platform."""
        return pathlib.Path.joinpath(self.user_defaults_folder, self.firmware_name(platform) + "_default")

    def default_user_params_path(self, platform: Platform) -> pathlib.Path:
        """Get path of user-defined default firmware for given platform."""
        return pathlib.Path.joinpath(self.user_defaults_folder, self.firmware_name(platform) + "params.params")

    @staticmethod
    def legacy_firmware_names(platform: Platform) -> List[str]:
        """Names the former platform enum gave the files of this serial board."""
        if platform.platform_type != PlatformType.Serial:
            return []
        legacy_names = [name for name in LEGACY_PRODUCT_PLATFORMS if name.lower() in platform.name.lower()]
        if not legacy_names:
            legacy_names = [platform_to_legacy(platform), LEGACY_GENERIC_SERIAL_PLATFORM]
        return [f"ardupilot_{name.lower()}" for name in dict.fromkeys(legacy_names)]

    def saved_user_firmware_path(self, platform: Platform) -> Optional[pathlib.Path]:
        """User-defined default firmware for given platform, including one saved under its legacy name."""
        names = [self.firmware_name(platform), *self.legacy_firmware_names(platform)]
        paths = [pathlib.Path.joinpath(self.user_defaults_folder, name + "_default") for name in names]
        return next((path for path in paths if path.is_file()), None)

    def default_firmware_path(self, platform: Platform) -> pathlib.Path:
        """Get path of default firmware for given platform."""
        return self.saved_user_firmware_path(platform) or pathlib.Path.joinpath(
            self.defaults_folder, self.firmware_name(platform)
        )

    def is_default_firmware_available(self, platform: Platform) -> bool:
        return pathlib.Path.is_file(self.default_firmware_path(platform))

    def is_firmware_installed(self, board: FlightController) -> bool:
        """Check if firmware for given platform is installed."""
        if board.type == PlatformType.Serial:
            # Assumes for now that a serial board always has a firmware installed, which is true most of the time
            # TODO: Validate if properly. The uploader tool seems capable of doing this.
            return True

        firmware_format = FirmwareDownloader._supported_firmware_formats[board.platform.platform_type]
        if firmware_format == FirmwareFormat.ELF:
            return pathlib.Path.is_file(self.firmware_path(board.platform))

        raise UnsupportedPlatform("Install check is not implemented for this platform.")

    async def get_available_firmwares(self, vehicle: Vehicle, board: FlightController) -> List[Firmware]:
        if board.platform.platform_type not in FirmwareDownloader._supported_firmware_formats:
            # Like the Manual board, which runs a firmware installed outside BlueOS
            return []
        firmwares: List[Firmware] = await self.firmware_download.get_available_versions(vehicle, board)
        if not firmwares:
            raise NoVersionAvailable(f"Failed to find any version for vehicle {vehicle}.")
        return firmwares

    async def install_firmware_from_file(
        self,
        new_firmware_path: pathlib.Path,
        board: FlightController,
        default_parameters: Optional[Parameters] = None,
        output_callback: Optional[Callable[[str, str], Awaitable[None]]] = None,
    ) -> None:
        if default_parameters is not None:
            if board.platform.platform_type == PlatformType.Serial:
                self.embed_params_into_apj(new_firmware_path, default_parameters)
            else:
                self.save_params_to_default_linux_path(board.platform, default_parameters)
        try:
            if board.type == PlatformType.Serial:
                await self.firmware_installer.install_firmware(new_firmware_path, board, None, output_callback)
            else:
                await self.firmware_installer.install_firmware(
                    new_firmware_path, board, self.firmware_path(board.platform), output_callback
                )
            logger.info(f"Succefully installed firmware for {board.name}.")
        except Exception as error:
            raise FirmwareInstallFail(f"Could not install firmware: {error}") from error

    def embed_params_into_apj(self, firmware_path: Path, default_parameters: Parameters) -> None:
        # create a temporary file
        with tempfile.NamedTemporaryFile(mode="w+", delete=False) as temp:
            # write each parameter to the file
            for param, value in default_parameters.params.items():
                temp.write(f"{param}={value}\n")
            # make sure all data is written to the file
            temp.flush()
            # construct the command as a list of strings
            command = ["apj_tool.py", str(firmware_path), "--set-file", temp.name]
            # use subprocess.run to execute the command
            result = subprocess.run(command, capture_output=True, text=True, check=False)
            # check for errors
            if result.returncode != 0:
                logger.error(f"Error setting parameters: {result.stderr}")

        # clean up the temporary file
        Path(temp.name).unlink()

    def save_params_to_default_linux_path(self, platform: Platform, default_parameters: Optional[Parameters]) -> None:
        # write the params to the default params file as csv format
        if default_parameters:
            with open(self.default_user_params_path(platform), "w", encoding="utf-8") as f:
                for key in default_parameters.params.keys():
                    f.write(f"{key},{default_parameters.params[key]}\n")
        else:
            # if no params are provided, delete the file if it exists
            if self.default_user_params_path(platform).is_file():
                self.default_user_params_path(platform).unlink()

    # pylint: disable=too-many-arguments
    async def install_firmware_from_url(
        self,
        url: str,
        board: FlightController,
        makeDefault: bool = False,
        default_parameters: Optional[Parameters] = None,
        output_callback: Optional[Callable[[str, str], Awaitable[None]]] = None,
    ) -> pathlib.Path:
        """Download and install a firmware, returning the downloaded file."""
        if output_callback:
            await output_callback("stdout", f"Downloading firmware from {url}...")
        temporary_file = await self.firmware_download._download(url.strip())
        if output_callback:
            await output_callback("stdout", "Firmware downloaded successfully")
        if default_parameters is not None:
            if board.platform.platform_type == PlatformType.Serial:
                self.embed_params_into_apj(temporary_file, default_parameters)
            else:
                self.save_params_to_default_linux_path(board.platform, default_parameters)
        if makeDefault:
            self.save_default_firmware(temporary_file, board.platform)
        await self.install_firmware_from_file(temporary_file, board, default_parameters, output_callback)
        return temporary_file

    def save_default_firmware(self, firmware_path: pathlib.Path, platform: Platform) -> None:
        shutil.copy(firmware_path, self.default_user_firmware_path(platform))

    async def install_firmware_from_params(self, vehicle: Vehicle, board: FlightController, version: str = "") -> None:
        url = await self.firmware_download.get_download_url(vehicle, board, version)
        await self.install_firmware_from_url(url, board)

    async def restore_default_firmware(
        self, board: FlightController, output_callback: Optional[Callable[[str, str], Awaitable[None]]] = None
    ) -> None:
        if not self.is_default_firmware_available(board.platform):
            raise NoDefaultFirmwareAvailable(f"Default firmware not available for '{board.name}'.")

        await self.install_firmware_from_file(self.default_firmware_path(board.platform), board, None, output_callback)

    @staticmethod
    def validate_firmware(firmware_path: pathlib.Path, board: FlightController) -> None:
        FirmwareInstaller.validate_firmware(firmware_path, board)
