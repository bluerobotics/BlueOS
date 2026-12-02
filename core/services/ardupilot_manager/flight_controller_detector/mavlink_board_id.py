import asyncio
import struct
import time
from typing import Optional

import serial
from flight_controller_detector.serial_identification import (
    PROBE_BAUDRATE,
    PROBE_RESPONSE_TIMEOUT_SECONDS,
    SerialPortBusy,
    is_port_busy_error,
)
from loguru import logger

# MAVLink protocol constants
MAVLINK_V2_MAGIC = 0xFD
MAVLINK_V1_MAGIC = 0xFE
MAVLINK_V2_HEADER_LEN = 10
MAVLINK_V1_HEADER_LEN = 6
MAVLINK_CRC_LEN = 2
MAVLINK_SIGNATURE_LEN = 13
MAVLINK_IFLAG_SIGNED = 0x01
AUTOPILOT_VERSION_MSG_ID = 148
AUTOPILOT_VERSION_CRC_EXTRA = 178
AUTOPILOT_VERSION_PAYLOAD_LEN = 78
BOARD_ID_OFFSET = 28  # Offset in AUTOPILOT_VERSION payload where board_id is located
BOARD_ID_SHIFT = 16  # Shift to extract board type from full board_id (upper 16 bits)

# Prebuilt so the probe needs no MAVLink library. MAVLink 2 COMMAND_LONG (msgid 76) from sysid 255, compid 0, seq 0:
# command 512 (MAV_CMD_REQUEST_MESSAGE), param1 148 (AUTOPILOT_VERSION), params 2-7 zero and target system/component 0
# (broadcast). The 33 bytes payload is sent as 30, MAVLink 2 drops the trailing zeros (targets and confirmation)
REQUEST_AUTOPILOT_VERSION_MSG = bytes.fromhex(
    "fd1e000000ff004c0000000014430000000000000000000000000000000000000000000000000002ec38"
)


def x25_crc(data: bytes, crc: int = 0xFFFF) -> int:
    """CRC-16/MCRF4XX, the checksum used by MAVLink."""
    for byte in data:
        tmp = byte ^ (crc & 0xFF)
        tmp = (tmp ^ (tmp << 4)) & 0xFF
        crc = ((crc >> 8) ^ (tmp << 8) ^ (tmp << 3) ^ (tmp >> 4)) & 0xFFFF
    return crc


def _parse_frame_at(data: bytes, start: int) -> Optional[int]:
    """Return board_version of a valid AUTOPILOT_VERSION frame starting at `start`, None otherwise."""
    if data[start] == MAVLINK_V2_MAGIC:
        header_len = MAVLINK_V2_HEADER_LEN
        if start + header_len > len(data):
            return None
        msg_id = int.from_bytes(data[start + 7 : start + 10], "little")
        signature_len = MAVLINK_SIGNATURE_LEN if data[start + 2] & MAVLINK_IFLAG_SIGNED else 0
    else:
        header_len = MAVLINK_V1_HEADER_LEN
        if start + header_len > len(data):
            return None
        msg_id = data[start + 5]
        signature_len = 0

    payload_len = data[start + 1]
    if msg_id != AUTOPILOT_VERSION_MSG_ID or payload_len > AUTOPILOT_VERSION_PAYLOAD_LEN:
        return None

    payload_end = start + header_len + payload_len
    if payload_end + MAVLINK_CRC_LEN + signature_len > len(data):
        return None

    crc = x25_crc(data[start + 1 : payload_end] + bytes([AUTOPILOT_VERSION_CRC_EXTRA]))
    if crc != int.from_bytes(data[payload_end : payload_end + MAVLINK_CRC_LEN], "little"):
        return None

    # MAVLink 2 removes trailing zeros from the payload
    payload = data[start + header_len : payload_end].ljust(AUTOPILOT_VERSION_PAYLOAD_LEN, b"\x00")
    return int(struct.unpack_from("<I", payload, BOARD_ID_OFFSET)[0])


def parse_autopilot_version_board_id(data: bytes) -> Optional[int]:
    """board_version of the first valid MAVLink 1 or 2 AUTOPILOT_VERSION frame in `data`, frames with invalid length
    or CRC are ignored."""
    for start, byte in enumerate(data):
        if byte not in (MAVLINK_V2_MAGIC, MAVLINK_V1_MAGIC):
            continue
        board_version = _parse_frame_at(data, start)
        if board_version is not None:
            return board_version
    return None


def _get_board_id_sync(port_path: str) -> Optional[int]:
    """Raises SerialPortBusy if another process holds the port."""
    try:
        with serial.Serial(
            port_path, PROBE_BAUDRATE, timeout=PROBE_RESPONSE_TIMEOUT_SECONDS, exclusive=True, write_timeout=0
        ) as ser:
            ser.write(REQUEST_AUTOPILOT_VERSION_MSG)
            response_data = b""
            deadline = time.monotonic() + PROBE_RESPONSE_TIMEOUT_SECONDS
            while time.monotonic() < deadline:
                # Only read what's available in the buffer to avoid blocking
                if ser.in_waiting > 0:
                    response_data += ser.read(ser.in_waiting)
                    board_id = parse_autopilot_version_board_id(response_data)
                    if board_id is not None:
                        return board_id >> BOARD_ID_SHIFT
                else:
                    time.sleep(0.01)
            logger.debug(f"no board id found on {port_path}")
            return None

    except serial.SerialException as e:
        if is_port_busy_error(e):
            raise SerialPortBusy(port_path) from e
        logger.debug(f"Serial port error on {port_path}: {e}")
        return None
    except Exception as e:
        logger.error(f"Error getting board version on {port_path}: {e}")
        return None


async def get_board_id(port_path: str) -> Optional[int]:
    """ArduPilot board id (upper 16 bits of AUTOPILOT_VERSION.board_version) of the board answering on the port.

    Raises:
        SerialPortBusy: Another process, like the MAVLink router, holds the port, so whether it has a board is unknown
    """
    start = time.time()
    board_id = await asyncio.to_thread(_get_board_id_sync, port_path)
    end = time.time()
    logger.debug(f"get_board_id to port {port_path} took {end - start} seconds")
    return board_id
