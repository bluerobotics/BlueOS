import asyncio
import ctypes
import time
from datetime import datetime
from enum import Enum
from typing import Any, Dict, Optional, Tuple

from commonwealth.mavlink_comm.MavlinkComm import MavlinkMessenger
from commonwealth.mavlink_comm.VehicleManager import MAV_MODE_FLAG_SAFETY_ARMED
from commonwealth.utils.zenoh_helper import ZenohRouter
from loguru import logger
from pydantic import BaseModel

CHECK_INTERVAL_SECONDS = 5.0
AUTOPILOT_COMPONENT_ID = "1"
# Clock slewing is limited to 500 ppm by the kernel, so anything above this between two checks is a step
STEP_THRESHOLD_SECONDS = 0.5
# Differences below this are left alone, a step is worse for time series than a small constant error
AUTOPILOT_TOLERANCE_SECONDS = 1.0
SAMPLES_AGREEMENT_SECONDS = 0.5
# Same limit used by ArduPilot, catches time that is relative to boot and GPS week rollovers
OLDEST_VALID_TIME = datetime.fromisoformat("2022-01-01T00:00:00+00:00").timestamp()
# Same limit used by timedatectl, the kernel increases maxerror until it gets there when the NTP updates stop
NTP_MAX_ERROR_MICROSECONDS = 16_000_000
FIX_TYPES_WITH_TIME = (
    "GPS_FIX_TYPE_3D_FIX",
    "GPS_FIX_TYPE_DGPS",
    "GPS_FIX_TYPE_RTK_FLOAT",
    "GPS_FIX_TYPE_RTK_FIXED",
)


class ClockSource(str, Enum):
    NTP = "ntp"
    AUTOPILOT = "autopilot"
    MANUAL = "manual"
    UNKNOWN = "unknown"


class ClockStatus(BaseModel):
    time: float
    time_since_boot: float
    source: ClockSource
    synchronized: bool
    steps: int
    last_step_offset: float
    last_step_time_since_boot: float
    autopilot_offset: Optional[float] = None


class Timex(ctypes.Structure):
    _fields_ = [
        ("modes", ctypes.c_uint),
        ("offset", ctypes.c_long),
        ("freq", ctypes.c_long),
        ("maxerror", ctypes.c_long),
        # Only the fields above are used, the kernel needs space to write the others
        ("others", ctypes.c_long * 48),
    ]


class SystemClock:
    def now(self) -> float:
        return time.time()

    def time_since_boot(self) -> float:
        return time.clock_gettime(time.CLOCK_BOOTTIME)

    def step(self, offset: float) -> None:
        time.clock_settime(time.CLOCK_REALTIME, time.time() + offset)

    def is_ntp_synchronized(self) -> bool:
        timex = Timex()
        if ctypes.CDLL(None, use_errno=True).adjtimex(ctypes.byref(timex)) < 0:
            return False
        return bool(timex.maxerror < NTP_MAX_ERROR_MICROSECONDS)


class AutopilotSample(BaseModel):
    offset: float
    armed: bool
    # Number of messages received, used to be sure that the information is not old
    counters: Tuple[int, int, int]

    @staticmethod
    def from_messages(messages: Dict[str, Any]) -> Optional["AutopilotSample"]:
        try:
            system_time, gps, heartbeat = (messages[name] for name in ("SYSTEM_TIME", "GPS_RAW_INT", "HEARTBEAT"))
        except KeyError:
            return None

        # Without a fix there is no way to tell if the time comes from the GPS or from the clock that we want to correct
        if gps["message"]["fix_type"]["type"] not in FIX_TYPES_WITH_TIME:
            return None

        autopilot_time = system_time["message"]["time_unix_usec"] / 1e6
        if autopilot_time < OLDEST_VALID_TIME:
            return None

        received_at = datetime.fromisoformat(system_time["status"]["time"]["last_update"]).timestamp()
        return AutopilotSample(
            offset=autopilot_time - received_at,
            armed=bool(heartbeat["message"]["base_mode"]["bits"] & MAV_MODE_FLAG_SAFETY_ARMED),
            counters=tuple(message["status"]["time"]["counter"] for message in (system_time, gps, heartbeat)),
        )

    def confirms(self, previous: "AutopilotSample") -> bool:
        all_new = all(new != old for new, old in zip(self.counters, previous.counters))
        return all_new and abs(self.offset - previous.offset) < SAMPLES_AGREEMENT_SECONDS


# pylint: disable=too-many-instance-attributes
class ClockSync:
    """Tracks who sets the system clock, and sets it from the autopilot GPS time when there is no NTP."""

    def __init__(self, clock: Optional[SystemClock] = None, mavlink2rest: Optional[MavlinkMessenger] = None) -> None:
        self._clock = clock or SystemClock()
        self._mavlink2rest = mavlink2rest or MavlinkMessenger()
        self._source = ClockSource.UNKNOWN
        self._expected_step_source: Optional[ClockSource] = None
        self._boot_time = self._current_boot_time()
        self._steps = 0
        self._last_step_offset = 0.0
        self._last_step_time_since_boot = 0.0
        self._previous_sample: Optional[AutopilotSample] = None
        self._autopilot_offset: Optional[float] = None

    def _current_boot_time(self) -> float:
        return self._clock.now() - self._clock.time_since_boot()

    def status(self) -> ClockStatus:
        source = ClockSource.NTP if self._clock.is_ntp_synchronized() else self._source
        return ClockStatus(
            time=self._clock.now(),
            time_since_boot=self._clock.time_since_boot(),
            source=source,
            synchronized=source in (ClockSource.NTP, ClockSource.AUTOPILOT),
            steps=self._steps,
            last_step_offset=self._last_step_offset,
            last_step_time_since_boot=self._last_step_time_since_boot,
            autopilot_offset=self._autopilot_offset,
        )

    def expect_manual_step(self) -> None:
        self._expected_step_source = ClockSource.MANUAL

    def detect_step(self) -> bool:
        """Checks if the clock was stepped by anyone since the last call."""
        expected_source, self._expected_step_source = self._expected_step_source, None
        boot_time = self._current_boot_time()
        offset = boot_time - self._boot_time
        self._boot_time = boot_time
        if abs(offset) < STEP_THRESHOLD_SECONDS:
            return False

        self._source = expected_source or ClockSource.UNKNOWN
        self._steps += 1
        self._last_step_offset = offset
        self._last_step_time_since_boot = self._clock.time_since_boot()
        # The offsets were calculated with the clock from before the step
        self._previous_sample = None
        self._autopilot_offset = None
        logger.info(f"System clock stepped by {offset:+.3f} s, source: {self.status().source.value}")
        return True

    async def _get_autopilot_sample(self) -> Optional[AutopilotSample]:
        try:
            vehicles = (await self._mavlink2rest.get_all_mavlink())["vehicles"]
        except Exception as error:
            logger.debug(f"Could not get messages from the autopilot: {error}")
            return None

        autopilots = {
            system_id: vehicle["components"][AUTOPILOT_COMPONENT_ID]["messages"]
            for system_id, vehicle in vehicles.items()
            if AUTOPILOT_COMPONENT_ID in vehicle["components"]
        }
        messages = autopilots.get(str(self._mavlink2rest.system_id))
        # With more vehicles in the network there is no way to know which one of them is ours, and if it is armed
        if messages is None and len(autopilots) == 1:
            messages = next(iter(autopilots.values()))
        return AutopilotSample.from_messages(messages) if messages else None

    async def update(self) -> None:
        sample = await self._get_autopilot_sample()
        # Needs to run after receiving the sample, a step during the request makes its offset invalid
        if self.detect_step():
            return

        previous, self._previous_sample = self._previous_sample, sample
        if sample is None or previous is None or not sample.confirms(previous):
            self._autopilot_offset = None
            return

        self._autopilot_offset = sample.offset
        if self._clock.is_ntp_synchronized():
            return

        if abs(sample.offset) < AUTOPILOT_TOLERANCE_SECONDS:
            self._source = ClockSource.AUTOPILOT
            return

        # Recordings are made while armed, and a step would break their timeline
        if sample.armed:
            return

        self._expected_step_source = ClockSource.AUTOPILOT
        self._clock.step(sample.offset)
        self.detect_step()

    async def run(self, service_name: str) -> None:
        publisher = None
        while True:
            try:
                await self.update()
                if publisher is None:
                    publisher = ZenohRouter(service_name).add_publisher("clock")
                if publisher is not None:
                    publisher.put(self.status().model_dump_json(exclude_none=True), encoding="application/json")
            except Exception as error:
                logger.warning(f"Failed to update clock status: {error}")
            await asyncio.sleep(CHECK_INTERVAL_SECONDS)
