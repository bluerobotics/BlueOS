import json
import pathlib
import re
import threading
from datetime import datetime, timezone
from typing import Optional, Tuple

from loguru import logger

from commonwealth.settings.exceptions import BadSettingsFile, MigrationFail

save_lock = threading.Lock()


def clear_temp_files(folder: pathlib.Path) -> None:
    """Clear leftover fixed-name temporary files from older saves"""
    # Only remove the legacy settings-N.tmp name. Unique per-save temps are left alone; finally
    # cleans normal failures, and SIGKILL orphans are tiny settings JSON leftovers.
    # Must use the same non-reentrant lock as settings save() so we never unlink a .tmp file while
    # save() is still writing and about to os.replace() it.
    with save_lock:
        for temp_file in folder.glob("*.tmp"):
            if re.fullmatch(r"settings-\d+\.tmp", temp_file.name) is None:
                continue
            try:
                temp_file.unlink()
            except Exception as exception:
                logger.debug(f"Failed to clear temporary file {temp_file}: {exception}")


MAX_INVALID_COPIES = 5


def _copy_order(copy: pathlib.Path) -> Tuple[int, str]:
    # A copy number orders the copies, not the clock: a board with no clock battery can boot in the past.
    # Copies without a number (older name scheme) are the oldest.
    match = re.search(r"\.invalid-(\d{6})-", copy.name)
    return (int(match[1]) if match else 0, copy.name)


def _read_bytes_or_none(path: pathlib.Path) -> Optional[bytes]:
    # A copy can vanish after the glob, for example when a user deletes it
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def move_invalid_file_aside(file_path: pathlib.Path, exception: Exception) -> bool:
    """Returns False if the file could not be moved aside and must be left untouched"""
    # Only these messages are known to never echo setting values (they could hold passwords)
    reason = (
        str(exception)
        if isinstance(exception, (json.JSONDecodeError, BadSettingsFile, MigrationFail))
        else type(exception).__name__
    )
    try:
        copies = sorted(file_path.parent.glob(f"{file_path.name}.invalid-*"), key=_copy_order)
        content = file_path.read_bytes()
        same_copy = next((copy for copy in copies if _read_bytes_or_none(copy) == content), None)
        if same_copy:
            file_path.unlink()
            logger.warning(f"Invalid settings file {file_path} ({reason}) is already kept in {same_copy}")
            return True
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        number = _copy_order(copies[-1])[0] + 1 if copies else 1
        target = file_path.with_name(f"{file_path.name}.invalid-{number:06d}-{timestamp}")
        file_path.rename(target)
        logger.warning(f"Invalid settings file {file_path} ({reason}) was kept as {target}")
    except FileNotFoundError as error:
        if not file_path.exists():
            logger.debug(f"Invalid settings file {file_path} is already gone: {error}")
            return True
        logger.error(f"Failed to move invalid settings file {file_path} aside: {error}")
        return False
    except OSError as error:
        logger.error(f"Failed to move invalid settings file {file_path} aside: {error}")
        return False

    # Bounds the copies when something keeps producing new bad files on every load. The oldest copy is kept
    # because it is the one most likely to hold the user's real data.
    try:
        for old_copy in copies[1 : -(MAX_INVALID_COPIES - 2)]:
            old_copy.unlink(missing_ok=True)
    except OSError as error:
        logger.error(f"Failed to prune old invalid settings copies: {error}")
    return True
