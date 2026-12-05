import logging
import math
import os
import subprocess
import threading
from pathlib import Path
from typing import Any

from utils.retry import wait_until

logger = logging.getLogger(__name__)
BRIDGE_PORT = 5770
MAVLINK_PORT = 5830
# Home altitude 0: the MS5837 model gives a negative pressure at the default 584 m
HOME = "33.810313,-118.39386,0,185"


class Sitl:
    """The ArduPilot SITL with the Navigator chip models, and a MAVLink client that records what it simulates"""

    def __init__(self, binary: Path, defaults: Path, run_dir: Path) -> None:
        self.run_dir = run_dir
        self.command = [
            str(binary), "-w", "--home", HOME, "--model", "vectored", "--speedup", "1", "-I7",
            "--defaults", str(defaults),
        ]  # fmt: skip
        self.env = {**os.environ, "SITL_VNAV_PORT": str(BRIDGE_PORT)}
        # An empty SITL_VNAV_CHIPS is the default board in the workflow. The SITL would read it as no chips, so unset it
        if not self.env.get("SITL_VNAV_CHIPS"):
            self.env.pop("SITL_VNAV_CHIPS", None)
        self.process: subprocess.Popen[bytes] | None = None
        self.latest: dict[str, Any] = {}
        self.stopping = threading.Event()
        self.monitor = threading.Thread(target=self.monitor_loop, daemon=True)

    def start(self) -> None:
        (self.run_dir / "sitl").mkdir()
        with (self.run_dir / "sitl.log").open("wb") as log:
            self.process = subprocess.Popen(  # pylint: disable=consider-using-with
                self.command, cwd=self.run_dir / "sitl", env=self.env, stdout=log, stderr=log,
                stdin=subprocess.DEVNULL, start_new_session=True,
            )  # fmt: skip
        self.monitor.start()
        wait_until(self.check_running, 60, interval=0.5, errors=(OSError,), description="SITL")

    def check_alive(self) -> None:
        assert self.process
        if (code := self.process.poll()) is not None:
            raise RuntimeError(f"SITL exited with status {code}, see sitl.log")

    def check_running(self) -> None:
        self.check_alive()
        # The bridge answers errors until a client opens the MAVLink port, so SITL is not ready before that
        if "SIMSTATE" not in self.latest:
            raise OSError("SITL has not sent SIMSTATE yet")

    def stop(self) -> None:
        self.stopping.set()
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                self.process.kill()
        if self.process:
            logger.debug("SITL exit status %s", self.process.returncode)

    def monitor_loop(self) -> None:
        from pymavlink import mavutil  # pylint: disable=import-outside-toplevel

        def connect() -> Any:
            return mavutil.mavlink_connection(f"tcp:127.0.0.1:{MAVLINK_PORT}")

        link = wait_until(connect, 60, interval=0.5, description="the SITL MAVLink port")
        link.mav.request_data_stream_send(1, 1, mavutil.mavlink.MAV_DATA_STREAM_ALL, 10, 1)
        while not self.stopping.is_set():
            message = link.recv_match(blocking=True, timeout=1)
            if message is not None and message.get_type() != "BAD_DATA":
                self.latest[message.get_type()] = message

    def truth(self) -> dict[str, float]:
        self.check_alive()
        if not self.monitor.is_alive():
            raise RuntimeError("the SITL monitor stopped, so its data is old")
        state, pressure = self.latest["SIMSTATE"], self.latest.get("SCALED_PRESSURE")
        return {
            "roll": state.roll, "pitch": state.pitch, "yaw": state.yaw,
            "lat": state.lat * 1e-7, "lon": state.lng * 1e-7,
            "pressure": pressure.press_abs if pressure else math.nan,
        }  # fmt: skip
