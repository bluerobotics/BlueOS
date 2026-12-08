import asyncio
import json
from typing import Any, Dict, List, MutableMapping, Tuple

import pytest
from fastapi import FastAPI, HTTPException
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..apis import GenericErrorHandlingRoute


async def chained_step() -> None:
    try:
        raise RuntimeError("inner")
    except RuntimeError as inner:
        raise ValueError("outer") from inner


def make_app() -> FastAPI:
    app = FastAPI()
    app.router.route_class = GenericErrorHandlingRoute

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
        raise RuntimeError("boom")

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


def test_first_log_line_names_route_status_and_detail(records: List[Any]) -> None:
    call(make_app(), "/http-error")

    first_line = records[0].splitlines()[0]
    assert "GET /http-error" in first_line
    assert "500" in first_line
    assert "http boom" in first_line
    assert "HTTPException" in records[0]


def test_first_log_line_keeps_the_detail_short_and_on_one_line(records: List[Any]) -> None:
    call(make_app(), "/http-long-detail")

    first_line = records[0].splitlines()[0]
    assert "GET /http-long-detail" in first_line
    assert "first" in first_line
    assert len(first_line) < 500


def test_unhandled_error_writes_one_error_record(records: List[Any]) -> None:
    call(make_app(), "/unhandled")

    assert len(records) == 1
    assert records[0].record["level"].name == "ERROR"
    assert "RuntimeError: boom" in records[0]


def test_chained_error_log_has_the_whole_chain(records: List[Any]) -> None:
    call(make_app(), "/chained")

    assert "ValueError: outer" in records[0]
    assert "RuntimeError: inner" in records[0]


@pytest.mark.parametrize(
    "path,expected_status", [("/http-missing", 404), ("/starlette-400", 400), ("/needs-number", 422)]
)
def test_expected_errors_are_not_logged(records: List[Any], path: str, expected_status: int) -> None:
    status, _ = call(make_app(), path)

    assert status == expected_status
    assert not records


def test_starlette_http_exception_503_is_logged(records: List[Any]) -> None:
    call(make_app(), "/starlette-503")

    assert "GET /starlette-503" in records[0].splitlines()[0]


@pytest.mark.parametrize(
    "path,expected_status,expected_body",
    [
        ("/http-error", 500, {"detail": "http boom"}),
        ("/http-missing", 404, {"detail": "not here"}),
        ("/starlette-400", 400, {"detail": "bad body"}),
        ("/starlette-503", 503, {"detail": "busy"}),
        ("/unhandled", 500, {"detail": "boom"}),
        ("/chained", 500, {"detail": "outer inner"}),
    ],
)
def test_answers_keep_status_and_detail(path: str, expected_status: int, expected_body: Dict[str, Any]) -> None:
    assert call(make_app(), path) == (expected_status, expected_body)
