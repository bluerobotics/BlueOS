from io import StringIO
from pathlib import Path

from loguru import logger

from bootstrap.logs import sanitize_record


def test_sanitize_record_escapes_controls_and_indents_continuation_lines() -> None:
    sink = StringIO()
    logger.remove()
    logger.configure(patcher=sanitize_record)
    logger.add(sink, format="{message}", diagnose=False)
    try:
        logger.info("a\x1b[31m\u2028\nforged")
        try:
            raise ValueError("bad\nforged")
        except ValueError:
            logger.exception("failed")
    finally:
        logger.remove()
        logger.configure(patcher=lambda _record: None)
    output = sink.getvalue()
    assert output.startswith("a\\x1b[31m\\u2028\n    forged\nfailed\nTraceback")
    assert "\nValueError: bad\n    forged\n" in output
    assert [c for c in output if not c.isprintable() and c != "\n"] == []


def _shared_block(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    begin, end = "# --- begin shared sanitize_record ---\n", "# --- end shared sanitize_record ---\n"
    return text[text.index(begin) + len(begin) : text.index(end)]


def test_copy_matches_commonwealth() -> None:
    root = Path(__file__).resolve().parent
    shared = _shared_block(root.parent / "core/libs/commonwealth/commonwealth/utils/logs.py")
    assert shared.strip()
    assert shared == _shared_block(root / "bootstrap/logs.py")
