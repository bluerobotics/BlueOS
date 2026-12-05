from pathlib import Path
from typing import Protocol


class VirtualNavigator(Protocol):
    """A Navigator whose sensors and motors are simulated, so tests know what the vehicle really did"""

    def truth(self) -> dict[str, float]:
        """The simulator's own state: roll, pitch, yaw (rad), lat, lon (deg), pressure (the simulator's own baro, only
        its changes mean something)"""

    def pwm_us(self, channel: int) -> int:
        """The pulse width the PCA9685 gives to channel (0 is SERVO1)"""

    def copy_firmware_logs(self, destination: Path) -> list[Path]:
        """Copies the dataflash logs of the firmware, oldest first"""
