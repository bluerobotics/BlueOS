import functools
import re
from typing import TYPE_CHECKING, Any, Optional, Set

if TYPE_CHECKING:
    from loguru import Record

# Copy of commonwealth.utils.logs.sanitize_record: the bootstrap image does not ship commonwealth.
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
