import time
from typing import Any

from blueos.http import request
from utils.retry import wait_until

HEADER = {"system_id": 255, "component_id": 240, "sequence": 0}


class Mavlink2Rest:
    def __init__(self, base_url: str) -> None:
        self.url = f"{base_url}/mavlink2rest/mavlink"

    def received(self, name: str) -> dict[str, Any]:
        url = f"{self.url}/vehicles/1/components/1/messages/{name}"
        try:
            answer: dict[str, Any] = request("GET", url)
        except ValueError as error:
            # mavlink2rest answers the text "None" until the first message of this type arrives
            raise RuntimeError(f"{name} not received yet") from error
        return answer

    def message(self, name: str) -> dict[str, Any]:
        """The last message of this type the vehicle sent, raises RuntimeError when there is none"""
        message: dict[str, Any] = self.received(name)["message"]
        return message

    def count(self, name: str) -> int:
        """How many messages of this type mavlink2rest has received, raises RuntimeError when there is none"""
        count: int = self.received(name)["status"]["time"]["counter"]
        return count

    def send(self, message: dict[str, Any]) -> None:
        request("POST", self.url, {"header": HEADER, "message": message})

    def command(self, name: str, *params: float) -> None:
        padded = [*params, *[0] * (7 - len(params))]
        self.send(
            {
                "type": "COMMAND_LONG",
                "command": {"type": name},
                "target_system": 1,
                "target_component": 1,
                "confirmation": 0,
                **{f"param{index + 1}": value for index, value in enumerate(padded)},
            }
        )

    @staticmethod
    def param_id(name: str) -> list[str]:
        return [*name, *["\0"] * (16 - len(name))]

    def param(self, name: str, timeout: float = 10) -> float:
        """Reads a parameter, raises TimeoutError when the vehicle has none of this name"""
        target = {"target_system": 1, "target_component": 1, "param_id": self.param_id(name)}

        def read() -> float:
            self.send({"type": "PARAM_REQUEST_READ", **target, "param_index": -1})
            answer = self.message("PARAM_VALUE")
            assert "".join(answer["param_id"]).rstrip("\0") == name, answer
            value: float = answer["param_value"]
            return value

        return wait_until(
            read, timeout, interval=0.5, errors=(AssertionError, RuntimeError), description=f"{name} being read"
        )

    def set_param(self, name: str, value: float) -> None:
        """Sets a parameter and waits until the vehicle reports the new value"""
        target = {"target_system": 1, "target_component": 1, "param_id": self.param_id(name)}

        def reported() -> None:
            # A firmware that is still starting drops the message, and the same value sent twice does no harm
            self.send(
                {"type": "PARAM_SET", **target, "param_value": value, "param_type": {"type": "MAV_PARAM_TYPE_REAL32"}}
            )
            assert abs(self.param(name, timeout=2) - value) < 1e-6, name

        wait_until(reported, 10, interval=0.5, errors=(AssertionError, TimeoutError), description=f"{name} being set")

    def arm(self) -> None:
        self.command("MAV_CMD_COMPONENT_ARM_DISARM", 1)

    def disarm(self) -> None:
        self.command("MAV_CMD_COMPONENT_ARM_DISARM", 0, 21196)

    def armed(self) -> bool:
        return bool(self.message("HEARTBEAT")["base_mode"]["bits"] & 128)

    def mode(self) -> int:
        mode: int = self.message("HEARTBEAT")["custom_mode"]
        return mode

    def set_mode(self, mode: int) -> None:
        self.command("MAV_CMD_DO_SET_MODE", 1, mode)

    def manual_control(self, x: int = 0, y: int = 0, z: int = 500, r: int = 0) -> None:
        """Surge, sway, heave (500 is neutral) and yaw, each from -1000 to 1000"""
        self.send({"type": "MANUAL_CONTROL", "target": 1, "x": x, "y": y, "z": z, "r": r, "buttons": 0})

    def hold(self, seconds: float, **controls: int) -> None:
        """Sends the same manual control at 10 Hz, the vehicle disarms when the pilot input stops"""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.manual_control(**controls)
            time.sleep(0.1)
