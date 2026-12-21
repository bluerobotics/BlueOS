import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Set

import flight_controller_detector.Detector as detector_module
import pytest
from flight_controller_detector import serial_identification
from flight_controller_detector.Detector import Detector
from flight_controller_detector.serial_identification import SerialPortBusy


@dataclass
class FakePort:  # pylint: disable=too-many-instance-attributes
    device: str
    product: Optional[str] = None
    manufacturer: Optional[str] = None
    vid: Optional[int] = 0x1209
    pid: Optional[int] = 0x5741
    serial_number: Optional[str] = "1234"
    usb_device_path: Optional[str] = "/sys/devices/usb1/1-1"
    location: Optional[str] = "1-1:1.0"

    @property
    def name(self) -> str:
        return self.device.rsplit("/", 1)[-1]


class FakeProbes:
    """Board ids answered on each device, by MAVLink and by the bootloader protocol, and devices held by another
    process."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.mavlink: Dict[str, int] = {}
        self.bootloader: Dict[str, int] = {}
        self.busy: Set[str] = set()
        self.probed: List[str] = []
        # Bootloaders asked to boot their application after answering
        self.booted: List[str] = []
        self.ports: List[FakePort] = []
        monkeypatch.setattr(detector_module, "comports", lambda: self.ports)
        monkeypatch.setattr(detector_module, "get_board_id", self.get_board_id)
        monkeypatch.setattr(Detector, "_ask_bootloader_for_board_id_sync", self.ask_bootloader)

    async def get_board_id(self, device: str) -> Optional[int]:
        self.probed.append(device)
        if device in self.busy:
            raise SerialPortBusy(device)
        return self.mavlink.get(device)

    def ask_bootloader(self, device: str, boot: bool = True) -> Optional[int]:
        self.probed.append(device)
        if device in self.busy:
            raise SerialPortBusy(device)
        if boot:
            self.booted.append(device)
        return self.bootloader.get(device)


@pytest.fixture(name="proc", autouse=True)
def fixture_proc(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Empty /proc for the port holder scan, so tests don't depend on the ports the host running them has open."""
    proc = tmp_path / "proc"
    proc.mkdir()
    monkeypatch.setattr(serial_identification, "PROC_PATH", str(proc))
    return proc


def open_by_process(proc: Path, pid: int, *targets: str) -> None:
    fd_dir = proc / str(pid) / "fd"
    fd_dir.mkdir(parents=True)
    for fd, target in enumerate(targets):
        (fd_dir / str(fd)).symlink_to(target)


@pytest.fixture(name="probes")
def fixture_probes(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeProbes]:
    Detector.invalidate_detection()
    # Every container of the class is a cache, a new one is reset without listing it here
    for name, value in list(vars(Detector).items()):
        if not name.startswith("__") and isinstance(value, (dict, set, list)):
            monkeypatch.setattr(Detector, name, type(value)())
    # A lock that ever waited is bound to the event loop of that test
    monkeypatch.setattr(Detector, "_probing_lock", asyncio.Lock())
    yield FakeProbes(monkeypatch)
    Detector.invalidate_detection()
