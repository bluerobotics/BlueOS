"""The autopilot messages the calibrations act on, parsed once from mavlink-server's JSON."""

from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, Optional, Union

from calibration.typedefs import CalibrationStatus


# A class, not module constants, since match patterns only compare dotted names; a bare name would capture
class MavCmd:
    PREFLIGHT_CALIBRATION = "MAV_CMD_PREFLIGHT_CALIBRATION"
    ACCELCAL_VEHICLE_POS = "MAV_CMD_ACCELCAL_VEHICLE_POS"
    DO_START_MAG_CAL = "MAV_CMD_DO_START_MAG_CAL"
    DO_CANCEL_MAG_CAL = "MAV_CMD_DO_CANCEL_MAG_CAL"
    FIXED_MAG_CAL_YAW = "MAV_CMD_FIXED_MAG_CAL_YAW"


# https://mavlink.io/en/messages/common.html#MAV_RESULT
REFUSED_RESULTS = (
    "MAV_RESULT_TEMPORARILY_REJECTED",
    "MAV_RESULT_DENIED",
    "MAV_RESULT_UNSUPPORTED",
    "MAV_RESULT_FAILED",
    "MAV_RESULT_CANCELLED",
    "MAV_RESULT_COMMAND_LONG_ONLY",
    "MAV_RESULT_COMMAND_INT_ONLY",
    "MAV_RESULT_COMMAND_UNSUPPORTED_MAV_FRAME",
    "MAV_RESULT_NOT_IN_CONTROL",
)


class Answer(Enum):
    ACCEPTED = "accepted"
    REFUSED = "refused"
    UNKNOWN = "unknown"


def unknown(what: str) -> str:
    return f"{what}, which this version of BlueOS doesn't know"


@dataclass(frozen=True)
class Ack:
    """The autopilot's final answer to a command; IN_PROGRESS acks aren't parsed, no calibration acts on them."""

    command: str
    answer: Answer
    result: str

    @property
    def reason(self) -> str:
        reason = f"{self.command} answered {self.result}"
        return unknown(reason) if self.answer == Answer.UNKNOWN else reason


# ArduPilot's COMMAND_LONG MAV_CMD_ACCELCAL_VEHICLE_POS: a position to place the vehicle in, or the result
@dataclass(frozen=True)
class PositionRequest:
    position: int


@dataclass(frozen=True)
class MagCalProgress:
    compass_id: int
    percent: float


@dataclass(frozen=True)
class MagCalReport:
    compass_id: int
    status: Optional[str]
    fitness: float


Message = Union[Ack, PositionRequest, MagCalProgress, MagCalReport]

# How a run ends when its command's answer is what ends it
ENDING_STATUS = {
    Answer.ACCEPTED: CalibrationStatus.DONE,
    Answer.REFUSED: CalibrationStatus.FAILED,
    Answer.UNKNOWN: CalibrationStatus.UNKNOWN,
}


def _enum_name(field: Any) -> Optional[str]:
    return field.get("type") if isinstance(field, dict) else None


def answer(result: Optional[str]) -> Answer:
    if result == "MAV_RESULT_ACCEPTED":
        return Answer.ACCEPTED
    return Answer.REFUSED if result in REFUSED_RESULTS else Answer.UNKNOWN


def parse(message: Dict[str, Any]) -> Optional[Message]:
    kind, command = message.get("type"), _enum_name(message.get("command"))
    if kind == "COMMAND_ACK" and command is not None:
        result = _enum_name(message.get("result"))
        return None if result == "MAV_RESULT_IN_PROGRESS" else Ack(command, answer(result), str(result))

    if kind == "COMMAND_LONG" and command == MavCmd.ACCELCAL_VEHICLE_POS:
        return PositionRequest(int(message.get("param1", 0)))

    compass_id = message.get("compass_id")
    if not isinstance(compass_id, int):
        return None
    if kind == "MAG_CAL_PROGRESS":
        return MagCalProgress(compass_id, float(message.get("completion_pct", 0)))
    if kind == "MAG_CAL_REPORT":
        return MagCalReport(compass_id, _enum_name(message.get("cal_status")), float(message.get("fitness", 0.0)))
    return None
