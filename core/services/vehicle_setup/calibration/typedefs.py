from enum import Enum
from typing import Any, Dict, List, Optional, Protocol, Tuple, Union

from commonwealth.jobs.job import JobRef
from pydantic import BaseModel, Field, model_validator


class PoseKey(str, Enum):
    LEVEL = "level"
    LEFT = "left"
    RIGHT = "right"
    NOSE_DOWN = "nose_down"
    NOSE_UP = "nose_up"
    BACK = "back"


class CalibrationStatus(str, Enum):
    RUNNING = "running"
    WAITING_FOR_POSITION = "waiting_for_position"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"
    # The autopilot answered something we don't know, e.g. a value a newer firmware added
    UNKNOWN = "unknown"


FINISHED = (CalibrationStatus.DONE, CalibrationStatus.FAILED, CalibrationStatus.CANCELLED, CalibrationStatus.UNKNOWN)


# Why a run is where it is, as codes the frontend words in the user's language. Params in comments
class ReasonCode(str, Enum):
    REFUSED = "refused"  # result: the autopilot's answer to the calibration's command
    CANCEL_REFUSED = "cancel_refused"  # result
    CONFIRMATION_REFUSED = "confirmation_refused"  # result
    CONFIRMATION_LOST = "confirmation_lost"
    COMPASS_FAILED = "compass_failed"  # compass_id, result
    AUTOPILOT_FAILED = "autopilot_failed"
    UNKNOWN_POSITION = "unknown_position"  # position
    WAITING_UNTIL_REBOOT = "waiting_until_reboot"
    TIMED_OUT = "timed_out"
    UNREACHABLE = "unreachable"  # detail: the link's error, as it came
    SERVICE_STOPPED = "service_stopped"
    INTERNAL_ERROR = "internal_error"  # detail


class Reason(BaseModel):
    code: ReasonCode
    params: Dict[str, Union[int, str]] = {}


class Command(BaseModel):
    command: str
    params: List[float]


class CalibrationKind(str, Enum):
    GYROSCOPE = "gyroscope"
    BAROMETER = "barometer"
    ACCELEROMETER = "accelerometer"
    SIMPLE_ACCELEROMETER = "simple_accelerometer"
    BOARD_LEVEL = "board_level"
    COMPASS = "compass"
    LARGE_VEHICLE_COMPASS = "large_vehicle_compass"


class StartCalibration(BaseModel):
    calibration: CalibrationKind
    # ArduPilot's mask is a uint8; MAVLink's 0 means every compass, which would leave us not knowing which reports to
    # wait for
    compass_mask: Optional[int] = Field(default=None, ge=1, le=255)
    latitude: Optional[float] = Field(default=None, ge=-90, le=90)
    longitude: Optional[float] = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def check_needed_fields(self) -> "StartCalibration":
        needed = {
            CalibrationKind.COMPASS: ("compass_mask",),
            CalibrationKind.LARGE_VEHICLE_COMPASS: ("compass_mask", "latitude", "longitude"),
        }.get(self.calibration, ())
        missing = [field for field in needed if getattr(self, field) is None]
        if missing:
            raise ValueError(f"{self.calibration.value} needs {', '.join(missing)}")
        return self


class ConfirmPosition(JobRef):
    pass


class CalibrationSession(BaseModel):
    job_id: str
    calibration: CalibrationKind
    status: CalibrationStatus
    position: Optional[PoseKey] = None
    progress: Optional[float] = None
    fitness: Dict[int, float] = {}
    reasons: List[Reason] = []
    reboot_required: bool = False


# One autopilot's calibrations, as calibration/job.py drives them; each state is the calibrator's own type
class Calibrator(Protocol):
    # The autopilot messages its calibrations read
    messages: Tuple[str, ...]

    def start(self, request: StartCalibration) -> Tuple[Any, List[Command]]:
        ...

    def on_message(self, state: Any, message: Dict[str, Any]) -> Tuple[Any, List[Command]]:
        ...

    def confirm(self, state: Any) -> Tuple[Any, List[Command]]:
        ...

    def cancel(self, state: Any) -> Tuple[Any, List[Command]]:
        ...

    # Ends the run on our side: timeout, unreachable autopilot or internal error
    def abandon(self, state: Any, reason: Reason) -> Any:
        ...

    # Seconds an unfinished run may go without a state change before it's abandoned
    def timeout(self, kind: CalibrationKind, state: Any) -> float:
        ...

    def snapshot(self, job_id: str, kind: CalibrationKind, state: Any) -> CalibrationSession:
        ...
