import asyncio
import json
import random
import socket
from typing import Any, Generator, List, Optional
from unittest.mock import AsyncMock

import pytest
from nmea_injector.TrafficController import (
    NMEASocket,
    SocketKind,
    TcpNmeaProtocol,
    TrafficController,
    UdpNmeaProtocol,
)
from nmeasim.simulator import Simulator
from pyfakefs.fake_filesystem import FakeFilesystem
from pyfakefs.fake_filesystem_unittest import Patcher

# Global test parameters
SERVER_HOST = "127.0.0.1"
SERVER_PORT = 27000
COMPONENT_ID = 220
SERVER_ADDR = (SERVER_HOST, SERVER_PORT)

# pyfakefs fixture
@pytest.fixture
def fs() -> Generator[Optional[FakeFilesystem], None, None]:
    patcher = Patcher()
    patcher.setUp()
    yield patcher.fs
    patcher.tearDown()


# pylint: disable=unused-argument
# pylint: disable=redefined-outer-name


@pytest.mark.asyncio
async def test_endpoint_management_pipeline(fs: FakeFilesystem) -> None:
    for sock_kind in [SocketKind.UDP, SocketKind.TCP]:
        controller = TrafficController()
        test_sock = NMEASocket(kind=sock_kind, port=SERVER_PORT, component_id=COMPONENT_ID)

        for _ in range(10):
            try:
                await controller.add_sock(test_sock)
                break
            except OSError:
                # Port already in use, wait
                await asyncio.sleep(1)

        available_socks = controller.get_socks()
        assert len(available_socks) == 1
        controller._settings_manager.load()
        assert test_sock.to_settings_spec() in controller._settings_manager.settings.specs

        assert available_socks[0].kind == test_sock.kind
        assert available_socks[0].port == test_sock.port
        assert available_socks[0].component_id == test_sock.component_id

        controller.remove_sock(test_sock)
        available_socks = controller.get_socks()
        assert len(available_socks) == 0
        controller._settings_manager.load()
        assert test_sock.to_settings_spec() not in controller._settings_manager.settings.specs


@pytest.mark.asyncio
async def test_endpoint_communication(fs: FakeFilesystem, monkeypatch: pytest.MonkeyPatch) -> None:
    mock_send_mavlink_message = AsyncMock()

    monkeypatch.setattr(
        "nmea_injector.TrafficController.MavlinkMessenger.send_mavlink_message", mock_send_mavlink_message
    )

    for sock_kind in [SocketKind.UDP, SocketKind.TCP]:
        controller: Optional[TrafficController] = None
        for _ in range(10):
            try:
                controller = TrafficController()
                break
            except json.decoder.JSONDecodeError:
                await asyncio.sleep(1)
        if not controller:
            raise RuntimeError("Could not create controller.")
        test_sock = NMEASocket(kind=sock_kind, port=SERVER_PORT, component_id=COMPONENT_ID)
        for _ in range(10):
            try:
                await controller.add_sock(test_sock)
                break
            except OSError:
                # Port already in use, wait
                await asyncio.sleep(1)
        if controller.get_socks() != [test_sock]:
            raise RuntimeError("Could not add sock to controller.")

        sim = Simulator()
        with sim.lock:
            sim.gps.output = ("GGA",)
            sim.gps.lat = 12345

        for raw_sentence in list(sim.get_output(3)):
            test_msg = raw_sentence
            bytes_to_send = str.encode(test_msg)

            if sock_kind == SocketKind.UDP:
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.sendto(bytes_to_send, SERVER_ADDR)

            if sock_kind == SocketKind.TCP:
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.connect(SERVER_ADDR)
                sock.sendall(bytes_to_send)
                sock.shutdown(socket.SHUT_RD)
                sock.close()

            # Wait to make sure async protocol transfer has been completed
            await asyncio.sleep(0.1)
            original_msg = TrafficController.parse_mavlink_package(raw_sentence)
            args, _ = mock_send_mavlink_message.call_args
            forwarded_msg = args[0]
            assert original_msg.model_dump() == forwarded_msg


GGA_SENTENCE = b"$GPGGA,120000.00,0100.000,N,00100.000,E,1,08,0.9,5.0,M,0.0,M,,*5B\r\n"
GGA_NO_CRLF = b"$GPGGA,120000.00,0100.000,N,00100.000,E,1,08,0.9,5.0,M,0.0,M,,*5B"
GGA_NO_CHECKSUM = b"$GPGGA,120000.00,0100.000,N,00100.000,E,1,08,0.9,5.0,M,0.0,M,,"
GGA_NO_FIX = b"$GPGGA,,,,,,0,00,,,,,,,*66\r\n"
GGA_BAD_CHECKSUM = b"$GPGGA,120000.00,0100.000,N,00100.000,E,1,08,0.9,5.0,M,0.0,M,,*00\r\n"
GSV_SENTENCE = b"$GPGSV,2,1,08,01,40,083,46,02,17,308,41,12,07,344,39,14,22,228,45*75\r\n"
QUERY_SENTENCE = b"$CCGPQ,GGA*2B\r\n"


async def _run_tcp_chunks(
    chunks: List[bytes], expected_count: int, monkeypatch: pytest.MonkeyPatch
) -> tuple[List[Any], bool, List[dict[str, Any]]]:
    forwarded: List[Any] = []
    loop_errors: List[dict[str, Any]] = []
    done = asyncio.Event()

    async def record(message: Any, _messenger: Any) -> None:
        forwarded.append(message)
        if len(forwarded) >= expected_count:
            done.set()

    loop = asyncio.get_running_loop()
    previous_handler = loop.get_exception_handler()
    loop.set_exception_handler(lambda _loop, context: loop_errors.append(context))
    monkeypatch.setattr(TrafficController, "forward_message", staticmethod(record))

    try:
        server = await loop.create_server(lambda: TcpNmeaProtocol(COMPONENT_ID), SERVER_HOST, 0)
        try:
            sockname = server.sockets[0].getsockname()
            reader, writer = await asyncio.open_connection(sockname[0], sockname[1])
            try:
                for chunk in chunks:
                    writer.write(chunk)
                    await writer.drain()
                    await asyncio.sleep(0.02)
                if expected_count > 0:
                    await asyncio.wait_for(done.wait(), timeout=2.0)
                else:
                    await asyncio.sleep(0.05)
                closed_by_peer = reader.at_eof()
            finally:
                writer.close()
                await writer.wait_closed()
        finally:
            server.close()
            await server.wait_closed()
    finally:
        loop.set_exception_handler(previous_handler)

    return forwarded, closed_by_peer, loop_errors


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("chunks", "expected_count"),
    [
        ([GGA_SENTENCE, GGA_SENTENCE, GGA_SENTENCE], 3),
        ([GGA_SENTENCE + GGA_SENTENCE, GGA_SENTENCE], 3),
        ([GGA_NO_CRLF + b"\n" + GGA_NO_CRLF + b"\n"], 2),
        ([GGA_SENTENCE[:30], GGA_SENTENCE[30:], GGA_SENTENCE], 2),
        ([GGA_SENTENCE[:-4], GGA_SENTENCE[-4:]], 1),
        ([GSV_SENTENCE, GGA_SENTENCE], 1),
        ([QUERY_SENTENCE, GGA_SENTENCE], 1),
        ([GGA_BAD_CHECKSUM, GGA_SENTENCE], 1),
        ([GGA_NO_FIX, GGA_SENTENCE], 1),
        ([b"not a valid nmea sentence\r\n", GGA_SENTENCE], 1),
        ([b"\xff\xfe\x80\r\n", GGA_SENTENCE], 1),
        ([b"\xff\xfe" + GGA_SENTENCE, GGA_SENTENCE], 1),
        ([GGA_NO_CHECKSUM + b"\r\n", GGA_SENTENCE], 2),
        ([b"A" * 2048 + b"\r\n" + GGA_SENTENCE], 1),
        ([b"A" * 2048, b"\r\n" + GGA_SENTENCE], 1),
        ([b"A" * 2048, GGA_SENTENCE], 1),
    ],
)
async def test_tcp_stream_framing_and_error_isolation(
    chunks: List[bytes], expected_count: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    forwarded, closed_by_peer, loop_errors = await _run_tcp_chunks(chunks, expected_count, monkeypatch)
    assert len(forwarded) == expected_count
    assert not closed_by_peer
    assert not loop_errors


@pytest.mark.asyncio
async def test_tcp_split_at_every_byte_boundary(monkeypatch: pytest.MonkeyPatch) -> None:
    forwarded: List[Any] = []

    async def record(message: Any, _messenger: Any) -> None:
        forwarded.append(message)

    monkeypatch.setattr(TrafficController, "forward_message", staticmethod(record))

    for stream in (GGA_SENTENCE + GGA_SENTENCE, GGA_NO_CRLF + b"\n" + GGA_NO_CRLF + b"\n"):
        for split_at in range(1, len(stream)):
            forwarded.clear()
            protocol = TcpNmeaProtocol(COMPONENT_ID)
            protocol.data_received(stream[:split_at])
            protocol.data_received(stream[split_at:])
            await asyncio.sleep(0)
            assert len(forwarded) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [GGA_NO_CRLF, GGA_NO_CHECKSUM])
async def test_tcp_eof_flushes_unterminated_sentence(payload: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    forwarded: List[Any] = []

    async def record(message: Any, _messenger: Any) -> None:
        forwarded.append(message)

    monkeypatch.setattr(TrafficController, "forward_message", staticmethod(record))

    protocol = TcpNmeaProtocol(COMPONENT_ID)
    protocol.data_received(payload)
    await asyncio.sleep(0)
    assert len(forwarded) == 0

    protocol.eof_received()
    await asyncio.sleep(0)
    assert len(forwarded) == 1


@pytest.mark.asyncio
async def test_tcp_oversized_buffer_is_bounded_and_recovers(monkeypatch: pytest.MonkeyPatch) -> None:
    forwarded: List[Any] = []

    async def record(message: Any, _messenger: Any) -> None:
        forwarded.append(message)

    monkeypatch.setattr(TrafficController, "forward_message", staticmethod(record))

    protocol = TcpNmeaProtocol(COMPONENT_ID)
    for _ in range(5):
        protocol.data_received(b"A" * 512)
        assert len(protocol._stream_reader.buffer) <= 1024

    protocol.data_received(b"BBB\r\n" + GGA_SENTENCE)
    await asyncio.sleep(0)
    assert len(forwarded) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("datagrams", "expected_count"),
    [
        ([GGA_SENTENCE, GGA_SENTENCE], 2),
        ([GGA_SENTENCE + GGA_SENTENCE], 2),
        ([GGA_NO_CRLF], 1),
        ([GGA_NO_CHECKSUM], 1),
        ([GSV_SENTENCE + GGA_SENTENCE], 1),
        ([GGA_BAD_CHECKSUM + GGA_NO_FIX + QUERY_SENTENCE + GGA_SENTENCE], 1),
        ([b"\xff\xfe", b"", GGA_SENTENCE], 1),
        ([b"A" * 2048 + b"\r\n" + GGA_SENTENCE], 1),
    ],
)
async def test_udp_datagram_framing_and_error_isolation(
    datagrams: List[bytes], expected_count: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    forwarded: List[Any] = []
    loop_errors: List[dict[str, Any]] = []
    done = asyncio.Event()

    async def record(message: Any, _messenger: Any) -> None:
        forwarded.append(message)
        if len(forwarded) >= expected_count:
            done.set()

    loop = asyncio.get_running_loop()
    previous_handler = loop.get_exception_handler()
    loop.set_exception_handler(lambda _loop, context: loop_errors.append(context))
    monkeypatch.setattr(TrafficController, "forward_message", staticmethod(record))

    try:
        transport, _ = await loop.create_datagram_endpoint(
            lambda: UdpNmeaProtocol(COMPONENT_ID), local_addr=(SERVER_HOST, 0)
        )
        try:
            addr = transport.get_extra_info("sockname")
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
                for datagram in datagrams:
                    client.sendto(datagram, addr)
                    await asyncio.sleep(0.02)
            if expected_count > 0:
                await asyncio.wait_for(done.wait(), timeout=2.0)
        finally:
            transport.close()
    finally:
        loop.set_exception_handler(previous_handler)

    assert len(forwarded) == expected_count
    assert not loop_errors


@pytest.mark.asyncio
async def test_protocols_tolerate_corrupted_inputs(monkeypatch: pytest.MonkeyPatch) -> None:
    forwarded: List[Any] = []

    async def record(message: Any, _messenger: Any) -> None:
        forwarded.append(message)

    monkeypatch.setattr(TrafficController, "forward_message", staticmethod(record))

    rng = random.Random(42)
    alphabet = b"$*,0123456789ABCDEFabcdefGPRMCNVS\r\n \x00\xff"
    tcp_protocol = TcpNmeaProtocol(COMPONENT_ID)
    udp_protocol = UdpNmeaProtocol(COMPONENT_ID)

    for _ in range(1000):
        chunk = bytes(rng.choice(alphabet) for _ in range(rng.randint(0, 96)))
        tcp_protocol.data_received(chunk)
        udp_protocol.datagram_received(chunk, (SERVER_HOST, 12345))

    forwarded.clear()
    tcp_protocol.data_received(b"\r\n" + GGA_SENTENCE)
    udp_protocol.datagram_received(GGA_SENTENCE, (SERVER_HOST, 12345))
    await asyncio.sleep(0)
    assert len(forwarded) == 2
