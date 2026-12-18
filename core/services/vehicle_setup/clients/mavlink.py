import asyncio
import json
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Tuple

import zenoh
from calibration.job import Heard, Send
from commonwealth.jobs.bus import open_session
from commonwealth.jobs.job import PerformIo
from commonwealth.mavlink_comm.typedefs import MavlinkVehicleType
from commonwealth.mavlink_comm.VehicleManager import VehicleManager
from config import SERVICE_NAME

AUTOPILOT_COMPONENT_ID = 1

# mavlink-server's zenoh endpoint puts each message on mavlink/<system>/<component>/<NAME> and sends what's put here
SEND_TOPIC = "mavlink/in"
# ArduPilot beats at 1 Hz
HEARTBEAT_TIMEOUT = 3.0
SEND_TIMEOUT = 5.0


def parse(text: str) -> Optional[Tuple[Dict[str, Any], Dict[str, Any]]]:
    try:
        content = json.loads(text)
    except ValueError:
        return None

    if not isinstance(content, dict):
        return None
    header, message = content.get("header"), content.get("message")
    if not isinstance(header, dict) or not isinstance(message, dict):
        return None
    return header, message


def autopilot_message(text: str) -> Optional[Tuple[int, Dict[str, Any]]]:
    parsed = parse(text)
    if parsed is None:
        return None
    header, message = parsed
    system_id = header.get("system_id")
    return (system_id, message) if isinstance(system_id, int) else None


def vehicle_heartbeat(text: str) -> Optional[Tuple[int, Dict[str, Any]]]:
    parsed = parse(text)
    if parsed is None:
        return None
    header, message = parsed

    mavtype = message.get("mavtype")
    vehicle_type = MavlinkVehicleType.__members__.get(mavtype.get("type", "")) if isinstance(mavtype, dict) else None
    if vehicle_type is None or not vehicle_type.is_actually_a_vehicle():
        return None

    system_id = header.get("system_id")
    return (system_id, message) if isinstance(system_id, int) else None


def autopilot_type(heartbeat: Dict[str, Any]) -> Optional[str]:
    autopilot = heartbeat.get("autopilot")
    return autopilot.get("type") if isinstance(autopilot, dict) else None


def armed(heartbeat: Dict[str, Any]) -> bool:
    base_mode = heartbeat.get("base_mode")
    if not isinstance(base_mode, str):
        raise ValueError(f"unexpected HEARTBEAT base_mode from the autopilot: {base_mode!r}")
    return "MAV_MODE_FLAG_SAFETY_ARMED" in (flag.strip() for flag in base_mode.split("|"))


# Every client's acks reach the same topic; the target fields tell ours apart. 0 means unaddressed
def addressed_to(message: Dict[str, Any], header: Dict[str, Any]) -> bool:
    if message.get("type") != "COMMAND_ACK":
        return True
    target = (message.get("target_system", 0), message.get("target_component", 0))
    return target in ((0, 0), (header["system_id"], header["component_id"]))


def session() -> zenoh.Session:
    return open_session(SERVICE_NAME)


async def next_heartbeat() -> Tuple[int, Dict[str, Any]]:
    loop = asyncio.get_running_loop()
    heard: asyncio.Future[Tuple[int, Dict[str, Any]]] = loop.create_future()

    def settle(beat: Tuple[int, Dict[str, Any]]) -> None:
        if not heard.done():
            heard.set_result(beat)

    # Runs on zenoh's thread
    def on_sample(sample: zenoh.Sample) -> None:
        beat = vehicle_heartbeat(sample.payload.to_string())
        if beat is not None:
            loop.call_soon_threadsafe(settle, beat)

    subscriber = session().declare_subscriber(f"mavlink/*/{AUTOPILOT_COMPONENT_ID}/HEARTBEAT", on_sample)
    try:
        async with asyncio.timeout(HEARTBEAT_TIMEOUT):
            return await heard
    except TimeoutError as error:
        raise ConnectionError(f"no heartbeat from the autopilot in {HEARTBEAT_TIMEOUT:g} s") from error
    finally:
        subscriber.undeclare()  # type: ignore[no-untyped-call]


async def read_vehicle() -> Tuple[int, bool, Optional[str]]:
    system_id, heartbeat = await next_heartbeat()
    return system_id, armed(heartbeat), autopilot_type(heartbeat)


@asynccontextmanager
async def open_autopilot_link(messages: Tuple[str, ...], deliver: Callable[[Any], None]) -> AsyncIterator[PerformIo]:
    loop = asyncio.get_running_loop()
    vehicle = VehicleManager()
    vehicle.set_target_component(AUTOPILOT_COMPONENT_ID)
    # Must differ from the autopilot's, or mavlink-server would put our commands on the autopilot's topics
    header = {"system_id": vehicle.mavlink2rest.system_id, "component_id": vehicle.mavlink2rest.component_id}

    # Runs on zenoh's thread; call_soon_threadsafe keeps the messages in the order they arrive
    def on_sample(sample: zenoh.Sample) -> None:
        heard = autopilot_message(sample.payload.to_string())
        if heard is not None and addressed_to(heard[1], header):
            system_id, message = heard
            loop.call_soon_threadsafe(deliver, Heard(message, system_id))

    async def perform(request: Any) -> Any:
        if not isinstance(request, Send):
            raise ValueError(f"the autopilot link only runs Send, not {request}")

        command = request.command
        message = {**vehicle.command_long_message(command.command, command.params), "target_system": request.system_id}
        # Off the event loop, since BLOCK can stall the put; the kernel awaits each one, so they stay in order.
        # A put stalled past the timeout fails the job, though its thread may still send it later
        try:
            async with asyncio.timeout(SEND_TIMEOUT):
                await asyncio.to_thread(
                    session().put,
                    SEND_TOPIC,
                    json.dumps({"header": {**header, "sequence": 0}, "message": message}),
                    encoding=zenoh.Encoding.APPLICATION_JSON,
                    congestion_control=zenoh.CongestionControl.BLOCK,
                )
        except zenoh.ZError as error:
            raise ConnectionError(f"could not send to mavlink-server: {error}") from error
        except TimeoutError as error:
            raise ConnectionError(f"mavlink-server didn't take the command in {SEND_TIMEOUT:g} s") from error
        return None

    subscribers: List[zenoh.Subscriber[None]] = []
    try:
        # Subscribed before the job starts, so no answer to its first commands is missed.
        # Every vehicle's, since the job alone knows which one it calibrates
        for name in messages:
            topic = f"mavlink/*/{AUTOPILOT_COMPONENT_ID}/{name}"
            subscribers.append(session().declare_subscriber(topic, on_sample))
        yield perform
    finally:
        for subscriber in subscribers:
            subscriber.undeclare()  # type: ignore[no-untyped-call]
