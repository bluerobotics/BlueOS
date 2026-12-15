import re
import traceback
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from loguru import Record

# Copy of commonwealth.utils.logs.sanitize_record: the bootstrap image does not ship commonwealth.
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
