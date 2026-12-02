import asyncio
import json
from typing import Any, Dict, Iterator, List, MutableMapping, Tuple

import pytest
from fastapi import FastAPI, HTTPException
from loguru import logger
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..apis import GenericErrorHandlingRoute
from ..logs import ISO8601_LOG_FORMAT

BIG_LOCAL_MARKER = "BIG-LOCAL-VALUE"


async def failing_step(_payload: str) -> None:
    raise RuntimeError("boom")


async def chained_step() -> None:
    try:
        raise RuntimeError("inner")
    except RuntimeError as inner:
        raise ValueError("outer") from inner


def make_app() -> FastAPI:
    app = FastAPI()
    app.router.route_class = GenericErrorHandlingRoute

    @app.get("/big-local")
    async def big_local() -> None:
        payload = BIG_LOCAL_MARKER * (10 * 1024 * 1024 // len(BIG_LOCAL_MARKER))
        await failing_step(payload)

    @app.get("/http-error")
    async def http_500() -> None:
        raise HTTPException(status_code=500, detail="http boom")

    @app.get("/http-long-detail")
    async def http_long_detail() -> None:
        raise HTTPException(status_code=503, detail="first\nsecond " + "x" * 1_000_000)

    @app.get("/needs-number")
    async def needs_number(number: int) -> int:
        return number

    @app.get("/starlette-400")
    async def starlette_400() -> None:
        # Starlette raises this class itself, for example for a malformed multipart body.
        raise StarletteHTTPException(status_code=400, detail="bad body")

    @app.get("/starlette-503")
    async def starlette_503() -> None:
        raise StarletteHTTPException(status_code=503, detail="busy")

    @app.get("/http-missing")
    async def http_404() -> None:
        raise HTTPException(status_code=404, detail="not here")

    @app.get("/unhandled")
    async def unhandled() -> None:
        await failing_step("small")

    @app.get("/chained")
    async def chained() -> None:
        await chained_step()

    return app


# Hand-rolled ASGI call: httpx (TestClient) is not a workspace dependency.
def call(app: FastAPI, path: str) -> Tuple[int, Dict[str, Any]]:
    sent: List[MutableMapping[str, Any]] = []

    async def receive() -> Dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: MutableMapping[str, Any]) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": [],
        "server": ("test", 80),
        "client": ("test", 1),
        "scheme": "http",
        "http_version": "1.1",
        "root_path": "",
        "app": app,
    }
    asyncio.run(app(scope, receive, send))
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return sent[0]["status"], json.loads(body)


@pytest.fixture(name="records")
def records_fixture() -> Iterator[List[Any]]:
    records: List[Any] = []
    handler_id = logger.add(records.append, format="{message}", level="DEBUG")
    yield records
    logger.remove(handler_id)


def test_log_has_no_variable_values(records: List[Any]) -> None:
    status, _ = call(make_app(), "/big-local")

    assert status == 500
    text = "\n".join(records)
    assert BIG_LOCAL_MARKER not in text
    assert len(text) < 20_000


def test_log_reaches_enqueued_sink_for_http_exception_500() -> None:
    received: List[str] = []
    handler_id = logger.add(lambda message: received.append(str(message)), format=ISO8601_LOG_FORMAT, enqueue=True)
    try:
        call(make_app(), "/http-error")
        logger.complete()
    finally:
        logger.remove(handler_id)

    assert any("/http-error" in line for line in received)


def test_first_log_line_names_route_status_and_detail(records: List[Any]) -> None:
    call(make_app(), "/http-error")

    first_line = records[0].splitlines()[0]
    assert "GET /http-error" in first_line
    assert "500" in first_line
    assert "http boom" in first_line


def test_first_log_line_keeps_the_detail_short_and_on_one_line(records: List[Any]) -> None:
    call(make_app(), "/http-long-detail")

    first_line = records[0].splitlines()[0]
    assert "GET /http-long-detail" in first_line
    assert "first" in first_line
    assert len(first_line) < 500


def test_log_is_one_error_record_without_exception_object(records: List[Any]) -> None:
    call(make_app(), "/unhandled")

    assert len(records) == 1
    assert records[0].record["level"].name == "ERROR"
    assert records[0].record["exception"] is None


def test_log_keeps_the_traceback(records: List[Any]) -> None:
    call(make_app(), "/unhandled")

    assert any("RuntimeError: boom" in record and "failing_step" in record for record in records)


def test_http_exception_500_answer_is_unchanged() -> None:
    assert call(make_app(), "/http-error") == (500, {"detail": "http boom"})


def test_http_exception_404_answer_is_unchanged_and_not_logged(records: List[Any]) -> None:
    assert call(make_app(), "/http-missing") == (404, {"detail": "not here"})
    assert not records


def test_starlette_http_exception_400_keeps_its_status_and_is_not_logged(records: List[Any]) -> None:
    assert call(make_app(), "/starlette-400") == (400, {"detail": "bad body"})
    assert not records


def test_starlette_http_exception_503_keeps_its_status_and_is_logged(records: List[Any]) -> None:
    assert call(make_app(), "/starlette-503") == (503, {"detail": "busy"})
    assert "GET /starlette-503" in records[0].splitlines()[0]


def test_unhandled_error_answer_is_unchanged() -> None:
    assert call(make_app(), "/unhandled") == (500, {"detail": "boom"})


def test_request_validation_error_answers_422_and_is_not_logged(records: List[Any]) -> None:
    status, _ = call(make_app(), "/needs-number")

    assert status == 422
    assert not records


def test_log_has_the_whole_chain_of_a_chained_error(records: List[Any]) -> None:
    call(make_app(), "/chained")

    assert "ValueError: outer" in records[0]
    assert "RuntimeError: inner" in records[0]


def test_chained_error_answer_is_unchanged() -> None:
    assert call(make_app(), "/chained") == (500, {"detail": "outer inner"})
