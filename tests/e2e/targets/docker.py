import json
import logging
import subprocess
from collections.abc import Callable
from pathlib import Path

from images import BOOTSTRAP, CORE
from targets.sil.vm.ssh import Ssh
from utils.retry import wait_until

STARTUP_JSON = Path(__file__).resolve().parents[3] / "bootstrap" / "startup.json.default"
CONFIG_DIR = "/root/.config/blueos"
logger = logging.getLogger(__name__)


def startup_json(run_dir: Path, binds: dict[str, dict[str, str]] | None = None) -> Path:
    config = json.loads(STARTUP_JSON.read_text())
    image, separator, tag = CORE.rpartition(":")
    if not separator or "/" in tag:
        raise ValueError(f"E2E_CORE_IMAGE '{CORE}' needs an explicit tag, like name:tag")
    config["core"]["image"], config["core"]["tag"] = image, tag
    config["core"]["binds"].update(binds or {})
    path = run_dir / "startup.json"
    path.write_text(json.dumps(config, indent=4))
    return path


def has_platform(loaded: str, wanted: str) -> bool:
    """Compares the "architecture/variant" of a loaded image with a platform like linux/arm/v7"""
    architecture, _, variant = loaded.partition("/")
    wanted_architecture, _, wanted_variant = wanted.removeprefix("linux/").partition("/")
    return not wanted or (
        architecture == wanted_architecture and (variant == wanted_variant or not (variant and wanted_variant))
    )


def pull_if_missing(image: str, platform: str = "") -> None:
    platform_option = ["--platform", platform] if platform else []
    # "docker image inspect --platform" needs Docker 28.1, so compare the architecture here
    inspect = ["docker", "image", "inspect", "--format", "{{.Architecture}}/{{.Variant}}", image]
    loaded = subprocess.run(inspect, capture_output=True, check=False, text=True)
    if loaded.returncode != 0 or not has_platform(loaded.stdout.strip(), platform):
        command = ["docker", "pull", "-q", *platform_option, image]
        wait_until(
            lambda: subprocess.run(command, check=True, capture_output=True),
            600,
            errors=(subprocess.CalledProcessError,),
            description=f"docker pull {image}",
        )


def load(ssh: Ssh, image: str) -> None:
    logger.debug("loading %s", image)
    pull_if_missing(image)
    with subprocess.Popen(["docker", "save", image], stdout=subprocess.PIPE) as save:
        ssh.run("sudo docker load", stdin=save.stdout)
    if save.returncode != 0:
        raise RuntimeError(f"docker save {image} failed ({save.returncode})")


def start_blueos(ssh: Ssh, run_dir: Path) -> None:
    load(ssh, CORE)
    load(ssh, BOOTSTRAP)
    logger.debug("starting bootstrap")
    ssh.put(startup_json(run_dir), f"{CONFIG_DIR}/bootstrap/startup.json")
    run_bootstrap(ssh.run)


def start_bootstrap(
    shell: Callable[[str], object], run_dir: Path, binds: dict[str, dict[str, str]] | None = None
) -> None:
    shell(f"sudo mkdir -p {CONFIG_DIR}/bootstrap /var/logs/blueos")
    shell(f"sudo install {startup_json(run_dir, binds)} {CONFIG_DIR}/bootstrap/startup.json")
    run_bootstrap(shell)


def run_bootstrap(run: Callable[[str], object]) -> None:
    run(
        "sudo docker run -d -t --restart unless-stopped --name blueos-bootstrap --net=host "
        f"-v {CONFIG_DIR}/bootstrap:/root/.config/bootstrap "
        "-v /var/run/docker.sock:/var/run/docker.sock -v /var/logs/blueos:/var/logs/blueos "
        f"-e BLUEOS_CONFIG_PATH={CONFIG_DIR} {BOOTSTRAP}"
    )
