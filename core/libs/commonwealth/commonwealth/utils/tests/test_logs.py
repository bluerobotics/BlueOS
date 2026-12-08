from typing import Any, List

import pytest
from fastapi import HTTPException
from loguru import logger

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
