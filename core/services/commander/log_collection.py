"""Select BlueOS log files by category and age, for log summaries and unified downloads."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Set, Tuple, TypedDict

SHORTCUTS_ROOT = Path("/shortcuts")
# Filebrowser shortcut pointing to the host root, used for files outside SHORTCUTS_ROOT
SYSTEM_ROOT_SHORTCUT = "system_root"

AUTOPILOT = "autopilot"
TELEMETRY = "telemetry"
STREAMED_BINLOGS = "streamed_binlogs"
SYSTEM = "system"

DEFAULT_AUTOPILOT_LOG_FOLDER_PATH = "/shortcuts/ardupilot_logs/firmware/logs"
DEFAULT_MAVLINK_LOG_FOLDER_PATH = "/shortcuts/ardupilot_logs/logs"
DEFAULT_SYSTEM_LOG_FOLDER_PATH = "/var/logs/blueos"

# Same threshold as the Log Browser (LogManager.vue): smaller .BIN/.tlog files hold no flight data
MIN_FLIGHT_LOG_SIZE = 100


class InvalidLogCategoryError(ValueError):
    pass


@dataclass(frozen=True)
class LogCategory:
    name: str
    directory: Path
    # Lowercase file suffixes accepted by the category, None accepts every file
    suffixes: Optional[Tuple[str, ...]]
    recursive: bool
    # Only files larger than this many bytes are collected
    size_threshold: int = 0

    def accepts(self, path: Path) -> bool:
        return self.suffixes is None or path.suffix.lower() in self.suffixes


@dataclass(frozen=True)
class LogEntry:
    path: Path
    size: int
    mtime: float
    category: str


class CategorySummary(TypedDict):
    # Files modified at or after the requested time
    files: int
    bytes: int
    # Every file, regardless of the requested time
    total_files: int
    total_bytes: int
    newest: Optional[float]


class LogCollector:
    def __init__(
        self,
        autopilot_dir: Optional[Path] = None,
        mavlink_dir: Optional[Path] = None,
        system_dir: Optional[Path] = None,
        shortcuts_root: Path = SHORTCUTS_ROOT,
    ) -> None:
        autopilot = autopilot_dir or Path(DEFAULT_AUTOPILOT_LOG_FOLDER_PATH)
        mavlink = mavlink_dir or Path(os.environ.get("BLUEOS_MAVLINK_LOG_FOLDER_PATH", DEFAULT_MAVLINK_LOG_FOLDER_PATH))
        system = system_dir or Path(os.environ.get("BLUEOS_LOG_FOLDER_PATH", DEFAULT_SYSTEM_LOG_FOLDER_PATH))
        self.shortcuts_root = shortcuts_root
        self.categories: Dict[str, LogCategory] = {
            category.name: category
            for category in (
                # ArduPilot dataflash logs written by the autopilot itself (Linux boards, SITL)
                LogCategory(AUTOPILOT, autopilot, (".bin",), recursive=True, size_threshold=MIN_FLIGHT_LOG_SIZE),
                # Telemetry logs recorded by the MAVLink router and binlogs streamed over MAVLink
                LogCategory(TELEMETRY, mavlink, (".tlog",), recursive=False, size_threshold=MIN_FLIGHT_LOG_SIZE),
                LogCategory(STREAMED_BINLOGS, mavlink, (".bin",), recursive=False, size_threshold=MIN_FLIGHT_LOG_SIZE),
                # BlueOS service logs, log_zipper .gz archives and host diagnostics
                LogCategory(SYSTEM, system, None, recursive=True),
            )
        }

    def parse_categories(self, categories: str) -> List[str]:
        """Parse a comma separated list of category names."""
        names = list(dict.fromkeys(name.strip() for name in categories.split(",") if name.strip()))
        if not names:
            raise InvalidLogCategoryError("No log category requested.")
        unknown = [name for name in names if name not in self.categories]
        if unknown:
            raise InvalidLogCategoryError(
                f"Unknown log categories: {', '.join(unknown)}. Valid categories: {', '.join(self.categories)}."
            )
        return names

    def collect(self, categories: List[str], since: Optional[float] = None) -> List[LogEntry]:
        """Regular files of the given categories above their size threshold, modified at or after `since`.

        A file reachable through several paths (symlink aliases) is listed once, at its first path.
        """
        entries: List[LogEntry] = []
        seen: Set[Path] = set()
        for name in categories:
            category = self._category(name)
            for path in sorted(self._iter_candidates(category)):
                entry = self._entry(category, path, since)
                if entry is None:
                    continue
                resolved = entry.path.resolve()
                if resolved in seen:
                    continue
                seen.add(resolved)
                entries.append(entry)
        return entries

    def summarize(self, categories: List[str], since: Optional[float] = None) -> Dict[str, CategorySummary]:
        summary: Dict[str, CategorySummary] = {
            name: CategorySummary(files=0, bytes=0, total_files=0, total_bytes=0, newest=None) for name in categories
        }
        for entry in self.collect(categories):
            category_summary = summary[entry.category]
            category_summary["total_files"] += 1
            category_summary["total_bytes"] += entry.size
            newest = category_summary["newest"]
            category_summary["newest"] = entry.mtime if newest is None else max(newest, entry.mtime)
            if since is None or entry.mtime >= since:
                category_summary["files"] += 1
                category_summary["bytes"] += entry.size
        return summary

    def filebrowser_path(self, path: Path) -> str:
        """Path of a file relative to the filebrowser root (SHORTCUTS_ROOT)."""
        absolute = Path(os.path.abspath(path))
        if absolute.is_relative_to(self.shortcuts_root):
            return absolute.relative_to(self.shortcuts_root).as_posix()
        return f"{SYSTEM_ROOT_SHORTCUT}/{absolute.relative_to(absolute.anchor).as_posix()}"

    def _category(self, name: str) -> LogCategory:
        try:
            return self.categories[name]
        except KeyError as error:
            raise InvalidLogCategoryError(f"Unknown log category: {name}.") from error

    @staticmethod
    def _iter_candidates(category: LogCategory) -> Iterator[Path]:
        if not category.directory.is_dir():
            return
        if not category.recursive:
            yield from (path for path in category.directory.iterdir() if category.accepts(path))
            return
        # Directory symlinks are listed but never followed, avoiding loops and escapes
        for directory, _subdirectories, filenames in os.walk(category.directory):
            yield from (Path(directory, filename) for filename in filenames if category.accepts(Path(filename)))

    @staticmethod
    def _entry(category: LogCategory, path: Path, since: Optional[float]) -> Optional[LogEntry]:
        try:
            if path.is_symlink():
                target = path.resolve(strict=True)
                if not target.is_relative_to(category.directory.resolve()):
                    return None
            file_stat = path.stat()
        except (OSError, RuntimeError):
            return None
        if not stat.S_ISREG(file_stat.st_mode) or file_stat.st_size <= category.size_threshold:
            return None
        if since is not None and file_stat.st_mtime < since:
            return None
        return LogEntry(path=path, size=file_stat.st_size, mtime=file_stat.st_mtime, category=category.name)
