import json
import logging
import random
import re
import time
from pathlib import Path
from typing import Any, Iterator, List

import pytest
from fastapi import HTTPException
from loguru import logger

from .. import logs
from ..logs import ISO8601_LOG_FORMAT

BIG_LOCAL_MARKER = "BIG-LOCAL-VALUE"


def test_logged_exception_has_no_variable_values(records: List[Any]) -> None:
    payload = BIG_LOCAL_MARKER * 1000
    try:
        raise RuntimeError(len(payload))
    except RuntimeError:
        logger.exception("failed")

    assert BIG_LOCAL_MARKER not in "\n".join(records)


def test_logged_exception_is_text_in_the_message(records: List[Any]) -> None:
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        logger.exception("failed")

    assert records[0].record["exception"] is None
    assert records[0].startswith("failed\n")
    assert "RuntimeError: boom" in records[0]
    assert "test_logged_exception_is_text_in_the_message" in records[0]


def test_logged_exception_keeps_the_chain(records: List[Any]) -> None:
    try:
        try:
            raise RuntimeError("inner")
        except RuntimeError as inner:
            raise ValueError("outer") from inner
    except ValueError:
        logger.exception("failed")

    assert "RuntimeError: inner" in records[0]
    assert "ValueError: outer" in records[0]


def test_record_without_exception_is_unchanged(records: List[Any]) -> None:
    logger.error("plain {}", "message")

    assert [record.strip() for record in records] == ["plain message"]


@pytest.mark.usefixtures("text_exceptions")
def test_http_exception_500_reaches_enqueued_sink() -> None:
    received: List[str] = []
    handler_id = logger.add(lambda message: received.append(str(message)), format=ISO8601_LOG_FORMAT, enqueue=True)
    try:
        try:
            raise HTTPException(status_code=500, detail="http boom")
        except HTTPException:
            logger.exception("failed")
        logger.complete()
    finally:
        logger.remove(handler_id)

    assert any("failed" in line and "http boom" in line for line in received)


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
    0x061C,
    0x200E,
    0x200F,
    0x2028,
    0x2029,
    *range(0x202A, 0x202F),
    *range(0x2066, 0x206A),
]


@pytest.mark.parametrize("code", ESCAPED, ids=lambda code: f"U+{code:04X}")
def test_every_listed_character_is_escaped(log_file: Path, code: int) -> None:
    logger.info(f"a{chr(code)}b")
    text = _read(log_file)
    marker = f"\\x{code:02x}" if code < 256 else f"\\u{{{code:04x}}}"
    assert text.endswith(f" - a{marker}b\n")


@pytest.mark.parametrize(
    "char", ["\t", " ", "~", "\u00a0", "\u00a1", "\u00ff", "\u200d", "\u2027", "\u202f", "\u2065", "\u206a"]
)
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


def test_backslash_before_a_marker_is_doubled_so_typed_text_differs_from_an_escaped_character(log_file: Path) -> None:
    logger.info("typed \\x1b[31m real \x1b[31m path C:\\dir")
    assert _read(log_file).endswith(" - typed \\\\x1b[31m real \\x1b[31m path C:\\dir\n")


def test_backslash_before_a_real_control_character_is_doubled(log_file: Path) -> None:
    logger.info("typed \\\x1b[31m")
    assert _read(log_file).endswith(" - typed \\\\\\x1b[31m\n")


def test_json_text_is_unchanged(log_file: Path) -> None:
    logger.info(json.dumps({"a": 'say "hi"', "b": "ação"}))
    assert _read(log_file).endswith(' - {"a": "say \\"hi\\"", "b": "a\\u00e7\\u00e3o"}\n')


def test_message_with_only_a_typed_backslash_is_doubled(log_file: Path) -> None:
    logger.info("only typed \\x1b")
    assert _read(log_file).endswith(" - only typed \\\\x1b\n")


def test_backslash_in_exception_text_is_doubled(log_file: Path) -> None:
    try:
        raise ValueError("typed \\x1b real \x1b")
    except ValueError:
        logger.exception("failed")
    assert "ValueError: typed \\\\x1b real \\x1b\n" in _read(log_file)


ALPHABET = [
    "\\", "\\", "\\", "x", "u", "{", "}", "0", "1", "b", "f", "g", "\x1b", "[", "\n", "\r", "\x00", "\x7f", "\x85",
    "\x9b", "\u061c", "\u200e", "\u200f", "\u2028", "\u2029", "\u202e", "\u2066", "\u00e7", "\u4e2d", "a", " ", "\t",
]  # fmt: skip
_TOKEN = re.compile(r"(\\+)(x[0-9a-f]{2}|u\{[0-9a-f]{4}\}|u\{)?")


def _decode(text: str) -> str:
    """Inverse of the escape: an odd run before a marker is one escaped character, the rest is doubled."""

    def replace(match: "re.Match[str]") -> str:
        run, token = len(match.group(1)), match.group(2)
        if token is None:
            return match.group(1)
        if run % 2 == 0:
            return "\\" * (run // 2) + token
        char = chr(int(token[1:], 16)) if token[0] == "x" else chr(int(token[2:-1], 16))
        return "\\" * (run // 2) + char

    return _TOKEN.sub(replace, text.replace("\n    ", "\n"))


def test_escape_can_be_undone_so_two_different_texts_never_log_the_same() -> None:
    rng = random.Random(4313)
    for _ in range(20000):
        text = "".join(rng.choices(ALPHABET, k=rng.randint(0, 14)))
        escaped = logs._escape_text(text)
        assert _decode(escaped) == text, (text, escaped)
        assert [c for c in escaped if not c.isprintable() and c not in "\n\t"] == []


def test_long_backslash_run_without_a_marker_is_escaped_in_linear_time() -> None:
    text = "\\" * 30000 + "a"
    start = time.perf_counter()
    assert logs._escape_text(text) == text
    assert time.perf_counter() - start < 0.5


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
