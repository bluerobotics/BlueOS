import json
from typing import Any

from blueos.http import request
from utils.retry import wait_until

# 255 is the usual ground station system id, and 240 is an arbitrary component id that does not clash with the frontend
HEADER = {"system_id": 255, "component_id": 240, "sequence": 0}
# The autopilot of a single vehicle is system 1, component 1
AUTOPILOT = {"target_system": 1, "target_component": 1}
PARAM_DEFAULT_TIMEOUT_S = 60
# MAVLink param_id is a null padded char[16]
PARAM_ID_LENGTH = 16
# A PARAM_REQUEST_READ with param_index -1 looks the parameter up by param_id
PARAM_INDEX_BY_ID = -1
PARAM_SET_TIMEOUT_S = 60
PARAM_READ_TIMEOUT_S = 10
COMPASS_PRIORITIES = [f"COMPASS_PRIO{index}_ID" for index in range(1, 4)]


def param_id(name: str) -> list[str]:
    return list(name.ljust(PARAM_ID_LENGTH, "\u0000"))


class Mavlink:
    def __init__(self, base_url: str) -> None:
        self.url = f"{base_url}/mavlink2rest/mavlink"

    def message(self, name: str) -> dict[str, Any]:
        try:
            message: dict[str, Any] | None = request("GET", f"{self.url}/vehicles/1/components/1/messages/{name}")
        except json.JSONDecodeError as error:
            # mavlink2rest answers a plain None for messages it has not received yet
            raise LookupError(f"no {name} received") from error
        if message is None:
            raise LookupError(f"no {name} received")
        return message

    def counter(self, name: str) -> int:
        try:
            return int(self.message(name)["status"]["time"]["counter"])
        except LookupError:
            return 0

    def send(self, message: dict[str, Any]) -> None:
        request("POST", self.url, {"header": HEADER, "message": message})

    def parameter(self, name: str, timeout: float = PARAM_DEFAULT_TIMEOUT_S) -> float:
        received = self.counter("PARAM_VALUE")

        def read() -> float:
            self.send(
                {
                    "type": "PARAM_REQUEST_READ",
                    "param_id": param_id(name),
                    "param_index": PARAM_INDEX_BY_ID,
                    **AUTOPILOT,
                }
            )
            value = self.message("PARAM_VALUE")
            received_name = "".join(value["message"]["param_id"]).rstrip("\u0000")
            # Only the last PARAM_VALUE is kept, a cached one or one for another parameter is not the answer
            if value["status"]["time"]["counter"] <= received or received_name != name:
                raise LookupError(f"no PARAM_VALUE for {name} yet")
            return float(value["message"]["param_value"])

        return wait_until(
            read, timeout, interval=0.5, errors=(LookupError, OSError, RuntimeError), description=f"{name} value"
        )

    def set_parameter(self, name: str, value: float, param_type: str = "MAV_PARAM_TYPE_INT32") -> None:
        def written() -> None:
            self.send(
                {
                    "type": "PARAM_SET",
                    "param_id": param_id(name),
                    "param_value": value,
                    "param_type": {"type": param_type},
                    **AUTOPILOT,
                }
            )
            if (current := self.parameter(name, timeout=PARAM_READ_TIMEOUT_S)) != value:
                raise ValueError(f"{name} is {current}, expected {value}")

        wait_until(
            written,
            PARAM_SET_TIMEOUT_S,
            errors=(ValueError, OSError, RuntimeError),
            description=f"{name} set to {value}",
        )
