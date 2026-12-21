import asyncio
import time
from contextlib import contextmanager
from typing import Dict, Iterator, List, Optional, Sequence, Set, Tuple

from commonwealth.utils.decorators import temporary_cache
from commonwealth.utils.general import is_running_as_root
from flight_controller_detector.bootloader.px4_bootloader import PX4BootLoader
from flight_controller_detector.linux.detector import LinuxFlightControllerDetector
from flight_controller_detector.mavlink_board_id import get_board_id
from flight_controller_detector.serial_identification import (
    SerialPortBusy,
    is_bootloader_product,
    is_plausible_autopilot,
    is_usb_port,
    open_probe_port,
    serial_platform_name,
)
from loguru import logger
from serial.tools.list_ports_linux import SysFS, comports
from typedefs import FlightController, FlightControllerFlags, Platform, PlatformType

BOOTLOADER_CACHE_SECONDS = 60
# A board that just showed up may still be booting, its ports are probed on every pass for this long
NEW_PORT_SECONDS = 10

# https://github.com/mavlink/qgroundcontrol/blob/f68674f47b0ca03f23a50753280516b6fa129545/src/Vehicle/VehicleSetup/FirmwareUpgradeController.cc#L43
# Bootloaders of px4_fmu-v3_default report a simulated board id, the board is an fmu-v2 with more flash
PX4_FMU_V3_DEFAULT_BOARD_ID = 255
PX4_FMU_V2_BOARD_ID = 9

# (vid, pid, serial number, USB device path, product, manufacturer). The product tells apart builds sharing the same
# hardware, like Pixhawk1 and fmuv3
UsbIdentity = Tuple[Optional[int], Optional[int], Optional[str], Optional[str], Optional[str], Optional[str]]


class ProbingPaused(Exception):
    """Probing was paused while a probe pass was running."""


class Detector:
    # (device, USB serial number) -> (time of the probe, board id)
    _bootloader_cache: Dict[Tuple[str, Optional[str]], Tuple[float, int]] = {}
    # (device, USB identity) of ports where a probe found no board
    _no_board_cache: Set[Tuple[str, UsbIdentity]] = set()
    # (device, USB identity) -> board a probe found there, bootloaders excluded. Flashing another build changes the USB
    # product, so its identity, and installs run invalidate_caches()
    _detected_boards: Dict[Tuple[str, UsbIdentity], FlightController] = {}
    # (device, USB identity) -> time it was first seen by a probe pass
    _first_seen: Dict[Tuple[str, UsbIdentity], float] = {}
    # Device path -> identity of the USB device last probed there. Kept by invalidate_caches(), since the running
    # board's port can't be probed again while the router holds it
    _port_identities: Dict[str, UsbIdentity] = {}
    # USB serial number -> board id last detected on it. Kept by invalidate_caches(), it lets a bootloader whose port
    # is held by the router be listed with the board id its firmware reported
    _board_ids_by_serial: Dict[str, int] = {}
    _probing_pauses = 0
    _probing_lock = asyncio.Lock()
    _last_serial_boards: List[FlightController] = []

    @classmethod
    @contextmanager
    def pause_probing(cls) -> Iterator[None]:
        """Keep serial detection from opening any port, e.g. while the firmware uploader talks to the board.

        A probe pass already running stops before its next port, use wait_for_idle() to wait for its current one.
        """
        cls._probing_pauses += 1
        try:
            yield
        finally:
            cls._probing_pauses -= 1

    @classmethod
    def is_probing_paused(cls) -> bool:
        return cls._probing_pauses > 0

    @classmethod
    async def wait_for_idle(cls) -> None:
        """Wait for the probe pass in flight, if any, to release the ports."""
        async with cls._probing_lock:
            pass

    @classmethod
    async def detect_linux_board(cls) -> Optional[FlightController]:
        for _i in range(5):
            board = cls._detect_linux_board()
            if board:
                return board
            await asyncio.sleep(0.1)
        return None

    @classmethod
    def _detect_linux_board(cls) -> Optional[FlightController]:
        """Returns Linux board if connected.
        Check for connection using the sensors on the I²C and SPI buses.

        Returns:
            Optional[FlightController]: Return FlightController if connected, None otherwise.
        """
        return LinuxFlightControllerDetector.detect_boards()

    @staticmethod
    def is_serial_bootloader(port: SysFS) -> bool:
        return is_bootloader_product(port.product)

    @staticmethod
    def _ask_bootloader_for_board_id_sync(device: str, boot: bool = True) -> Optional[int]:
        """
        Synchronous implementation of bootloader board_id retrieval.
        Internal function - use ask_bootloader_for_board_id() instead.
        Raises SerialPortBusy if another process holds the port.
        A board that answered stays in its bootloader unless `boot` asks it to boot its application.
        """
        try:
            # Debug only, a port held by the router is asked again on every pass
            logger.debug(f"asking bootloader for board id on {device}")
            with open_probe_port(device) as ser:
                bootloader = PX4BootLoader(ser)
                try:
                    return bootloader.get_board_info().board_id
                finally:
                    if boot:
                        bootloader.boot()
        except SerialPortBusy:
            raise
        except Exception as error:
            # Any device with a bootloader-like product name lands here, the probe must never break the detection
            logger.warning(f"Error asking bootloader for board id on {device}: {error}")
            return None

    @classmethod
    async def ask_bootloader_for_board_id(cls, port: SysFS, keep_bootloader: bool = False) -> Optional[int]:
        """Board id of a bootloader, see detect_serial_flight_controllers for `keep_bootloader`."""
        key = (port.device, port.serial_number)
        cached = cls._bootloader_cache.get(key)
        if cached is not None and time.monotonic() - cached[0] < BOOTLOADER_CACHE_SECONDS:
            return cached[1]
        known_board_id = cls._known_board_id(port) if keep_bootloader else None
        if known_board_id is not None:
            # Also keeps the probes of later passes off the port until the install pauses probing
            cls._bootloader_cache[key] = (time.monotonic(), known_board_id)
            return known_board_id
        board_id = await asyncio.to_thread(cls._ask_bootloader_for_board_id_sync, port.device, not keep_bootloader)
        if board_id == PX4_FMU_V3_DEFAULT_BOARD_ID:
            board_id = PX4_FMU_V2_BOARD_ID
        if board_id is not None:
            cls._bootloader_cache[key] = (time.monotonic(), board_id)
        return board_id

    @staticmethod
    def _usb_interface_number(port: SysFS) -> int:
        # location looks like "1-1.2:1.0", the number after the last dot is the USB interface
        try:
            return int(port.location.rsplit(".", 1)[1])
        except (AttributeError, IndexError, ValueError):
            return 0

    @staticmethod
    def _usb_identity(port: SysFS) -> UsbIdentity:
        return (port.vid, port.pid, port.serial_number, port.usb_device_path, port.product, port.manufacturer)

    @staticmethod
    def _is_same_device(port: SysFS) -> bool:
        recorded = Detector._port_identities.get(port.device)
        return recorded is None or recorded == Detector._usb_identity(port)

    @staticmethod
    async def _detect_serial_port(
        port: SysFS, known_boards: Sequence[FlightController], keep_bootloaders: bool
    ) -> Optional[FlightController]:
        if not is_plausible_autopilot(port):
            return None

        is_bootloader = Detector.is_serial_bootloader(port)
        if not is_bootloader and Detector._is_same_device(port):
            # The running board's port is held exclusively by the router, probing it would fail
            known_board = next((board for board in known_boards if board.path == port.device), None)
            if known_board is not None:
                return known_board

        # Cleared when the device leaves or, for ports that had a board, when invalidate_caches() runs (installs):
        # opening a port can reset the device and an unresponsive bootloader takes seconds to give up
        port_key = (port.device, Detector._usb_identity(port))
        if port_key in Detector._no_board_cache or port_key in Detector._detected_boards:
            return Detector._detected_boards.get(port_key)

        try:
            board_id = await Detector.ask_bootloader_for_board_id(port, keep_bootloaders) if is_bootloader else None
            if board_id is None:
                board_id = await get_board_id(port.device)
        except SerialPortBusy:
            # Whether it has a board is unknown, so it is never cached as without one. When the running board reboots
            # into its bootloader the router reopens the port, the bootloader is still listed so it can be flashed
            logger.debug(f"{port.device} is busy, probing it again on a later pass")
            # Only listed, so the last bootloader probe is used past its cache time, the entry isn't renewed here
            cached = Detector._bootloader_cache.get((port.device, port.serial_number))
            board_id = cached[1] if cached is not None else Detector._known_board_id(port)
            return Detector._serial_flight_controller(port, board_id, True) if is_bootloader else None

        if board_id is None:
            now = time.monotonic()
            if now - Detector._first_seen.get(port_key, now) > NEW_PORT_SECONDS:
                Detector._no_board_cache.add(port_key)
            return None

        Detector._no_board_cache.discard(port_key)
        Detector._port_identities[port.device] = Detector._usb_identity(port)
        if port.serial_number is not None:
            Detector._board_ids_by_serial[port.serial_number] = board_id
        board = Detector._serial_flight_controller(port, board_id, is_bootloader)
        if not is_bootloader:
            Detector._detected_boards[port_key] = board
        return board

    @staticmethod
    def _known_board_id(port: SysFS) -> Optional[int]:
        """Board id last detected with the USB serial number of this port, without opening it.

        A serial number identifies one board, while another board can show up on the same device path.
        """
        return Detector._board_ids_by_serial.get(port.serial_number) if port.serial_number is not None else None

    @staticmethod
    def _serial_flight_controller(port: SysFS, board_id: Optional[int], is_bootloader: bool) -> FlightController:
        return FlightController(
            name=port.product or port.name,
            manufacturer=port.manufacturer,
            platform=Platform(name=serial_platform_name(port.product), platform_type=PlatformType.Serial),
            path=port.device,
            # PX4 reports its USB PID as board_version, which leaves no ArduPilot board id in the upper 16 bits
            ardupilot_board_id=board_id or None,
            flags=[FlightControllerFlags.is_bootloader] if is_bootloader else [],
        )

    @classmethod
    async def detect_serial_flight_controllers(
        cls,
        known_boards: Tuple[FlightController, ...] = (),
        keep_bootloaders: bool = False,
    ) -> List[FlightController]:
        """Check if a standalone flight controller is connected via USB.

        While probing is paused (see pause_probing) no port is opened and the last detection result is returned.

        Arguments:
            known_boards: Boards already in use, reused without probing when their port is still present.
            keep_bootloaders: Set by installs and the board lists, as a board in its bootloader may be about to be
                flashed: a bootloader is then only opened when its board id is unknown and is left in its bootloader.
                Otherwise (autopilot starts, restarts and board switches) a bootloader that answers is asked to boot its
                application, so a board caught in its bootloader by a probe still starts.

        Returns:
            List[FlightController]: List with connected serial flight controller.
        """
        if cls.is_probing_paused():
            logger.debug("Serial probing is paused, reusing the last detected serial boards.")
            return list(cls._last_serial_boards)
        try:
            async with cls._probing_lock:
                boards = await cls._probe_serial_flight_controllers(known_boards, keep_bootloaders)
        except ProbingPaused:
            logger.debug("Serial probing was paused during a probe pass, reusing the last detected serial boards.")
            return list(cls._last_serial_boards)
        cls._last_serial_boards = boards
        return list(boards)

    @staticmethod
    # Only called with _probing_lock held, the cache does not coalesce concurrent async calls
    @temporary_cache(timeout_seconds=5)
    async def _probe_serial_flight_controllers(
        known_boards: Tuple[FlightController, ...], keep_bootloaders: bool
    ) -> List[FlightController]:
        usb_devices: Dict[str, List[SysFS]] = {}
        for port in comports():
            if is_usb_port(port):
                # usb_device_path property will be the same for two serial connections using the same USB port
                usb_devices.setdefault(port.usb_device_path, []).append(port)

        present = {(port.device, Detector._usb_identity(port)) for ports in usb_devices.values() for port in ports}
        Detector._no_board_cache &= present
        for key in set(Detector._detected_boards) - present:
            del Detector._detected_boards[key]
        for key in set(Detector._first_seen) - present:
            del Detector._first_seen[key]
        now = time.monotonic()
        for key in present:
            Detector._first_seen.setdefault(key, now)

        boards = []
        for ports in sorted(usb_devices.values(), key=lambda ports: min(port.name for port in ports)):
            for port in sorted(ports, key=lambda port: (Detector._usb_interface_number(port), port.name)):
                if Detector.is_probing_paused():
                    raise ProbingPaused()
                board = await Detector._detect_serial_port(port, known_boards, keep_bootloaders)
                if board is not None:
                    boards.append(board)
                    break

        logger.debug(f"detected serial boards: {boards}")
        return boards

    @classmethod
    def invalidate_detection(cls) -> None:
        """Detect again on the next call, ports known to have no board are still skipped and detected boards reused."""
        cls._probe_serial_flight_controllers.invalidate()  # type: ignore[attr-defined]

    @classmethod
    def _had_board(cls, port_key: Tuple[str, UsbIdentity]) -> bool:
        device, identity = port_key
        return cls._port_identities.get(device) == identity or identity[2] in cls._board_ids_by_serial

    @classmethod
    def invalidate_caches(cls) -> None:
        cls.invalidate_detection()
        cls._bootloader_cache.clear()
        # Unrelated devices stay skipped. A board behind a USB-serial adapter reboots without leaving USB and can take
        # longer than NEW_PORT_SECONDS to answer, so ports that had a board are probed again
        cls._no_board_cache -= {port_key for port_key in cls._no_board_cache if cls._had_board(port_key)}
        cls._detected_boards.clear()
        cls._first_seen.clear()

    @classmethod
    def usb_serial_number(cls, device: Optional[str]) -> Optional[str]:
        """USB serial number of the board last detected on this device path."""
        identity = cls._port_identities.get(device) if device is not None else None
        return identity[2] if identity is not None else None

    @staticmethod
    def detect_sitl() -> FlightController:
        return FlightController(name="SITL", manufacturer="ArduPilot Team", platform=Platform.SITL())

    @staticmethod
    def detect_manual() -> FlightController:
        return FlightController(
            name="Manual", manufacturer="Manual", platform=Platform(name="Manual", platform_type=PlatformType.Manual)
        )

    @classmethod
    async def detect(
        cls,
        include_sitl: bool = True,
        include_manual: bool = True,
        known_boards: Optional[Sequence[FlightController]] = None,
        keep_bootloaders: bool = False,
    ) -> List[FlightController]:
        """Return a list of available flight controllers

        Arguments:
            include_sitl {bool} -- To include or not SITL controllers in the returned list
            known_boards -- Serial boards already in use, see detect_serial_flight_controllers
            keep_bootloaders -- See detect_serial_flight_controllers

        Returns:
            List[FlightController]: List of available flight controllers
        """
        available: List[FlightController] = []

        available.extend(await cls.detect_serial_flight_controllers(tuple(known_boards or ()), keep_bootloaders))

        if include_sitl:
            available.append(Detector.detect_sitl())

        if include_manual:
            available.append(Detector.detect_manual())

        if not is_running_as_root():
            return available

        linux_board = await cls.detect_linux_board()
        if linux_board:
            available.append(linux_board)

        return available
