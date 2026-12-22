"""The parsing of what mavlink-server puts on zenoh, with payloads shaped like the ones mavlink-server 0.11.1 sent.

Whether the samples arrive (zenohd, mavlink-server's zenoh endpoint) needs a vehicle or SITL check.
"""

import json
from typing import Any

import pytest
from clients.mavlink import (
    AUTOPILOT_COMPONENT_ID,
    addressed_to,
    armed,
    autopilot_message,
    vehicle_heartbeat,
)
from commonwealth.mavlink_comm.MavlinkComm import MavlinkMessenger

ACK = {
    "type": "COMMAND_ACK",
    "command": {"type": "MAV_CMD_PREFLIGHT_CALIBRATION"},
    "result": {"type": "MAV_RESULT_ACCEPTED"},
}


def frame(system_id: Any, component_id: Any, message: Any) -> str:
    header = {"system_id": system_id, "component_id": component_id, "sequence": 0, "message_id": 0}
    return json.dumps({"header": header, "message": message})


def heartbeat(mavtype: str, base_mode: Any = "") -> Any:
    return {"type": "HEARTBEAT", "mavtype": {"type": mavtype}, "base_mode": base_mode}


SUBMARINE = heartbeat("MAV_TYPE_SUBMARINE")


@pytest.mark.parametrize(
    "text, expected",
    [(frame(7, 1, ACK), (7, ACK)), (frame("7", 1, ACK), None), ("not json", None), ("[]", None)],
)
def test_keeps_the_sender_and_message_of_a_mavlink_server_frame(text: str, expected: Any) -> None:
    assert autopilot_message(text) == expected


@pytest.mark.parametrize(
    "text, expected",
    [
        (frame(7, 1, SUBMARINE), (7, SUBMARINE)),
        (frame(255, 1, heartbeat("MAV_TYPE_GCS")), None),
        (frame(7, 1, heartbeat("MAV_TYPE_NOT_A_TYPE")), None),
    ],
)
def test_only_a_vehicles_heartbeat_gives_its_system_id(text: str, expected: Any) -> None:
    assert vehicle_heartbeat(text) == expected


@pytest.mark.parametrize(
    "base_mode, expected",
    [
        ("", False),
        ("MAV_MODE_FLAG_CUSTOM_MODE_ENABLED | MAV_MODE_FLAG_STABILIZE_ENABLED", False),
        ("MAV_MODE_FLAG_SAFETY_ARMED", True),
        ("MAV_MODE_FLAG_CUSTOM_MODE_ENABLED | MAV_MODE_FLAG_SAFETY_ARMED | 0x4", True),
    ],
)
def test_armed_reads_mavlink_servers_base_mode(base_mode: str, expected: bool) -> None:
    assert armed(heartbeat("MAV_TYPE_SUBMARINE", base_mode)) is expected


def test_armed_refuses_a_base_mode_it_cant_read() -> None:
    with pytest.raises(ValueError):
        armed(heartbeat("MAV_TYPE_SUBMARINE", {"bits": 128}))


@pytest.mark.parametrize(
    "message, expected",
    [
        ({**ACK, "target_system": 1, "target_component": 194}, True),
        ({**ACK, "target_system": 255, "target_component": 190}, False),
        ({**ACK, "target_system": 0, "target_component": 0}, True),
        (ACK, True),
        ({"type": "MAG_CAL_PROGRESS", "target_system": 255}, True),
    ],
)
def test_only_acks_addressed_to_us_reach_the_job(message: Any, expected: bool) -> None:
    assert addressed_to(message, {"system_id": 1, "component_id": 194}) is expected


def test_our_header_is_never_the_autopilots() -> None:
    # Otherwise our own COMMAND_LONGs would pass as the autopilot's
    assert MavlinkMessenger().component_id != AUTOPILOT_COMPONENT_ID
