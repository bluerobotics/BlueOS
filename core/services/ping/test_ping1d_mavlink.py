import asyncio
import socket
import struct
from typing import List
from unittest.mock import AsyncMock, patch

import pytest
from brping import PING1D_DISTANCE_SIMPLE

from ping1d_mavlink import Ping1DMavlinkDriver


def distance_frame(distance_mm: int) -> bytes:
    payload = struct.pack("<2sHHBBIB", b"BR", 5, PING1D_DISTANCE_SIMPLE, 7, 0, distance_mm, 90)
    return payload + struct.pack("<H", sum(payload))


async def forward(chunks: List[bytes], stall: float = 0.0) -> List[int]:
    driver = Ping1DMavlinkDriver(True)
    send = AsyncMock()
    now = 100.0
    # Let the initial reconnect and rate limit elapse before injecting data.
    warmup = [b""] * 8
    polls = iter(enumerate(warmup + chunks, start=-len(warmup)))
    with driver.ping1d_io, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as server:
        server.bind(("127.0.0.1", 0))

        async def tick(delay: float) -> None:
            nonlocal now
            now += delay
            index, chunk = next(polls, (0, None))
            if chunk is None:
                raise asyncio.CancelledError
            if chunk:
                server.sendto(chunk, driver.ping1d_io.getsockname())
                # Delay the second read with its datagram already queued.
                if index == 1:
                    now += stall

        with (
            patch("ping1d_mavlink.asyncio.sleep", side_effect=tick),
            patch("ping1d_mavlink.time.perf_counter", side_effect=lambda: now),
            patch.object(driver.mavlink2rest, "send_mavlink_message", send),
            pytest.raises(asyncio.CancelledError),
        ):
            await driver.drive(server.getsockname()[1])
    return [call.args[0]["current_distance"] for call in send.call_args_list]


@pytest.mark.asyncio
@pytest.mark.parametrize("gap", [0, 1, 3])
async def test_distance_survives_empty_polls_between_fragments(gap: int) -> None:
    frame = distance_frame(3750)
    for split in range(1, len(frame)):
        assert await forward([frame[:split]] + [b""] * gap + [frame[split:]]) == [375], split


@pytest.mark.asyncio
async def test_incomplete_frame_expires_before_next_measurement() -> None:
    frame = distance_frame(3750)
    assert await forward([frame[:9]] + [b""] * 12 + [frame[9:], distance_frame(1250)]) == [125]
    assert await forward([frame[:9]] + [b""] * 12 + [distance_frame(1250)]) == [125]


@pytest.mark.asyncio
async def test_bad_checksum_and_rate_limit() -> None:
    frame = distance_frame(3750)
    corrupt = frame[:-1] + bytes([frame[-1] ^ 1])
    assert await forward([corrupt, frame, distance_frame(1250)]) == [375]


@pytest.mark.asyncio
@pytest.mark.parametrize("gap", [1, 3])
async def test_new_frame_after_truncated_report(gap: int) -> None:
    frame = distance_frame(3750)
    for split in range(1, len(frame)):
        assert await forward([frame[:split]] + [b""] * gap + [distance_frame(1250)]) == [125], split


@pytest.mark.asyncio
async def test_sync_bytes_in_distance_payload_are_not_a_new_frame() -> None:
    frame = distance_frame(0x5242)
    assert await forward([frame[:8], b"", frame[8:]]) == [2105]


@pytest.mark.asyncio
@pytest.mark.parametrize("read_gap_ms", [60, 200])
async def test_queued_fragment_survives_delayed_read(read_gap_ms: int) -> None:
    frame = distance_frame(3750)
    for split in range(1, len(frame)):
        assert await forward([frame[:split], frame[split:]], stall=(read_gap_ms - 10) / 1000) == [375], split


@pytest.mark.asyncio
async def test_rate_limit_drops_partial_frame() -> None:
    first, second, third = distance_frame(3750), distance_frame(2000), distance_frame(1250)
    assert await forward([first + second[:5], b"", b"", b"", second[5:], b"", third[:5], third[5:]]) == [375, 125]
