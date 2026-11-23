import platform
from pathlib import Path
from typing import Any, ClassVar, Dict, List, Optional, Tuple

from commonwealth.utils.general import CpuType, get_cpu_type
from elftools.elf.elffile import ELFFile
from flight_controller_detector.linux.linux_boards import LinuxFlightController
from loguru import logger
from typedefs import Platform, Serial

# The ArduSub serial letter (-C = Serial1, -B = Serial3, -E = Serial4, -F = Serial5) comes from
# https://ardupilot.org/dev/docs/sitl-serial-mapping.html
# Navigator Pi4 UART devices by kernel major version.
KERNEL_5_SERIALS = {"C": "/dev/ttyS0", "B": "/dev/ttyAMA1", "E": "/dev/ttyAMA2", "F": "/dev/ttyAMA3"}
KERNEL_6_SERIALS = {"C": "/dev/ttyS0", "B": "/dev/ttyAMA3", "E": "/dev/ttyAMA4", "F": "/dev/ttyAMA5"}


class Navigator(LinuxFlightController):
    manufacturer: Optional[str] = "Blue Robotics"

    def __init__(self, **data: Any) -> None:
        name = "Navigator"
        plat = Platform.Navigator
        if platform.machine() == "aarch64":
            # edge case for 64-bit kernel on 32-bit userland...
            # let's check the arch of the running interpreter
            with open("/proc/self/exe", "rb") as f:
                elf_file = ELFFile(f)
                firm_arch = elf_file.get_machine_arch()
                # from https://github.com/eliben/pyelftools/blob/main/elftools/elf/elffile.py#L513
                if firm_arch == "AArch64":
                    name = "Navigator64"
                    plat = Platform.Navigator64
        super().__init__(**data, name=name, platform=plat)

    def detect(self) -> bool:
        return False

    def get_serials(self) -> List[Serial]:
        raise NotImplementedError

    @staticmethod
    def existing_serials(endpoints: Dict[str, str]) -> List[Serial]:
        """Serial refuses a device that does not exist, for example a UART overlay that is not active."""
        serials = []
        for port, endpoint in endpoints.items():
            if not Path(endpoint).exists():
                logger.warning(f"Serial device {endpoint} of port {port} does not exist, skipping it")
                continue
            serials.append(Serial(port=port, endpoint=endpoint))
        return serials


class NavigatorPi5(Navigator):
    required_devices: ClassVar[Dict[str, Tuple[int, int]]] = {
        "ADS1115": (0x48, 1),
        "BME280": (0x76, 1),
        "PCA9685": (0x40, 3),
    }

    magnetometer_devices: ClassVar[Dict[str, Tuple[int, int]]] = {
        "AK09915": (0x0C, 1),
        "IIS2MDC_0x1E": (0x1E, 1),
    }

    def get_serials(self) -> List[Serial]:
        return self.existing_serials(
            {"C": "/dev/ttyAMA0", "B": "/dev/ttyAMA2", "E": "/dev/ttyAMA3", "F": "/dev/ttyAMA4"}
        )

    def detect(self) -> bool:
        if not get_cpu_type() == CpuType.PI5:
            return False
        required_ok = all(self.check_for_i2c_device(bus, address) for address, bus in self.required_devices.values())
        magnetometer_ok = any(
            self.check_for_i2c_device(bus, address) for address, bus in self.magnetometer_devices.values()
        )
        return required_ok and magnetometer_ok


class NavigatorPi4(Navigator):
    required_devices: ClassVar[Dict[str, Tuple[int, int]]] = {
        "ADS1115": (0x48, 1),
        "BME280": (0x76, 1),
        "PCA9685": (0x40, 4),
    }

    magnetometer_devices: ClassVar[Dict[str, Tuple[int, int]]] = {
        "AK09915": (0x0C, 1),
        "IIS2MDC_0x1E": (0x1E, 1),
    }

    def get_serials(self) -> List[Serial]:
        # The kernel numbers the UARTs, so its major version picks the map and no host OS is needed.
        if int(platform.release().split(".")[0]) >= 6:
            return self.existing_serials(KERNEL_6_SERIALS)
        return self.existing_serials(KERNEL_5_SERIALS)

    def detect(self) -> bool:
        if not get_cpu_type() == CpuType.PI4:
            return False
        required_ok = all(self.check_for_i2c_device(bus, address) for address, bus in self.required_devices.values())
        magnetometer_ok = any(
            self.check_for_i2c_device(bus, address) for address, bus in self.magnetometer_devices.values()
        )
        return required_ok and magnetometer_ok
