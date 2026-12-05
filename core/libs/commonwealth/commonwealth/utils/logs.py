import functools
import logging
import os
import re
import sys
from datetime import datetime, timezone
from logging import LogRecord
from pathlib import Path
from types import FrameType
from typing import TYPE_CHECKING, Any, Optional, Set, TextIO, Union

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
# Control characters, DEL, C1, line and paragraph separators and bidirectional overrides, and the backslash, so that a
# literal `\x1b` in the input and an escaped ESC differ in the log (as in CPython http.server). LF is kept (the next
# lines are indented) and TAB is harmless.
_CONTROLS = re.compile("[\\\\\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]")

# Longest exception chain that gets copied. Loguru reads a chain with recursion and drops the record when
# it is too deep.
MAX_CHAIN = 100


def _escape(match: "re.Match[str]") -> str:
    code = ord(match.group())
    if code == 0x5C:
        return "\\\\"
    return f"\\x{code:02x}" if code < 256 else f"\\u{code:04x}"


def _escape_text(text: str) -> str:
    if text.isprintable() and "\\" not in text:
        return text
    return _CONTROLS.sub(_escape, text).replace("\n", "\n    ")


@functools.lru_cache(maxsize=128)
def _escaped_type(exc_type: type) -> type:
    # Same name and module, so loguru prints the original type. `__reduce__` keeps the record picklable for `enqueue`.
    return type(
        exc_type.__name__,
        (BaseException,),
        {
            "__module__": exc_type.__module__,
            "__qualname__": exc_type.__qualname__,
            "__str__": lambda self: self.text,
            "__reduce__": lambda self: (Exception, (self.text,)),
        },
    )


def _safe_str(value: object) -> str:
    try:
        return str(value)
    except Exception:  # pylint: disable=broad-except
        return f"<unprintable {type(value).__name__} object>"


def _escape_exceptions(root: BaseException) -> BaseException:
    """Copy the exception chain that loguru prints, with escaped text. Loguru then draws its colored traceback."""
    seen: Set[int] = set()
    head: Optional[BaseException] = None
    previous: Any = None
    link = ""
    error: Optional[BaseException] = root
    while error is not None and id(error) not in seen and len(seen) < MAX_CHAIN:
        seen.add(id(error))
        # Classes are hashable at run time, but typeshed does not say so.
        copy = _escaped_type(type(error))()  # type: ignore[arg-type]
        copy.text = _escape_text(_safe_str(error))
        copy.__traceback__ = error.__traceback__
        notes = getattr(error, "__notes__", None)
        if isinstance(notes, list):
            # Python prints each note line with no prefix, so the first line needs the indent too.
            copy.__notes__ = ["    " + _escape_text(_safe_str(note)) for note in notes]
        if previous is None:
            head = copy
        else:
            setattr(previous, link, copy)
        previous = copy
        # Same choice as loguru: the cause, else the context unless it is suppressed.
        if error.__cause__ is not None and id(error.__cause__) not in seen:
            error, link = error.__cause__, "__cause__"
        elif not error.__suppress_context__:
            error, link = error.__context__, "__context__"
        else:
            error = None
    if error is not None and id(error) not in seen:
        previous.__notes__ = [*getattr(previous, "__notes__", []), "    (exception chain truncated)"]
    assert head is not None
    return head


def sanitize_record(record: "Record") -> None:
    """Keep outside text from forging a log line: escape control characters and indent each line after the first.

    The exception text is escaped on a copy of the exception, so loguru still renders its colored traceback.
    """
    # With loguru 0.5.3, `opt(colors=True)` builds `colored_message` before this patcher runs, so a colorized sink
    # prints that text without the escape. No code uses it: do not add such a call.
    record["message"] = _escape_text(record["message"])
    exception = record["exception"]
    if exception is not None and exception.value is not None:
        # The original type may not be picklable (local classes), and loguru prints the type of the copy anyway.
        record["exception"] = exception._replace(type=BaseException, value=_escape_exceptions(exception.value))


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
        # diagnose prints repr() of local values after the escape step, and a custom __repr__ can return raw control
        # characters or a secret. It stays off for the log files (users send them to support); the switch is only for
        # a developer who reads the terminal.
        diagnose = os.environ.get("BLUEOS_LOG_DIAGNOSE") == "1"
        logger.add(sys.stderr, format=ISO8601_LOG_FORMAT, enqueue=True, diagnose=diagnose)
        logger.add(get_new_log_path(service_name), rotation="10 MB", format=ISO8601_LOG_FORMAT, diagnose=False)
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
