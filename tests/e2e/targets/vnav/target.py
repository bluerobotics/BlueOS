import contextlib
import logging
import os
import re
import shutil
import subprocess
import tempfile
import tty
from collections.abc import Iterator
from pathlib import Path

from blueos.core import BlueOS
from features.vehicle import SerialPeer, VirtualNavigator
from images import BOOTSTRAP, CORE
from targets import docker
from targets.target import Target
from targets.vnav.sitl import Sitl

E2E_DIR = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
BUILD_DIR = E2E_DIR / ".cache" / "vnav"
STATE_DIR = "/var/lib/vnav"
PCA9685_CLOCK_MHZ = 24.576
# The GPIO registers of the BCM2711 as the firmware maps them: the file bound to /dev/mem is as long as this address
GPIO_BASE = 0xFE200000
GPFSEL0, GPSET0, GPCLR0, GPLEV0 = 0x00, 0x1C, 0x28, 0x34
CONTAINERS = ("blueos-bootstrap", "blueos-core")
# The core reads the Pi model and the SoC address range from these
BINDS = {
    f"{STATE_DIR}/cpuinfo": {"bind": "/proc/cpuinfo", "mode": "ro"},
    "/run/vnav-dt": {"bind": "/run/vnav-dt", "mode": "ro"},
}
# linux/arm/v7 runs the 32-bit userland of the core image on a 64-bit kernel, like BlueOS on a 32-bit Raspberry Pi OS
CORE_PLATFORM = os.environ.get("E2E_CORE_PLATFORM", "")
logger = logging.getLogger(__name__)


class PtyPeer:
    """The master side of a pseudo terminal, its slave is the serial port of the firmware"""

    def __init__(self) -> None:
        self.master, self.slave = os.openpty()
        os.set_blocking(self.master, False)
        tty.setraw(self.slave)
        self.path = os.ttyname(self.slave)

    def write(self, data: bytes) -> None:
        with contextlib.suppress(BlockingIOError):
            os.write(self.master, data)

    def close(self) -> None:
        os.close(self.master)
        os.close(self.slave)


class VnavVirtualNavigator:
    def __init__(self, target: "VnavTarget") -> None:
        self.target = target

    def truth(self) -> dict[str, float]:
        return self.target.sitl.truth()

    def pwm_us(self, channel: int) -> int:
        registers = [0x06 + 4 * channel + offset for offset in range(4)] + [0xFE]
        reads = "; ".join(f"i2cget -y 4 0x40 {register}" for register in registers)
        values = self.target.shell(f"sudo sh -c '{reads}'").split()
        on_low, on_high, off_low, off_high, prescale = (int(value, 16) for value in values)
        return round((((off_high << 8) | off_low) - ((on_high << 8) | on_low)) * (prescale + 1) / PCA9685_CLOCK_MHZ)

    @staticmethod
    def gpio_register(offset: int, value: int | None = None) -> int:
        """Reads a GPIO register from the file the firmware maps as /dev/mem, writes it when there is a value"""
        with open(f"{STATE_DIR}/mem", "r+b", buffering=0) as memory:
            if value is not None:
                os.pwrite(memory.fileno(), value.to_bytes(4, "little"), GPIO_BASE + offset)
            return int.from_bytes(os.pread(memory.fileno(), 4, GPIO_BASE + offset), "little")

    def set_gpio_input(self, pin: int, level: bool) -> None:
        levels = self.gpio_register(GPLEV0)
        self.gpio_register(GPLEV0, levels | 1 << pin if level else levels & ~(1 << pin))

    def gpio_output(self, pin: int) -> dict[str, bool]:
        mode = self.gpio_register(GPFSEL0 + 4 * (pin // 10)) >> (pin % 10 * 3) & 0b111
        return {
            "output": mode == 1,
            "set": bool(self.gpio_register(GPSET0) & 1 << pin),
            "clear": bool(self.gpio_register(GPCLR0) & 1 << pin),
        }

    @contextlib.contextmanager
    def serial_peer(self) -> Iterator[SerialPeer]:
        peer = PtyPeer()
        try:
            yield peer
        finally:
            peer.close()

    def platform(self) -> str:
        # ardupilot_manager looks at the userland of the core, not at the kernel
        return "navigator" if CORE_PLATFORM == "linux/arm/v7" else "navigator64"

    def copy_firmware_logs(self, destination: Path) -> list[Path]:
        return self.target.copy_firmware_logs(destination)


class VnavTarget(Target):
    """BlueOS in docker on this arm64 host, which looks like a Pi 4 with a Navigator whose chips are in the SITL"""

    name = "vnav"
    required_tools = ("docker", "sudo", "i2cget")

    def __init__(self) -> None:
        super().__init__()
        if missing := [tool for tool in self.required_tools if not shutil.which(tool)]:
            raise RuntimeError(f"the vnav target needs {', '.join(missing)} installed")
        if not (BUILD_DIR / "ardusub").exists():
            raise RuntimeError("the vnav target needs targets/vnav/build.sh to run first")
        (E2E_DIR / ".run").mkdir(exist_ok=True)
        self.run_dir = Path(tempfile.mkdtemp(prefix="", dir=E2E_DIR / ".run"))
        self.sitl = Sitl(BUILD_DIR / "ardusub", BUILD_DIR / "sub.parm", self.run_dir)
        self.features = {VirtualNavigator: VnavVirtualNavigator(self)}
        self.owns_containers = False

    @property
    def base_url(self) -> str:
        return "http://127.0.0.1"

    def up(self) -> None:
        # down() removes these containers, so they must not be someone else's
        if taken := set(self.shell("sudo docker ps -a --format '{{.Names}}'").split()) & set(CONTAINERS):
            raise RuntimeError(f"the containers {', '.join(sorted(taken))} exist, the vnav target would remove them")
        self.owns_containers = True
        logger.debug("starting sitl")
        self.sitl.start()
        self.shell(f"sudo {HERE}/setup.sh {BUILD_DIR} {self.run_dir}")
        for image, platform in ((CORE, CORE_PLATFORM), (BOOTSTRAP, "")):
            # CI loads the core image it built, which no registry has
            docker.pull_if_missing(image, platform)
        logger.debug("starting bootstrap")
        docker.start_bootstrap(self.shell, self.run_dir, BINDS)
        BlueOS(self.base_url).wait_ready()

    def down(self) -> None:
        logger.debug("stopping blueos")
        try:
            if self.owns_containers:
                self.collect_logs()
                self.shell(f"sudo docker rm -f {' '.join(CONTAINERS)} || true")
        finally:
            if self.owns_containers:
                self.shell(f"sudo {HERE}/teardown.sh")
            self.sitl.stop()

    def copy_firmware_logs(self, destination: Path) -> list[Path]:
        self.shell(
            f"sudo docker cp blueos-core:/root/.config/ardupilot-manager/firmware/logs {destination}"
            f" && sudo chown -R {os.getuid()} {destination}"
        )
        return sorted(destination.rglob("*.BIN"), key=lambda path: path.stat().st_mtime)

    def collect_logs(self) -> None:
        logs = self.run_dir / "logs"
        logs.mkdir()
        commands = {
            "docker-ps.txt": "sudo docker ps -a",
            "bootstrap.log": "sudo docker logs blueos-bootstrap 2>&1",
            "core.log": "sudo docker logs blueos-core 2>&1",
            "ps.txt": "ps aux",
            "dmesg.txt": "sudo dmesg | tail -300",
            "tmux.txt": "sudo docker exec blueos-core bash -c "
            """'for s in $(tmux ls -F "#S"); do echo "== $s"; tmux capture-pane -p -S - -t "$s"; done'""",
        }
        for name, command in commands.items():
            result = subprocess.run(command, shell=True, capture_output=True, text=True, check=False)
            (logs / name).write_text(result.stdout + result.stderr)
        try:
            self.copy_firmware_logs(self.run_dir / "firmware-logs")
        except RuntimeError as error:
            logger.warning("no firmware logs: %s", error)

    def check_bus_ioctls(self, bits: int) -> None:
        binary = BUILD_DIR / ("bench" if bits == 64 else f"bench{bits}")
        if not binary.exists():
            raise NotImplementedError(f"{binary.name} was not built, no {bits}-bit compiler on this host")
        # Some arm64 CPUs, like the Neoverse-V3, cannot run 32-bit programs
        if bits == 32 and not re.search(r"CPU op-mode.*32-bit", self.shell("lscpu")):
            raise NotImplementedError("this CPU cannot run 32-bit programs")
        self.shell(f"sudo {binary} check")

    def round_trip_us(self) -> dict[str, dict[str, float]]:
        """The time of one I2C or SPI transfer from a process to the simulated chip, as p50 and p99 per device"""
        result = {}
        for line in self.shell(f"sudo {BUILD_DIR}/bench cuse 3000").splitlines():
            if match := re.search(r"^cuse (.*?)\s+n=\d+ errors=(\d+) bad=(\d+) .* p50=([\d.]+) p99=([\d.]+)", line):
                result[match[1].strip()] = {
                    "errors": int(match[2]),
                    "bad": int(match[3]),
                    "p50": float(match[4]),
                    "p99": float(match[5]),
                }
        return result

    def shell(self, command: str) -> str:
        result = subprocess.run(command, shell=True, capture_output=True, text=True, check=False)
        if result.returncode != 0:
            raise RuntimeError(f"'{command}' failed ({result.returncode}): {result.stdout}{result.stderr}")
        return result.stdout

    def reboot(self) -> None:
        raise NotImplementedError("the vnav target runs on the host, it does not reboot it")
