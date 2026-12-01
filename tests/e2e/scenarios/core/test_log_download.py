import hashlib
import io
import shlex
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath

import pytest
from blueos.core import BlueOS
from targets.target import Target

ARDUPILOT_MANAGER_DIR = "/root/.config/ardupilot-manager"
# Folders as seen from the core container
LOG_DIRS = {
    "autopilot": f"{ARDUPILOT_MANAGER_DIR}/firmware/logs",
    "telemetry": f"{ARDUPILOT_MANAGER_DIR}/logs",
    "streamed_binlogs": f"{ARDUPILOT_MANAGER_DIR}/logs",
    "system": "/var/logs/blueos",
}
CATEGORIES = tuple(LOG_DIRS)
# 2099-01-01, SITL and the router keep writing their own logs, which only a time this far ahead leaves out
SINCE = 4070908800
# 2100-01-01, the latest `since` commander accepts
MAX_SINCE = 4102444800
DAY = 24 * 60 * 60


@dataclass(frozen=True)
class LogFile:
    category: str
    name: str
    size: int
    # None keeps the time it is written at
    mtime: int | None

    @property
    def path(self) -> str:
        return f"{LOG_DIRS[self.category]}/{self.name}"


FIRST_BIN = LogFile("autopilot", "e2e_first.BIN", 2000, SINCE)
SECOND_BIN = LogFile("autopilot", "e2e_second.BIN", 3000, SINCE + 60)
# Flight logs need more than 100 bytes, so this one is never collected
TINY_BIN = LogFile("autopilot", "e2e_tiny.BIN", 100, SINCE + 120)
TLOG = LogFile("telemetry", "e2e_flight.tlog", 1500, SINCE + 180)
STREAMED_BIN = LogFile("streamed_binlogs", "e2e_streamed.bin", 2500, SINCE + 240)
# System logs have no minimum size
SYSTEM_LOG = LogFile("system", "e2e_service.log", 50, SINCE + 300)
SEEDED = (FIRST_BIN, SECOND_BIN, TINY_BIN, TLOG, STREAMED_BIN, SYSTEM_LOG)
RECENT_TLOG = LogFile("telemetry", "e2e_recent.tlog", 1200, None)
# 2001-01-01
OLD_TLOG = LogFile("telemetry", "e2e_old.tlog", 1300, 978307200)


def core_shell(target: Target, script: str) -> str:
    return target.shell(f"sudo docker exec blueos-core sh -c {shlex.quote(script)}")


class Logs:
    """Random log files written in the core container, deleted by remove"""

    def __init__(self, target: Target) -> None:
        self.target = target
        self.paths: list[str] = []

    def write(self, *logs: LogFile) -> dict[str, str]:
        """Returns the sha256 of each file, by name"""
        commands = []
        for log in logs:
            self.paths.append(log.path)
            command = f"mkdir -p {LOG_DIRS[log.category]} && head -c {log.size} /dev/urandom > {log.path}"
            if log.mtime is not None:
                command += f" && touch -d @{log.mtime} {log.path}"
            commands.append(f"{command} && sha256sum {log.path}")
        output = core_shell(self.target, " && ".join(commands))
        return {PurePosixPath(path).name: digest for digest, path in (line.split() for line in output.splitlines())}

    def remove(self) -> None:
        if self.paths:
            core_shell(self.target, shlex.join(["rm", "-f", *self.paths]))


@pytest.fixture(name="logs")
def logs_fixture(target: Target) -> Iterator[Logs]:
    logs = Logs(target)
    yield logs
    logs.remove()


@pytest.fixture(name="seeded", scope="module")
def seeded_fixture(target: Target) -> Iterator[dict[str, str]]:
    logs = Logs(target)
    try:
        yield logs.write(*SEEDED)
    finally:
        logs.remove()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.mark.usefixtures("seeded")
def test_summary_counts_seeded_logs(blueos: BlueOS) -> None:
    # Files, bytes and newest modification time, TINY_BIN is left out
    expected = {
        "autopilot": (2, FIRST_BIN.size + SECOND_BIN.size, SECOND_BIN.mtime),
        "telemetry": (1, TLOG.size, TLOG.mtime),
        "streamed_binlogs": (1, STREAMED_BIN.size, STREAMED_BIN.mtime),
        "system": (1, SYSTEM_LOG.size, SYSTEM_LOG.mtime),
    }
    summary = blueos.logs_summary(CATEGORIES, since=SINCE)
    assert set(summary) == set(CATEGORIES)
    for category, counts in summary.items():
        assert (counts["files"], counts["bytes"], counts["newest"]) == expected[category], category
        assert counts["total_files"] >= counts["files"] and counts["total_bytes"] >= counts["bytes"], category


@pytest.mark.usefixtures("seeded")
def test_download_check_counts_selection(blueos: BlueOS) -> None:
    check = blueos.check_logs_download(["autopilot", "telemetry"], since=SINCE)
    assert check == {"files": 3, "bytes": FIRST_BIN.size + SECOND_BIN.size + TLOG.size}


def test_single_log_is_sent_as_is(blueos: BlueOS, target: Target, seeded: dict[str, str]) -> None:
    # TINY_BIN is newer but too small, so only SECOND_BIN matches
    response = blueos.download_logs(["autopilot"], since=SECOND_BIN.mtime)
    assert response.status == 200
    assert response.headers["Content-Length"] == str(SECOND_BIN.size)
    assert response.headers["Content-Disposition"] == f'attachment; filename="{SECOND_BIN.name}"'
    assert sha256(response.body) == seeded[SECOND_BIN.name]
    # nginx consumes X-Accel-* headers, so this one is read from commander itself
    script = (
        "import urllib.request; print(urllib.request.urlopen("
        f"'http://127.0.0.1:9100/v1.0/logs/download?categories=autopilot&since={SECOND_BIN.mtime}'"
        ").headers['X-Accel-Buffering'])"
    )
    assert core_shell(target, f"python3 -c {shlex.quote(script)}") == "no"


def test_several_logs_are_zipped(blueos: BlueOS, seeded: dict[str, str]) -> None:
    response = blueos.download_logs(["autopilot", "telemetry", "streamed_binlogs"], since=SINCE)
    assert response.status == 200
    assert response.headers["Content-Type"] == "application/zip"
    assert response.headers["Content-Disposition"].startswith('attachment; filename="blueos-logs-')
    with zipfile.ZipFile(io.BytesIO(response.body)) as archive:
        entries = {name: sha256(archive.read(name)) for name in archive.namelist()}
    # Entries are named relative to the folder the files share, ardupilot_logs
    assert entries == {
        str(PurePosixPath(log.path).relative_to(ARDUPILOT_MANAGER_DIR)): seeded[log.name]
        for log in (FIRST_BIN, SECOND_BIN, TLOG, STREAMED_BIN)
    }


def test_max_age_counts_recent_logs(blueos: BlueOS, logs: Logs) -> None:
    before = blueos.logs_summary(["telemetry"], max_age=DAY)["telemetry"]
    logs.write(RECENT_TLOG, OLD_TLOG)
    after = blueos.logs_summary(["telemetry"], max_age=DAY)["telemetry"]
    assert after["files"] - before["files"] == 1
    assert after["bytes"] - before["bytes"] == RECENT_TLOG.size
    assert after["total_files"] - before["total_files"] == 2
    assert after["total_bytes"] - before["total_bytes"] == RECENT_TLOG.size + OLD_TLOG.size


@pytest.mark.usefixtures("seeded")
def test_nothing_to_download_is_not_found(blueos: BlueOS) -> None:
    assert blueos.download_logs(["autopilot", "telemetry"], since=MAX_SINCE).status == 404
    with pytest.raises(RuntimeError, match=r"failed \(404\)"):
        blueos.check_logs_download(["autopilot", "telemetry"], since=MAX_SINCE)


def test_unknown_category_is_rejected(blueos: BlueOS) -> None:
    with pytest.raises(RuntimeError, match=r"failed \(422\)"):
        blueos.logs_summary(["autopilot", "e2e_unknown"])
    assert blueos.download_logs(["e2e_unknown"], since=SINCE).status == 422
