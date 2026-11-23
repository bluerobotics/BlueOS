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
# The ttyAMA number of a Pi 4 UART changes with the kernel and the boot files, the MMIO address of the UART does not.
PI4_UART_ADDRESSES = {"B": "0xFE201600", "E": "0xFE201800", "F": "0xFE201A00"}
SYSFS_TTY = Path("/sys/class/tty")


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
        ttys = {(tty / "iomem_base").read_text().strip(): tty.name for tty in SYSFS_TTY.glob("ttyAMA*")}
        endpoints = {"C": "/dev/ttyS0"}
        for port, address in PI4_UART_ADDRESSES.items():
            if address in ttys:
                endpoints[port] = f"/dev/{ttys[address]}"
            else:
                logger.warning(f"No serial device at address {address} for port {port}, skipping it")
        return self.existing_serials(endpoints)

    def detect(self) -> bool:
        if not get_cpu_type() == CpuType.PI4:
            return False
        required_ok = all(self.check_for_i2c_device(bus, address) for address, bus in self.required_devices.values())
        magnetometer_ok = any(
            self.check_for_i2c_device(bus, address) for address, bus in self.magnetometer_devices.values()
        )
        return required_ok and magnetometer_ok
