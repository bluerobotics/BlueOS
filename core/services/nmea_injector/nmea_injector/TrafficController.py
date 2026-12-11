#!/usr/bin/python

import asyncio
from enum import Enum
from typing import Annotated, Dict, List, Optional, Tuple, Union

import pynmea2
from commonwealth.mavlink_comm.MavlinkComm import MavlinkMessenger
from commonwealth.settings.manager import PydanticManager
from loguru import logger
from nmea_injector.exceptions import UnsupportedSocketKind
from nmea_injector.MavlinkNMEA import MavlinkGpsInput, parse_mavlink_from_sentence
from nmea_injector.settings import NmeaInjectorSettingsSpecV1, SettingsV1
from pydantic import BaseModel, Field


class SocketKind(str, Enum):
    """Available server sockets"""

    UDP = "UDP"
    TCP = "TCP"


class NMEASocket(BaseModel):
    """NMEA server socket.
    Serializable model containing the necessary information (network and mavlink-wise) used to specify a socket."""

    kind: SocketKind
    port: Annotated[int, Field(gt=1023, lt=65536)]
    component_id: Annotated[int, Field(gt=25, lt=250)]

    def __str__(self) -> str:
        return f"{self.kind}:{self.port}"

    def __hash__(self) -> int:
        return hash(str(self))

    @staticmethod
    def from_settings_spec(settings_spec: NmeaInjectorSettingsSpecV1) -> "NMEASocket":
        return NMEASocket(
            kind=settings_spec.kind,
            port=settings_spec.port,
            component_id=settings_spec.component_id,
        )

    def to_settings_spec(self) -> NmeaInjectorSettingsSpecV1:
        return NmeaInjectorSettingsSpecV1(
            kind=self.kind,
            port=self.port,
            component_id=self.component_id,
        )


MAX_NMEA_BUFFER_SIZE = 1024


class _BaseNmeaProtocol(asyncio.BaseProtocol):
    """Shared protocol logic for decoding, parsing, and forwarding NMEA sentences."""

    def __init__(self, component_id: int) -> None:
        self.mavlink2rest = MavlinkMessenger()
        self.mavlink2rest.set_component_id(component_id)
        self.transport: Optional[asyncio.BaseTransport] = None

    def _feed_reader(self, reader: pynmea2.NMEAStreamReader, text: str) -> None:
        for sentence in reader.next(text):
            if isinstance(sentence, Exception):
                logger.debug(f"Dropping NMEA sentence for component {self.mavlink2rest.component_id}: {sentence}")
                continue
            try:
                logger.debug(f"Message received for component {self.mavlink2rest.component_id}: {sentence}")
                mavlink_package = parse_mavlink_from_sentence(sentence)
            except Exception as error:
                logger.debug(f"Dropping NMEA sentence for component {self.mavlink2rest.component_id}: {error}")
                continue

            asyncio.create_task(TrafficController.forward_message(mavlink_package, self.mavlink2rest))
            logger.info("Successfully forwarded mavlink coordinates package.")


class TcpNmeaProtocol(_BaseNmeaProtocol, asyncio.Protocol):
    """Protocol class used to interface with Python's TCP Transport API."""

    def __init__(self, component_id: int) -> None:
        super().__init__(component_id)
        self._stream_reader = pynmea2.NMEAStreamReader(errors="yield")

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        """Behavior when a new connection is stablished."""
        logger.debug(f"New TCP connection with {transport.get_extra_info('peername')}.")
        self.transport = transport

    def data_received(self, data: bytes) -> None:
        """What happens when data is received from a client socket."""
        if not data:
            return

        self._feed_reader(self._stream_reader, data.decode("ascii", errors="replace"))

        if len(self._stream_reader.buffer) > MAX_NMEA_BUFFER_SIZE:
            logger.debug(
                f"Discarding oversized incomplete NMEA buffer ({len(self._stream_reader.buffer)} bytes) "
                f"for component {self.mavlink2rest.component_id}."
            )
            self._stream_reader.buffer = ""

    def eof_received(self) -> Optional[bool]:
        """Flush any buffered sentence before closing the connection."""
        if self._stream_reader.buffer:
            self._feed_reader(self._stream_reader, "\n")
            self._stream_reader.buffer = ""
        return False


class UdpNmeaProtocol(_BaseNmeaProtocol, asyncio.DatagramProtocol):
    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        """Behavior when a new connection is stablished."""
        logger.debug(f"New UDP connection with {transport.get_extra_info('peername')}.")
        self.transport = transport

    def datagram_received(self, data: bytes, addr: Tuple[str, int]) -> None:
        """What happens when data is received from a client socket."""
        text = data.decode("ascii", errors="replace")
        if not text:
            return
        if not text.endswith("\n"):
            text += "\n"
        self._feed_reader(pynmea2.NMEAStreamReader(errors="yield"), text)


class TrafficController:
    """Responsible for managing NMEA server sockets and traffic NMEA data between them and the Mavlink channel."""

    def __init__(self) -> None:
        self._socks: Dict[NMEASocket, Union[asyncio.AbstractServer, asyncio.BaseTransport]] = {}
        self._settings_manager = PydanticManager("nmea-injector", SettingsV1)

    async def load_socks_from_settings(self) -> None:
        self._settings_manager.load()
        for nmea_settings_spec in self._settings_manager.settings.specs:
            await self.add_sock(NMEASocket.from_settings_spec(nmea_settings_spec))

    def get_socks(self) -> List[NMEASocket]:
        """Retrieve information about available server sockets."""
        return list(self._socks)

    async def add_sock(self, sock: NMEASocket) -> None:
        """Open a new network server socket and asynchronously wait for connections to arrive."""
        loop = asyncio.get_running_loop()
        server_socket: Union[asyncio.AbstractServer, asyncio.BaseTransport]
        if sock.kind == SocketKind.TCP:
            server_socket = await loop.create_server(lambda: TcpNmeaProtocol(sock.component_id), "0.0.0.0", sock.port)
        elif sock.kind == SocketKind.UDP:
            server_socket, _ = await loop.create_datagram_endpoint(
                lambda: UdpNmeaProtocol(sock.component_id), local_addr=("0.0.0.0", sock.port)
            )
        else:
            raise UnsupportedSocketKind(f"Got {sock.kind}. Expected one of: {[kind.value for kind in SocketKind]}.")
        self._socks[sock] = server_socket
        settings_spec = sock.to_settings_spec()
        if settings_spec not in self._settings_manager.settings.specs:
            self._settings_manager.settings.specs.append(settings_spec)
            self._settings_manager.save()
        logger.debug(f"Added new sock: {sock}.")

    def remove_sock(self, sock: NMEASocket) -> None:
        """Remove existing socket."""
        server_socket = self._socks.pop(sock, None)
        if server_socket is None:
            raise ValueError(f"Socket {sock} does not exist.")
        server_socket.close()
        self._settings_manager.settings.specs.remove(sock.to_settings_spec())
        self._settings_manager.save()
        logger.debug(f"Removed sock. Socks now: {self.get_socks()}.")

    @staticmethod
    def parse_mavlink_package(nmea_msg: str) -> MavlinkGpsInput:
        """Transform NMEA message into proper Mavlink GPS_INPUT package."""
        nmea_sentence = pynmea2.parse(nmea_msg)
        return parse_mavlink_from_sentence(nmea_sentence)

    @staticmethod
    async def forward_message(message: MavlinkGpsInput, mavlink2rest: MavlinkMessenger) -> None:
        """Forward Mavlink message package to Mavlink2Rest, on the specified component ID."""
        await mavlink2rest.send_mavlink_message(message.model_dump())

    def __del__(self) -> None:
        for server_socket in self._socks.values():
            server_socket.close()
