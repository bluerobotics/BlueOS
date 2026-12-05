import io
import logging
import re
from pathlib import Path
from typing import Iterator

import pytest
from loguru import logger

from .. import logs

RECORD_START = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z \| ")
FORGED = "2026-01-01T00:00:00.000Z | CRITICAL | forged:line:1 - owned"
# LF is the only control character allowed in a log file.
ALLOWED = {"\n"}


@pytest.fixture(name="log_file")
def fixture_log_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    path = tmp_path / "service.log"
    monkeypatch.setattr(logs, "get_new_log_path", lambda _name: path)
    logs.init_logger("test")
    yield path
    logger.remove()
    logger.configure(patcher=lambda _record: None)


def _read(path: Path) -> str:
    logger.remove()
    return path.read_text(encoding="utf-8")


def _record_starts(text: str) -> int:
    return sum(1 for line in text.splitlines() if RECORD_START.match(line))


def _assert_no_raw_controls(text: str) -> None:
    assert [c for c in text if not c.isprintable() and c not in ALLOWED] == []


@pytest.mark.parametrize(
    "char", ["\n", "\r", "\x0b", "\x0c", "\x1b", "\x00", "\x7f", "\x85", "\u2028", "\u2029", "\u202e", "\u2066"]
)
def test_message_control_character_cannot_forge_a_record(log_file: Path, char: str) -> None:
    logger.info(f"before{char}{FORGED}{char}after")
    text = _read(log_file)
    assert _record_starts(text) == 1
    _assert_no_raw_controls(text)
    assert "before" in text and "after" in text


ESCAPED = [
    *range(0x00, 0x09),
    *range(0x0B, 0x20),
    *range(0x7F, 0xA0),
    0x2028,
    0x2029,
    *range(0x202A, 0x202F),
    *range(0x2066, 0x206A),
]


@pytest.mark.parametrize("code", ESCAPED, ids=lambda code: f"U+{code:04X}")
def test_every_listed_character_is_escaped(log_file: Path, code: int) -> None:
    logger.info(f"a{chr(code)}b")
    text = _read(log_file)
    width = 2 if code < 256 else 4
    marker = f"\\{'x' if code < 256 else 'u'}{code:0{width}x}"
    assert text.endswith(f" - a{marker}b\n")


@pytest.mark.parametrize("char", ["\t", " ", "~", "\u00a0", "\u00a1", "\u00ff", "\u2027", "\u202f", "\u2065", "\u206a"])
def test_other_characters_are_kept(log_file: Path, char: str) -> None:
    logger.info(f"a{char}b")
    assert _read(log_file).endswith(f" - a{char}b\n")


def test_message_linefeed_continuation_is_indented(log_file: Path) -> None:
    logger.info("first\nsecond")
    lines = _read(log_file).rstrip("\n").split("\n")
    assert lines[1] == "    second"


def test_escape_is_visible_as_text(log_file: Path) -> None:
    logger.info("a\x1b[31mb")
    assert "a\\x1b[31mb" in _read(log_file)


def test_backslash_is_doubled_so_typed_text_differs_from_an_escaped_character(log_file: Path) -> None:
    logger.info("typed \\x1b[31m real \x1b[31m path C:\\dir")
    assert _read(log_file).endswith(" - typed \\\\x1b[31m real \\x1b[31m path C:\\\\dir\n")


def test_message_with_only_a_typed_backslash_is_doubled(log_file: Path) -> None:
    logger.info("only typed \\x1b")
    assert _read(log_file).endswith(" - only typed \\\\x1b\n")


def test_backslash_in_exception_text_is_doubled(log_file: Path) -> None:
    try:
        raise ValueError("typed \\x1b real \x1b")
    except ValueError:
        logger.exception("failed")
    assert "ValueError: typed \\\\x1b real \\x1b\n" in _read(log_file)


def test_clean_message_is_unchanged(log_file: Path) -> None:
    logger.info("plain message, tab\tkept, unicode ação")
    text = _read(log_file)
    assert text.endswith(" - plain message, tab\tkept, unicode ação\n")


def test_braces_in_message_are_not_formatted(log_file: Path) -> None:
    logger.info("{} {name} {0}\n{x}")
    assert " - {} {name} {0}\n    {x}\n" in _read(log_file)


@pytest.mark.parametrize("char", ["\n", "\r", "\x0b", "\x1b", "\u2028"])
def test_exception_text_cannot_forge_a_record(log_file: Path, char: str) -> None:
    try:
        raise ValueError(f"bad{char}{FORGED}")
    except ValueError:
        logger.exception("failed")
    text = _read(log_file)
    assert _record_starts(text) == 1
    _assert_no_raw_controls(text)
    assert "ValueError: bad" in text


def test_exception_traceback_appears_once(log_file: Path) -> None:
    def inner() -> None:
        raise ValueError("boom")

    try:
        inner()
    except ValueError:
        logger.exception("failed")
    text = _read(log_file)
    assert text.count("Traceback (most recent call last)") == 1
    assert text.count("ValueError: boom") == 1
    assert "in inner" in text
    assert text.endswith("ValueError: boom\n")


def test_exception_does_not_render_local_variables(log_file: Path) -> None:
    try:
        secret = "hunter2-secret"
        raise ValueError(len(secret))
    except ValueError:
        logger.exception("failed")
    assert "hunter2-secret" not in _read(log_file)


def test_stdlib_logging_through_intercept_handler_is_escaped(log_file: Path) -> None:
    handler = logs.InterceptHandler()
    stdlib = logging.getLogger("test_logs_stdlib")
    stdlib.addHandler(handler)
    stdlib.propagate = False
    try:
        stdlib.warning("stdlib\n%s", FORGED)
    finally:
        stdlib.removeHandler(handler)
    text = _read(log_file)
    assert _record_starts(text) == 1


def test_stdlib_error_outside_an_except_block_is_logged(log_file: Path) -> None:
    handler = logs.InterceptHandler()
    stdlib = logging.getLogger("test_logs_stdlib_outside")
    stdlib.addHandler(handler)
    stdlib.propagate = False
    try:
        stdlib.exception("no active exception")
    finally:
        stdlib.removeHandler(handler)
    text = _read(log_file)
    assert _record_starts(text) == 1
    assert "no active exception" in text


def test_init_logger_escapes_before_the_file_sink_exists(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(_name: str) -> Path:
        raise OSError("no log folder")

    monkeypatch.setattr(logs, "get_new_log_path", fail)
    logs.init_logger("test")
    try:
        logger.info(f"a\n{FORGED}")
        logger.complete()
    finally:
        logger.remove()
        logger.configure(patcher=lambda _record: None)
    err = capsys.readouterr().err
    assert _record_starts(err) == 1


def _log_local_variable_error() -> None:
    try:
        secret = "hunter2-secret"
        raise ValueError(len(secret))
    except ValueError:
        logger.exception("failed")
        logger.complete()


def test_diagnose_is_off_on_every_sink_by_default(
    log_file: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("BLUEOS_LOG_DIAGNOSE", raising=False)
    logger.remove()
    logs.init_logger("test")
    _log_local_variable_error()
    assert "hunter2-secret" not in capsys.readouterr().err
    assert "hunter2-secret" not in _read(log_file)


def test_diagnose_switch_turns_it_on_for_stderr_only(
    log_file: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("BLUEOS_LOG_DIAGNOSE", "1")
    logger.remove()
    logs.init_logger("test")
    _log_local_variable_error()
    assert "hunter2-secret" in capsys.readouterr().err
    assert "hunter2-secret" not in _read(log_file)


def test_diagnose_switch_ignores_other_values(
    log_file: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("BLUEOS_LOG_DIAGNOSE", "0")
    logger.remove()
    logs.init_logger("test")
    _log_local_variable_error()
    assert "hunter2-secret" not in capsys.readouterr().err
    assert "hunter2-secret" not in _read(log_file)


SGR = re.compile(r"\x1b\[[0-9;]*m")


@pytest.fixture(name="color_sink")
def fixture_color_sink() -> Iterator["io.StringIO"]:
    sink = io.StringIO()
    logger.remove()
    logger.configure(patcher=logs.sanitize_record)
    logger.add(sink, format=logs.ISO8601_LOG_FORMAT, colorize=True, enqueue=True, diagnose=False)
    yield sink
    logger.remove()
    logger.configure(patcher=lambda _record: None)


def _colored(sink: "io.StringIO") -> str:
    logger.complete()
    return sink.getvalue()


def test_colorized_sink_keeps_level_and_traceback_colors(color_sink: "io.StringIO") -> None:
    logger.info("hello")
    try:
        raise ValueError("boom")
    except ValueError:
        logger.exception("failed")
    text = _colored(color_sink)
    info, error = text.split("\n", 1)
    assert "\x1b[1mINFO    \x1b[0m" in info
    assert "\x1b[31m\x1b[1mERROR   \x1b[0m" in error
    assert "\x1b[33m\x1b[1mTraceback (most recent call last):\x1b[0m" in error
    assert "\x1b[31m\x1b[1mValueError\x1b[0m" in error
    assert "boom" in error


@pytest.mark.parametrize("char", ["\n", "\r", "\x0b", "\x1b", "\x9b", "\u2028", "\u202e"])
def test_colorized_sink_only_has_loguru_color_codes(color_sink: "io.StringIO", char: str) -> None:
    logger.info(f"msg{char}{FORGED}")
    try:
        try:
            raise KeyError(f"inner{char}{FORGED}")
        except KeyError as inner:
            raise ValueError(f"outer{char}{FORGED}") from inner
    except ValueError:
        logger.exception(f"failed{char}{FORGED}")
    text = _colored(color_sink)
    plain = SGR.sub("", text)
    assert _record_starts(plain) == 2
    _assert_no_raw_controls(plain)
    assert "ValueError" in plain and "KeyError" in plain
    assert plain.count("Traceback (most recent call last):") == 2
    assert "The above exception was the direct cause of the following exception" in plain


def test_exception_context_notes_and_broken_str_are_escaped(color_sink: "io.StringIO") -> None:
    class Broken(Exception):
        def __str__(self) -> str:
            raise RuntimeError("no str")

    try:
        try:
            raise ValueError("first\x1b[2J")
        except ValueError:
            error = Broken()
            error.__notes__ = ["note\n" + FORGED]  # type: ignore[attr-defined]
            raise error  # pylint: disable=raise-missing-from
    except Broken:
        logger.exception("failed")
    plain = SGR.sub("", _colored(color_sink))
    assert _record_starts(plain) == 1
    _assert_no_raw_controls(plain)
    assert "first\\x1b[2J" in plain
    assert "During handling of the above exception" in plain
    assert "<unprintable Broken object>" in plain


def test_exception_is_not_modified_by_the_logger(color_sink: "io.StringIO") -> None:
    error = ValueError("a\nb")
    try:
        raise error
    except ValueError:
        logger.exception("failed")
    _colored(color_sink)
    assert str(error) == "a\nb"
    assert error.args == ("a\nb",)


def test_first_line_of_a_note_cannot_forge_a_record(color_sink: "io.StringIO") -> None:
    error = ValueError("x")
    error.__notes__ = [FORGED, "a\n" + FORGED]  # type: ignore[attr-defined]
    try:
        raise error
    except ValueError:
        logger.exception("failed")
    plain = SGR.sub("", _colored(color_sink))
    assert _record_starts(plain) == 1
    assert f"\n    {FORGED}\n" in plain


def test_long_exception_chain_is_still_logged(color_sink: "io.StringIO") -> None:
    error: BaseException = ValueError("link 0")
    for number in range(1, 1500):
        newer = ValueError(f"link {number}")
        newer.__context__ = error
        error = newer
    try:
        raise error
    except ValueError:
        logger.exception("failed")
    plain = SGR.sub("", _colored(color_sink))
    assert _record_starts(plain) == 1
    assert "ValueError: link 1499" in plain


def _log_context_chain(links: int, sink: "io.StringIO") -> str:
    error: BaseException = ValueError("link 0")
    for number in range(1, links):
        newer = ValueError(f"link {number}")
        newer.__context__ = error
        error = newer
    try:
        raise error
    except ValueError:
        logger.exception("failed")
    return SGR.sub("", _colored(sink))


def test_chain_cut_at_the_limit_says_so(color_sink: "io.StringIO") -> None:
    plain = _log_context_chain(logs.MAX_CHAIN + 1, color_sink)
    assert "\n    (exception chain truncated)\n" in plain
    assert _record_starts(plain) == 1


def test_chain_of_exactly_the_limit_is_not_marked(color_sink: "io.StringIO") -> None:
    plain = _log_context_chain(logs.MAX_CHAIN, color_sink)
    assert "truncated" not in plain
    assert "ValueError: link 0\n" in plain


def test_same_exception_type_reuses_the_escaped_class(color_sink: "io.StringIO") -> None:
    for _ in range(2):
        try:
            raise ValueError("again")
        except ValueError:
            logger.exception("failed")
    assert logs._escaped_type(ValueError) is logs._escaped_type(ValueError)  # pylint: disable=protected-access
    assert logs._escaped_type.cache_info().maxsize == 128  # pylint: disable=protected-access
    assert SGR.sub("", _colored(color_sink)).count("ValueError: again") == 2


def test_locally_defined_exception_class_is_logged(color_sink: "io.StringIO") -> None:
    class LocalError(Exception):
        pass

    try:
        raise LocalError("local boom")
    except LocalError:
        logger.exception("failed")
    assert "LocalError: local boom" in SGR.sub("", _colored(color_sink))


def test_cause_is_kept_after_a_long_context_chain(color_sink: "io.StringIO") -> None:
    cause = KeyError("the cause")
    error: BaseException = ValueError("link 0")
    for number in range(1, 200):
        newer = ValueError(f"link {number}")
        newer.__context__ = error
        error = newer
    try:
        raise ValueError("top") from cause
    except ValueError as top:
        top.__context__ = error
        logger.exception("failed")
    plain = SGR.sub("", _colored(color_sink))
    assert "KeyError: 'the cause'" in plain


def test_unprinted_contexts_do_not_use_the_chain_budget(color_sink: "io.StringIO") -> None:
    error: BaseException = ValueError("link 0")
    for number in range(1, 60):
        newer = ValueError(f"link {number}")
        unused: BaseException = KeyError("unused")
        for _ in range(3):
            older = KeyError("unused")
            older.__context__ = unused
            unused = older
        newer.__context__ = unused
        newer.__cause__ = error
        error = newer
    try:
        raise error
    except ValueError:
        logger.exception("failed")
    plain = SGR.sub("", _colored(color_sink))
    assert "ValueError: link 0\n" in plain
    assert "unused" not in plain


def test_raise_from_none_hides_the_context(color_sink: "io.StringIO") -> None:
    try:
        try:
            raise KeyError("hidden")
        except KeyError:
            raise ValueError("shown") from None
    except ValueError:
        logger.exception("failed")
    plain = SGR.sub("", _colored(color_sink))
    assert "ValueError: shown" in plain
    assert "hidden" not in plain
    assert "During handling" not in plain
