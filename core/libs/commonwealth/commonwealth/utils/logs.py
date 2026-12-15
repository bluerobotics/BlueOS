import logging
import re
import sys
import traceback
from datetime import datetime, timezone
from logging import LogRecord
from pathlib import Path
from types import FrameType
from typing import TYPE_CHECKING, Any, Optional, TextIO, Union

from loguru import logger

if TYPE_CHECKING:
    from loguru import Record

# ISO 8601 UTC (e.g. 2026-08-11T19:15:00.123Z), with loguru's default colors.
# Tags are stripped automatically when the sink is not a terminal.
ISO8601_LOG_FORMAT = (
    "<green>{time:YYYY-MM-DDTHH:mm:ss.SSS!UTC}Z</green> | <level>{level:<8}</level> | "
    "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> - <level>{message}</level>"
)


# --- begin shared sanitize_record ---
# Control characters, DEL, C1, line and paragraph separators and bidirectional controls. A run of backslashes is
# doubled only when `xHH`, `u{` or a control character follows it: a literal `\x1b` in the input and an escaped ESC
# then differ in the log, and any other backslash (a path, a JSON string) stays as it is. An escaped character above
# U+00FF is written as `\u{HHHH}`: the braces keep JSON `\uHHHH` text out of the trigger. The look-behind keeps the
# match linear on a long run of backslashes. LF is kept (the next lines are indented) and TAB is harmless.
_CONTROL = "[\x00-\x08\x0b-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]"
_ESCAPABLE = re.compile(rf"(?<!\\)(\\+)(?=x[0-9a-f]{{2}}|u\{{|{_CONTROL})|{_CONTROL}")


def _escape(match: "re.Match[str]") -> str:
    if match.group(1):
        return match.group(1) * 2
    code = ord(match.group())
    return f"\\x{code:02x}" if code < 256 else f"\\u{{{code:04x}}}"


def _escape_text(text: str) -> str:
    if text.isprintable() and "\\" not in text:
        return text
    return _ESCAPABLE.sub(_escape, text).replace("\n", "\n    ")


def exception_to_text(record: Any) -> None:
    # Loguru would render the variables of each frame (a 100 MB variable raised the Pi 4 peak from 133 to 418 MB) and,
    # on 0.5.3, pickle the exception object for the enqueue=True sink, which loses the record of a 5xx HTTPException.
    exception = record["exception"]
    if exception is not None:
        record["message"] += "\n" + "".join(traceback.format_exception(*exception)).rstrip()
        record["exception"] = None


def sanitize_record(record: "Record") -> None:
    """Keep outside text from forging a log line: escape control characters and indent each line after the first.

    The exception is text in the message first, so its text is escaped too.
    """
    exception_to_text(record)
    # With loguru 0.5.3, `opt(colors=True)` builds `colored_message` before this patcher runs, so a colorized sink
    # prints that text without the escape. No code uses it: do not add such a call.
    record["message"] = _escape_text(record["message"])


# --- end shared sanitize_record ---


class LogRotator:
    def __init__(self, period_seconds: int):
        self._last_time = datetime.now(timezone.utc)
        self._period_seconds = period_seconds

    def should_rotate(self, message: Any, _file: TextIO) -> bool:
        if (message.record["time"] - self._last_time).total_seconds() > self._period_seconds:
            self._last_time = datetime.now(timezone.utc)
            return True
        return False


class InterceptHandler(logging.Handler):
    def emit(self, record: LogRecord) -> None:
        # Get corresponding Loguru level if it exists
        level: Union[int, str]
        try:
            level = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno

        # Find caller from where originated the logged message
        frame: Optional[FrameType]
        frame, depth = logging.currentframe(), 2
        while frame and frame.f_code.co_filename == logging.__file__:
            frame = frame.f_back
            depth += 1

        logger.opt(depth=depth, exception=record.exc_info).log(level, record.getMessage())


def get_new_log_path(service_name: str) -> Path:
    """Get default Path to a new log for a given service."""
    # Prevent problematic service names
    if service_name == "":
        raise ValueError("Service name cannot be empty")
    if "/" in service_name:
        raise ValueError("Service name cannot contain forward slash character ('/').")
    if "." in service_name:
        raise ValueError("Service name cannot contain extension-separation character ('.').")

    # Create folder for service logs if it doesn't exist yet
    default_log_folder = Path("/var/logs/blueos/services")
    service_log_folder = default_log_folder.joinpath(service_name)
    service_log_folder.mkdir(parents=True, exist_ok=True)

    # Returned log path are service-specific and store datetime information
    # ISO 8601 basic format, since the extended one is not filename friendly
    datetime_now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return service_log_folder.joinpath(f"logfile_{datetime_now}.log")


def init_logger(service_name: str) -> None:
    try:
        logger.remove()
        logger.configure(patcher=sanitize_record)
        logger.add(sys.stderr, format=ISO8601_LOG_FORMAT, enqueue=True)
        logger.add(get_new_log_path(service_name), rotation="10 MB", format=ISO8601_LOG_FORMAT)
    except Exception as e:
        print(f"Error: unable to set logging path: {e}")


def stack_trace_message(error: BaseException) -> str:
    """Get string containing joined messages from all exceptions in stack trace, beginning with the most recent one."""
    message = str(error)
    sub_error = error.__cause__
    while sub_error is not None:
        message = f"{message} {sub_error}"
        sub_error = sub_error.__cause__
    return message
