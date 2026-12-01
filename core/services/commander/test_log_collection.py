import os
import sys
from pathlib import Path
from typing import List, Optional

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from log_collection import (
    AUTOPILOT,
    MIN_FLIGHT_LOG_SIZE,
    STREAMED_BINLOGS,
    SYSTEM,
    TELEMETRY,
    InvalidLogCategoryError,
    LogCollector,
)

NOW = 1_700_000_000.0
DAY = 24 * 60 * 60
DATA = b"x" * (MIN_FLIGHT_LOG_SIZE + 1)


def write(path: Path, content: bytes = DATA, mtime: Optional[float] = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    os.utime(path, (mtime or NOW, mtime or NOW))
    return path


@pytest.fixture(name="shortcuts")
def fixture_shortcuts(tmp_path: Path) -> Path:
    return tmp_path / "shortcuts"


@pytest.fixture(name="collector")
def fixture_collector(tmp_path: Path, shortcuts: Path) -> LogCollector:
    return LogCollector(
        autopilot_dir=shortcuts / "ardupilot_logs" / "firmware" / "logs",
        mavlink_dir=shortcuts / "ardupilot_logs" / "logs",
        system_dir=tmp_path / "var" / "logs" / "blueos",
        shortcuts_root=shortcuts,
    )


def names(collector: LogCollector, category: str, since: Optional[float] = None) -> List[str]:
    return [entry.path.name for entry in collector.collect([category], since)]


def test_categories_select_their_own_files(collector: LogCollector) -> None:
    autopilot = collector.categories[AUTOPILOT].directory
    mavlink = collector.categories[TELEMETRY].directory
    system = collector.categories[SYSTEM].directory
    write(autopilot / "00000001.BIN")
    write(autopilot / "nested" / "00000002.bin")
    write(autopilot / "LASTLOG.TXT")
    write(mavlink / "00001-2024-01-01.tlog")
    write(mavlink / "00001-2024-01-01.bin")
    write(mavlink / "notes.txt")
    write(system / "commander" / "usage.log")
    write(system / "host_diagnostics" / "dmesg.txt")
    write(system / "commander" / "old.log.gz")

    assert names(collector, AUTOPILOT) == ["00000001.BIN", "00000002.bin"]
    assert names(collector, TELEMETRY) == ["00001-2024-01-01.tlog"]
    assert names(collector, STREAMED_BINLOGS) == ["00001-2024-01-01.bin"]
    assert sorted(names(collector, SYSTEM)) == ["dmesg.txt", "old.log.gz", "usage.log"]


def test_mavlink_categories_do_not_recurse_into_subfolders(collector: LogCollector) -> None:
    mavlink = collector.categories[TELEMETRY].directory
    write(mavlink / "sub" / "deep.tlog")
    write(mavlink / "top.tlog")

    assert names(collector, TELEMETRY) == ["top.tlog"]


def test_small_flight_logs_and_empty_system_logs_are_skipped(collector: LogCollector) -> None:
    autopilot = collector.categories[AUTOPILOT].directory
    mavlink = collector.categories[TELEMETRY].directory
    system = collector.categories[SYSTEM].directory
    write(autopilot / "00000001.BIN", b"")
    write(autopilot / "00000002.BIN", b"x" * MIN_FLIGHT_LOG_SIZE)
    write(autopilot / "00000003.BIN")
    write(mavlink / "header_only.tlog", b"x" * MIN_FLIGHT_LOG_SIZE)
    write(mavlink / "streamed.bin", b"x")
    write(system / "empty.log", b"")
    write(system / "tiny.log", b"x")

    assert names(collector, AUTOPILOT) == ["00000003.BIN"]
    assert not names(collector, TELEMETRY)
    assert not names(collector, STREAMED_BINLOGS, since=0)
    assert names(collector, SYSTEM) == ["tiny.log"]


def test_since_filters_by_modification_time(collector: LogCollector) -> None:
    autopilot = collector.categories[AUTOPILOT].directory
    write(autopilot / "old.BIN", mtime=NOW - 10 * DAY)
    write(autopilot / "edge.BIN", mtime=NOW - DAY)
    write(autopilot / "new.BIN", mtime=NOW)

    assert names(collector, AUTOPILOT) == ["edge.BIN", "new.BIN", "old.BIN"]
    assert names(collector, AUTOPILOT, since=NOW - DAY) == ["edge.BIN", "new.BIN"]
    assert names(collector, AUTOPILOT, since=NOW + 1) == []


def test_summary_counts_range_and_totals(collector: LogCollector) -> None:
    autopilot = collector.categories[AUTOPILOT].directory
    write(autopilot / "a.BIN", b"x" * 200, mtime=NOW - 10 * DAY)
    write(autopilot / "b.BIN", b"x" * 300, mtime=NOW)
    write(autopilot / "empty.BIN", b"")

    assert collector.summarize([AUTOPILOT, TELEMETRY], since=NOW - DAY) == {
        AUTOPILOT: {"files": 1, "bytes": 300, "total_files": 2, "total_bytes": 500, "newest": NOW},
        TELEMETRY: {"files": 0, "bytes": 0, "total_files": 0, "total_bytes": 0, "newest": None},
    }
    assert collector.summarize([AUTOPILOT])[AUTOPILOT] == {
        "files": 2,
        "bytes": 500,
        "total_files": 2,
        "total_bytes": 500,
        "newest": NOW,
    }


def test_missing_directories_are_empty(tmp_path: Path) -> None:
    collector = LogCollector(
        autopilot_dir=tmp_path / "missing",
        mavlink_dir=tmp_path / "missing",
        system_dir=tmp_path / "missing",
        shortcuts_root=tmp_path,
    )

    assert not collector.collect(list(collector.categories))


def test_symlinks_cannot_escape_the_category_folder(tmp_path: Path, collector: LogCollector) -> None:
    autopilot = collector.categories[AUTOPILOT].directory
    outside = write(tmp_path / "outside" / "secret.bin")
    write(autopilot / "00000001.BIN")
    (autopilot / "escape.bin").symlink_to(outside)
    (autopilot / "outside_dir").symlink_to(outside.parent, target_is_directory=True)
    (autopilot / "loop").symlink_to(autopilot, target_is_directory=True)

    assert names(collector, AUTOPILOT) == ["00000001.BIN"]


def test_symlink_aliases_are_listed_once(collector: LogCollector) -> None:
    autopilot = collector.categories[AUTOPILOT].directory
    target = write(autopilot / "00000002.BIN")
    (autopilot / "00000001.bin").symlink_to(target)
    (autopilot / "zz_alias.bin").symlink_to(target)

    entries = collector.collect([AUTOPILOT])

    assert [entry.path.name for entry in entries] == ["00000001.bin"]
    assert collector.summarize([AUTOPILOT])[AUTOPILOT]["total_files"] == 1


def test_filebrowser_paths(tmp_path: Path, shortcuts: Path, collector: LogCollector) -> None:
    assert collector.filebrowser_path(shortcuts / "ardupilot_logs" / "firmware" / "logs" / "1.BIN") == (
        "ardupilot_logs/firmware/logs/1.BIN"
    )
    assert collector.filebrowser_path(shortcuts / "ardupilot_logs" / ".." / "x.tlog") == "x.tlog"
    system_file = tmp_path / "var" / "logs" / "blueos" / "commander" / "usage.log"
    assert collector.filebrowser_path(system_file) == f"system_root{system_file}"

    default_collector = LogCollector(system_dir=Path("/var/logs/blueos"))
    assert default_collector.filebrowser_path(Path("/var/logs/blueos/a/b.log")) == "system_root/var/logs/blueos/a/b.log"
    assert default_collector.filebrowser_path(Path("/shortcuts/ardupilot_logs/logs/a.tlog")) == (
        "ardupilot_logs/logs/a.tlog"
    )


def test_default_folders_follow_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BLUEOS_LOG_FOLDER_PATH", "/tmp/blueos-logs/")
    monkeypatch.setenv("BLUEOS_MAVLINK_LOG_FOLDER_PATH", "/shortcuts/ardupilot_logs/logs/")

    collector = LogCollector()

    assert collector.categories[SYSTEM].directory == Path("/tmp/blueos-logs")
    assert collector.categories[TELEMETRY].directory == Path("/shortcuts/ardupilot_logs/logs")
    assert collector.categories[AUTOPILOT].directory == Path("/shortcuts/ardupilot_logs/firmware/logs")
    assert collector.filebrowser_path(collector.categories[SYSTEM].directory) == "system_root/tmp/blueos-logs"


def test_parse_categories(collector: LogCollector) -> None:
    assert collector.parse_categories(" autopilot,system,autopilot ") == [AUTOPILOT, SYSTEM]

    with pytest.raises(InvalidLogCategoryError, match="Unknown log categories: bogus"):
        collector.parse_categories("autopilot,bogus")
    with pytest.raises(InvalidLogCategoryError):
        collector.parse_categories(" , ")
    with pytest.raises(InvalidLogCategoryError):
        collector.collect(["bogus"])
