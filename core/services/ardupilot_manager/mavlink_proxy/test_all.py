# pylint: disable=redefined-outer-name
import asyncio
import os
import pathlib
import pty
import re
import socket
import sys
import warnings
from typing import List, Set

import pytest
from pydantic import ValidationError

# import local library
sys.path.append(str(pathlib.Path(__file__).absolute().parent.parent))

from mavlink_proxy.AbstractRouter import AbstractRouter
from mavlink_proxy.Endpoint import Endpoint, EndpointType
from mavlink_proxy.MAVLinkRouter import MAVLinkRouter
from mavlink_proxy.MAVLinkServer import MAVLinkServer
from mavlink_proxy.MAVP2P import MAVP2P
from mavlink_proxy.MAVProxy import MAVProxy
from typedefs import TLogMode

_, slave_port = pty.openpty()
serial_port_name = os.ttyname(slave_port)


@pytest.fixture
def valid_output_endpoints() -> Set[Endpoint]:
    return {
        Endpoint(
            name="Test endpoint 1",
            owner="pytest",
            connection_type=EndpointType.UDPServer,
            place="0.0.0.0",
            argument=14551,
        ),
        Endpoint(
            name="Test endpoint 2",
            owner="pytest",
            connection_type=EndpointType.UDPClient,
            place="0.0.0.0",
            argument=14552,
        ),
        Endpoint(
            name="Test endpoint 3",
            owner="pytest",
            connection_type=EndpointType.TCPServer,
            place="0.0.0.0",
            argument=14553,
        ),
        Endpoint(
            name="Test endpoint 4",
            owner="pytest",
            connection_type=EndpointType.TCPClient,
            place="0.0.0.0",
            argument=14554,
        ),
        Endpoint(
            name="Test endpoint 5",
            owner="pytest",
            connection_type=EndpointType.Serial,
            place=serial_port_name,
            argument=57600,
        ),
    }


@pytest.fixture
def valid_master_endpoints() -> Set[Endpoint]:
    return {
        Endpoint(
            name="Master endpoint 1",
            owner="pytest",
            connection_type=EndpointType.UDPServer,
            place="0.0.0.0",
            argument=14550,
        ),
        Endpoint(
            name="Master endpoint 2",
            owner="pytest",
            connection_type=EndpointType.UDPClient,
            place="0.0.0.0",
            argument=14550,
        ),
        Endpoint(
            name="Master endpoint 3",
            owner="pytest",
            connection_type=EndpointType.TCPServer,
            place="0.0.0.0",
            argument=14550,
        ),
        Endpoint(
            name="Master endpoint 4",
            owner="pytest",
            connection_type=EndpointType.TCPClient,
            place="0.0.0.0",
            argument=14550,
        ),
        Endpoint(
            name="Master endpoint 5",
            owner="pytest",
            connection_type=EndpointType.Serial,
            place=serial_port_name,
            argument=115200,
        ),
    }


def test_endpoint() -> None:
    endpoint = Endpoint(
        name="Test endpoint", owner="pytest", connection_type=EndpointType.UDPClient, place="0.0.0.0", argument=14550
    )
    assert endpoint.name == "Test endpoint", "Name does not match."
    assert endpoint.owner == "pytest", "Owner does not match."
    assert endpoint.persistent is False, "Persistent does not match."
    assert endpoint.protected is False, "Protected does not match."
    assert endpoint.connection_type == EndpointType.UDPClient, "Connection type does not match."
    assert endpoint.place == "0.0.0.0", "Connection place does not match."
    assert endpoint.argument == 14550, "Connection argument does not match."
    assert str(endpoint) == "udpout:0.0.0.0:14550", "Connection string does not match."
    assert endpoint.as_dict() == {
        "name": "Test endpoint",
        "owner": "pytest",
        "connection_type": EndpointType.UDPClient.value,
        "place": "0.0.0.0",
        "argument": 14550,
        "persistent": False,
        "protected": False,
        "enabled": True,
        "overwrite_settings": False,
    }, "Endpoint dict does not match."


def _bad_endpoint(**kwargs: object) -> Endpoint:
    data = {
        "name": "Test endpoint",
        "owner": "pytest",
        "connection_type": EndpointType.UDPServer,
        "place": "0.0.0.0",
        "argument": 14550,
        **kwargs,
    }
    return Endpoint(**data)  # type: ignore[arg-type]


def test_endpoint_validators() -> None:
    with pytest.raises(ValidationError):
        _bad_endpoint(argument=-30)
    with pytest.raises(ValidationError):
        _bad_endpoint(place="42")
    with pytest.raises(ValidationError):
        _bad_endpoint(connection_type=EndpointType.Serial, place="dev/autopilot", argument=115200)
    with pytest.raises(ValidationError):
        _bad_endpoint(connection_type=EndpointType.Serial, place=serial_port_name, argument=100000)


def test_unsupported_endpoints_are_stored_but_not_routed() -> None:
    known = {
        "name": "GCS Client Link",
        "owner": "ardupilot-manager",
        "connection_type": "udpout",
        "place": "192.168.2.1",
        "argument": 14550,
    }
    unknown = {
        "name": "Future endpoint",
        "owner": "ardupilot-manager",
        "connection_type": "notatype",
        "place": "0.0.0.0",
        "argument": 7117,
        "persistent": True,
        "protected": True,
        "enabled": True,
    }

    parsed_known = Endpoint.from_raw(known)
    parsed_unknown = Endpoint.from_raw(unknown)
    assert parsed_known is not None
    assert parsed_unknown is not None
    assert parsed_known.is_supported() is True
    assert parsed_unknown.is_supported() is False
    assert parsed_unknown.enabled is True
    assert parsed_unknown.as_api_dict()["enabled"] is False
    assert parsed_unknown.as_dict()["enabled"] is True
    assert list(Endpoint.filter_enabled([parsed_known, parsed_unknown])) == [parsed_known]
    assert Endpoint.from_raw("not a mapping") is None


def test_mavlink_server_tlog_endpoint(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(MAVLinkServer, "_get_version", lambda _: "0.11.1")
    router = MAVLinkServer()
    router.set_logdir(tmp_path)
    master_endpoint = Endpoint(
        name="Master", owner="pytest", connection_type=EndpointType.UDPServer, place="0.0.0.0", argument=14550
    )
    assert "tlogwriter://" not in router.assemble_command(master_endpoint)

    router.set_tlog_mode(TLogMode.while_armed)
    assert f" tlogwriter://{tmp_path}?when=while_armed " in router.assemble_command(master_endpoint)

    router.set_tlog_mode(TLogMode.always)
    assert f" tlogwriter://{tmp_path}?when=always " in router.assemble_command(master_endpoint)


def test_mavlink_router_tlog_mode(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(MAVLinkRouter, "_get_version", lambda _: "1.0.0")
    router = MAVLinkRouter()
    router.set_logdir(tmp_path)
    master_endpoint = Endpoint(
        name="Master", owner="pytest", connection_type=EndpointType.UDPServer, place="0.0.0.0", argument=14550
    )
    assert router.assemble_command(master_endpoint).endswith(f" -l {tmp_path}")

    router.set_tlog_mode(TLogMode.always)
    assert router.assemble_command(master_endpoint).endswith(f" -l {tmp_path} --telemetry-log")

    router.set_tlog_mode(TLogMode.while_armed)
    command = router.assemble_command(master_endpoint)
    assert f" -l {tmp_path} --telemetry-log -c " in command
    assert not pathlib.Path(command.split(" -c ")[1]).exists()


@pytest.mark.timeout(60)
@pytest.mark.asyncio
@pytest.mark.parametrize("mode", list(TLogMode))
async def test_mavlink_router_starts_with_tlog_mode(tmp_path: pathlib.Path, mode: TLogMode) -> None:
    if not MAVLinkRouter.is_ok():
        pytest.skip("mavlink-routerd is not available")

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    router = MAVLinkRouter()
    router.set_logdir(tmp_path)
    router.set_tlog_mode(mode)
    master_endpoint = Endpoint(
        name="Master", owner="pytest", connection_type=EndpointType.UDPServer, place="127.0.0.1", argument=port
    )
    try:
        await router.start(master_endpoint)
        # A bad -T keeps mavlink-routerd running without the master endpoint, so check the port too
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock, pytest.raises(OSError):
            sock.bind(("127.0.0.1", port))
    finally:
        await router.exit()


@pytest.mark.skip(
    reason="MavProxy tests are failling for several endpoint combinations. Since it's not being used \
    and it's not a priority to support it, they are being temporarily disabled."
)
@pytest.mark.asyncio
async def serial_test_mavproxy(valid_output_endpoints: Set[Endpoint], valid_master_endpoints: Set[Endpoint]) -> None:
    if not MAVProxy.is_ok():
        warnings.warn("Failed to test mavproxy service", UserWarning)
        return

    assert AbstractRouter.get_interface("MAVProxy"), "Failed to find interface MAVProxy"

    mavproxy = MAVProxy()
    assert mavproxy.name() == "MAVProxy", "Name does not match."
    assert re.search(r"\d+.\d+.\d+", str(mavproxy.version())) is not None, "Version does not follow pattern."

    allowed_output_types = [
        EndpointType.Serial,
        EndpointType.UDPServer,
        EndpointType.UDPClient,
        EndpointType.TCPServer,
        EndpointType.TCPClient,
    ]
    allowed_master_types = [
        EndpointType.Serial,
        EndpointType.UDPServer,
        EndpointType.UDPClient,
        EndpointType.TCPServer,
        EndpointType.TCPClient,
    ]
    await run_common_routing_tests(
        mavproxy, allowed_output_types, allowed_master_types, valid_output_endpoints, valid_master_endpoints
    )


def create_endpoints_with_offset(endpoints: Set[Endpoint], port_offset: int) -> Set[Endpoint]:
    """Create a new set of endpoints with ports offset by the given amount"""
    new_endpoints = set()
    for endpoint in endpoints:
        # Only modify network endpoints with non-None arguments
        if (
            endpoint.connection_type
            in [
                EndpointType.UDPServer,
                EndpointType.UDPClient,
                EndpointType.TCPServer,
                EndpointType.TCPClient,
            ]
            and endpoint.argument is not None
        ):
            new_endpoint = Endpoint(
                name=endpoint.name,
                owner=endpoint.owner,
                connection_type=endpoint.connection_type,
                place=endpoint.place,
                argument=endpoint.argument + port_offset,
            )
            new_endpoints.add(new_endpoint)
        else:
            new_endpoints.add(endpoint)
    return new_endpoints


async def serial_test_mavlink_router(
    valid_output_endpoints: Set[Endpoint], valid_master_endpoints: Set[Endpoint]
) -> None:
    if not MAVLinkRouter.is_ok():
        warnings.warn("Failed to test MAVLinkRouter service", UserWarning)
        return

    assert AbstractRouter.get_interface("MAVLinkRouter"), "Failed to find interface MAVLinkRouter"

    # Use base ports for MAVLinkRouter (offset by 0)
    output_endpoints = create_endpoints_with_offset(valid_output_endpoints, 0)
    master_endpoints = create_endpoints_with_offset(valid_master_endpoints, 0)

    mavlink_router = MAVLinkRouter()
    assert mavlink_router.name() == "MAVLinkRouter", "Name does not match."
    assert re.search(r"\d+", str(mavlink_router.version())) is not None, "Version does not follow pattern."

    allowed_output_types = [
        EndpointType.UDPServer,
        EndpointType.UDPClient,
        EndpointType.TCPServer,
        EndpointType.TCPClient,
    ]
    allowed_master_types = [
        EndpointType.UDPServer,
        EndpointType.TCPServer,
        EndpointType.TCPClient,
        EndpointType.Serial,
    ]

    filtered_output_endpoints = set(e for e in output_endpoints if e.connection_type in allowed_output_types)
    filtered_master_endpoints = set(e for e in master_endpoints if e.connection_type in allowed_master_types)

    await run_common_routing_tests(
        mavlink_router, allowed_output_types, allowed_master_types, filtered_output_endpoints, filtered_master_endpoints
    )


@pytest.mark.asyncio
async def serial_test_mavp2p(valid_output_endpoints: Set[Endpoint], valid_master_endpoints: Set[Endpoint]) -> None:
    if not MAVP2P.is_ok():
        warnings.warn("Failed to test MAVP2P service", UserWarning)
        return

    assert AbstractRouter.get_interface("MAVP2P"), "Failed to find interface MAVP2P"

    # Offset ports by 100 for MAVP2P to avoid conflicts as we run tests in parallel
    output_endpoints = create_endpoints_with_offset(valid_output_endpoints, 100)
    master_endpoints = create_endpoints_with_offset(valid_master_endpoints, 100)

    mavp2p = MAVP2P()
    assert mavp2p.name() == "MAVP2P", "Name does not match."
    assert re.search(r"\d+.\d+.\d+", str(mavp2p.version())) is not None, "Version does not follow pattern."

    allowed_output_types = [
        EndpointType.UDPServer,
        EndpointType.UDPClient,
        EndpointType.TCPServer,
        EndpointType.TCPClient,
        EndpointType.Serial,
    ]
    allowed_master_types = allowed_output_types

    filtered_output_endpoints = set(e for e in output_endpoints if e.connection_type in allowed_output_types)
    filtered_master_endpoints = set(e for e in master_endpoints if e.connection_type in allowed_master_types)

    await run_common_routing_tests(
        mavp2p, allowed_output_types, allowed_master_types, filtered_output_endpoints, filtered_master_endpoints
    )


@pytest.mark.asyncio
async def serial_test_mavlink_server(
    valid_output_endpoints: Set[Endpoint], valid_master_endpoints: Set[Endpoint]
) -> None:
    if not MAVLinkServer.is_ok():
        warnings.warn("Failed to test MAVLinkServer service", UserWarning)
        return

    assert AbstractRouter.get_interface("MAVLink-Server"), "Failed to find interface MAVLinkServer"

    output_endpoints = create_endpoints_with_offset(valid_output_endpoints, 0)
    master_endpoints = create_endpoints_with_offset(valid_master_endpoints, 0)

    mavlink_server = MAVLinkServer()
    mavlink_server.log_path = "./logs"
    assert mavlink_server.name() == "MAVLink-Server", "Name does not match."
    assert re.search(r"\d+.\d+.\d+", str(mavlink_server.version())) is not None, "Version does not follow pattern."

    allowed_output_types = [
        EndpointType.UDPServer,
        EndpointType.UDPClient,
        EndpointType.TCPServer,
        EndpointType.TCPClient,
        EndpointType.Serial,
    ]
    allowed_master_types = allowed_output_types

    filtered_output_endpoints = set(e for e in output_endpoints if e.connection_type in allowed_output_types)
    filtered_master_endpoints = set(e for e in master_endpoints if e.connection_type in allowed_master_types)

    await run_common_routing_tests(
        mavlink_server, allowed_output_types, allowed_master_types, filtered_output_endpoints, filtered_master_endpoints
    )


@pytest.mark.timeout(120)
@pytest.mark.asyncio
async def test_router(
    valid_output_endpoints: Set[Endpoint],
    valid_master_endpoints: Set[Endpoint],
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    # Run both router tests in parallel
    await asyncio.gather(
        serial_test_mavlink_server(valid_output_endpoints, valid_master_endpoints),
    )


@pytest.mark.timeout(10)
@pytest.mark.asyncio
async def run_common_routing_tests(
    router: AbstractRouter,
    allowed_output_types: List[EndpointType],
    allowed_master_types: List[EndpointType],
    output_endpoints: Set[Endpoint],
    master_endpoints: Set[Endpoint],
) -> None:
    assert router.logdir().exists(), "Default router log directory does not exist."
    router.set_logdir(pathlib.Path("."))

    allowed_output_endpoints = set(
        filter(lambda endpoint: endpoint.connection_type in allowed_output_types, output_endpoints)
    )

    allowed_master_endpoints = set(
        filter(lambda endpoint: endpoint.connection_type in allowed_master_types, master_endpoints)
    )

    unallowed_output_endpoints = output_endpoints.difference(allowed_output_endpoints)
    unallowed_master_endpoints = master_endpoints.difference(allowed_master_endpoints)

    for endpoint in unallowed_output_endpoints:
        with pytest.raises(ValueError):
            router.add_endpoint(endpoint)

    for endpoint in unallowed_master_endpoints:
        with pytest.raises(ValueError):
            await router.start(endpoint)

    async def test_endpoint_combinations(master_endpoints: Set[Endpoint], output_endpoints: List[Endpoint]) -> None:
        for master_endpoint in master_endpoints:
            router.clear_endpoints()

            for output_endpoint in output_endpoints:
                router.add_endpoint(output_endpoint)
            assert set(router.endpoints()) == set(output_endpoints), "Endpoint list does not match."

            await router.start(master_endpoint)
            assert await router.is_running(), f"{router.name()} is not running after start."
            await router.exit()
            while await router.is_running():
                pass
            assert not await router.is_running(), f"{router.name()} is not stopping after exit."

    types_order = {
        EndpointType.UDPServer: 0,
        EndpointType.UDPClient: 1,
        EndpointType.TCPServer: 2,
        EndpointType.TCPClient: 3,
        EndpointType.Serial: 4,
    }
    sorted_endpoints = sorted(allowed_output_endpoints, key=lambda e: types_order[e.connection_type])  # type: ignore

    # Test endpoint combinationsin two orders: regular and reversed
    await test_endpoint_combinations(allowed_master_endpoints, sorted_endpoints)
    await test_endpoint_combinations(allowed_master_endpoints, sorted_endpoints[::-1])
