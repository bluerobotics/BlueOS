"""What every ArduPilot calibration's state answers, so the calibrator never needs to know which one it holds."""

from abc import abstractmethod
from typing import Any, Dict, List, Tuple

from calibration.ardupilot.messages import Message
from calibration.typedefs import CalibrationStatus, Command, Reason
from pydantic import BaseModel


class ArduPilotState(BaseModel):
    status: CalibrationStatus = CalibrationStatus.RUNNING
    reasons: List[Reason] = []
    reboot_required: bool = False

    @abstractmethod
    def on_message(self, message: Message) -> Tuple["ArduPilotState", List[Command]]:
        ...

    def confirm(self) -> Tuple["ArduPilotState", List[Command]]:
        return self, []

    # ArduPilot has no MAVLink cancel for most calibrations; they end with their answer or the job's timeout
    def cancel(self) -> Tuple["ArduPilotState", List[Command]]:
        return self, []

    # Ending a run on our side: a timeout, an unreachable autopilot, an internal error
    def abandon(self, reason: Reason) -> "ArduPilotState":
        return self.model_copy(update={"status": CalibrationStatus.FAILED, "reasons": [reason]})

    # What the session shows besides the fields above
    def details(self) -> Dict[str, Any]:
        return {}
