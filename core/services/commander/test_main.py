import os
import sys
import time
import types
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncGenerator, Awaitable, Callable, Dict, List, Optional
from unittest import mock
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from fastapi import HTTPException, Response
from fastapi.dependencies.utils import get_dependant, request_params_to_args
from fastapi.responses import StreamingResponse
from fastapi.routing import APIRoute

COMMANDER_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(COMMANDER_DIR))
# commonwealth and filebrowser are not installed in the root Poetry test env, but their dependencies are,
# so the real ones are loaded by path
sys.path.append(str(COMMANDER_DIR.parent.parent / "libs" / "commonwealth"))
sys.path.append(str(COMMANDER_DIR.parent.parent / "libs" / "filebrowser" / "src"))

from filebrowser.filebrowser import filebrowser

from log_collection import (
    AUTOPILOT,
    MIN_FLIGHT_LOG_SIZE,
    SYSTEM,
    TELEMETRY,
    LogCollector,
    LogEntry,
)


def module(name: str, **attributes: Any) -> types.ModuleType:
    stub = types.ModuleType(name)
    stub.__dict__.update(attributes)
    return stub


# The root Poetry test env has no fastapi_versioning or uvicorn (nor httpx for TestClient), so main.py imports are
# replaced by stand-ins and the endpoints are called directly
_STUBS = {
    "fastapi_versioning": module(
        "fastapi_versioning",
        VersionedFastAPI=lambda app, **_kwargs: app,
        version=lambda *_args, **_kwargs: lambda function: function,
    ),
    "uvicorn": module("uvicorn", run=mock.MagicMock()),
}
_saved = {name: sys.modules.pop(name, None) for name in ("main", *_STUBS)}
sys.modules.update(_STUBS)

# Importing main sets up the service logger, which writes under /var/logs/blueos
with mock.patch("commonwealth.utils.logs.init_logger"):
    import main

# Restore after import so other collected tests still see the real modules (pytest-xdist)
for module_name, saved_module in _saved.items():
    if saved_module is not None:
        sys.modules[module_name] = saved_module
    else:
        sys.modules.pop(module_name, None)

DAY = 24 * 60 * 60
DATA = b"x" * (MIN_FLIGHT_LOG_SIZE + 1)
DOWNLOAD_ENDPOINTS = [main.download_logs, main.check_logs_download]


def write(path: Path, content: bytes = DATA, age: float = 0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    mtime = time.time() - age
    os.utime(path, (mtime, mtime))
    return path


def select(categories: str, since: Optional[float] = None, max_age: Optional[float] = None) -> main.LogSelection:
    return main.log_selection(categories, since, max_age)


def query_errors(params: Dict[str, str]) -> List[Any]:
    # Validates the query the way FastAPI does before calling log_selection, including its Query constraints
    dependant = get_dependant(path="", call=main.log_selection)
    return request_params_to_args(dependant.query_params, params)[1]


async def body(response: Response) -> bytes:
    assert isinstance(response, StreamingResponse)
    content = b""
    async for chunk in response.body_iterator:
        assert isinstance(chunk, bytes)
        content += chunk
    assert response.background is not None
    await response.background()
    return content


class FakeDownload:
    def __init__(self, content: bytes) -> None:
        self.content = content
        self.closed = 0

    async def body(self) -> AsyncGenerator[bytes, None]:
        yield self.content

    async def close(self) -> None:
        self.closed += 1


@dataclass
class Upstream:
    download: FakeDownload
    urls: List[str] = field(default_factory=list)
    error: Optional[Exception] = None

    def zipped_paths(self) -> List[str]:
        (url,) = self.urls
        return [unquote(name) for name in parse_qs(urlsplit(url).query)["files"][0].split(",")]


@pytest.fixture(name="collector", autouse=True)
def fixture_collector(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> LogCollector:
    shortcuts = tmp_path / "shortcuts"
    collector = LogCollector(
        autopilot_dir=shortcuts / "ardupilot_logs" / "firmware" / "logs",
        mavlink_dir=shortcuts / "ardupilot_logs" / "logs",
        system_dir=tmp_path / "var" / "logs" / "blueos",
        shortcuts_root=shortcuts,
    )
    monkeypatch.setattr(main, "log_collector", collector)
    return collector


@pytest.fixture(name="prepare_calls", autouse=True)
def fixture_prepare_calls(monkeypatch: pytest.MonkeyPatch) -> List[None]:
    calls: List[None] = []

    async def prepare_system_logs() -> None:
        calls.append(None)

    monkeypatch.setattr(main, "prepare_system_logs", prepare_system_logs)
    return calls


@pytest.fixture(name="upstream", autouse=True)
def fixture_upstream(monkeypatch: pytest.MonkeyPatch) -> Upstream:
    upstream = Upstream(download=FakeDownload(b"zip bytes"))

    async def update_filebrowser_token() -> None:
        pass

    async def open_download(url: str, _description: str) -> FakeDownload:
        upstream.urls.append(url)
        if upstream.error is not None:
            raise upstream.error
        return upstream.download

    monkeypatch.setattr(filebrowser, "update_filebrowser_token", update_filebrowser_token)
    monkeypatch.setattr(filebrowser, "open_download", open_download)
    return upstream


def autopilot_dir(collector: LogCollector) -> Path:
    return collector.categories[AUTOPILOT].directory


@pytest.mark.asyncio
async def test_summary_counts_range_and_all_time(collector: LogCollector) -> None:
    write(autopilot_dir(collector) / "00000001.BIN", b"x" * 200, age=10 * DAY)
    newest = write(autopilot_dir(collector) / "00000002.BIN", b"x" * 300, age=60)

    summary = await main.logs_summary(select("autopilot,telemetry", max_age=DAY))

    assert summary[AUTOPILOT] == {
        "files": 1,
        "bytes": 300,
        "total_files": 2,
        "total_bytes": 500,
        "newest": pytest.approx(newest.stat().st_mtime),
    }
    assert summary[TELEMETRY] == {"files": 0, "bytes": 0, "total_files": 0, "total_bytes": 0, "newest": None}


@pytest.mark.asyncio
async def test_max_age_is_resolved_on_the_server_clock(collector: LogCollector) -> None:
    write(autopilot_dir(collector) / "00000001.BIN", age=2 * DAY)

    async def files(**params: float) -> int:
        summary = await main.logs_summary(select("autopilot", **params))
        return int(summary[AUTOPILOT]["files"])

    assert await files(max_age=DAY) == 0
    assert await files(max_age=3 * DAY) == 1
    assert await files(since=time.time() - DAY) == 0
    assert await files(since=time.time() - 3 * DAY) == 1


@pytest.mark.parametrize("path", ["/logs/summary", "/logs/download", "/logs/download/check"])
def test_log_endpoints_validate_the_selection(path: str) -> None:
    routes = {route.path: route for route in main.app.routes if isinstance(route, APIRoute)}

    assert [dependency.call for dependency in routes[path].dependant.dependencies] == [main.log_selection]


def test_since_and_max_age_together_are_rejected() -> None:
    with pytest.raises(HTTPException) as error:
        select("autopilot", since=0, max_age=DAY)

    assert error.value.status_code == 422
    assert "not both" in error.value.detail


@pytest.mark.parametrize("categories", ["autopilot,bogus", " , "])
def test_unknown_categories_are_rejected(categories: str) -> None:
    with pytest.raises(HTTPException) as error:
        select(categories)

    assert error.value.status_code == 422


def test_missing_categories_are_rejected() -> None:
    assert query_errors({})
    assert not query_errors({"categories": "autopilot"})


@pytest.mark.parametrize(
    "params",
    [
        {"since": "inf"},
        {"since": "nan"},
        {"since": "1e20"},
        {"since": "-1"},
        {"max_age": "inf"},
        {"max_age": "nan"},
        {"max_age": "1e20"},
        {"max_age": "-1"},
    ],
)
def test_invalid_times_are_rejected(params: Dict[str, str]) -> None:
    assert query_errors({"categories": "autopilot", **params})


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint", DOWNLOAD_ENDPOINTS)
async def test_no_files_is_not_found(
    collector: LogCollector, endpoint: Callable[[main.LogSelection], Awaitable[Any]]
) -> None:
    write(autopilot_dir(collector) / "00000001.BIN", age=2 * DAY)

    with pytest.raises(HTTPException) as error:
        await endpoint(select("autopilot", max_age=DAY))

    assert error.value.status_code == 404
    assert "No log files found for autopilot modified since" in error.value.detail


@pytest.mark.asyncio
async def test_single_file_is_sent_as_is(collector: LogCollector, upstream: Upstream) -> None:
    content = b"y" * 1000
    write(autopilot_dir(collector) / "flight 1,2.BIN", content)

    response = await main.download_logs(select("autopilot"))

    assert response.status_code == 200
    assert await body(response) == content
    assert response.headers["content-length"] == str(len(content))
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["x-accel-buffering"] == "no"
    assert response.headers["content-disposition"] == "attachment; filename*=utf-8''flight%201%2C2.BIN"
    assert not upstream.urls


@pytest.mark.asyncio
async def test_plain_single_file_name_is_quoted(collector: LogCollector) -> None:
    write(autopilot_dir(collector) / "00000001.BIN")

    response = await main.download_logs(select("autopilot"))
    await body(response)

    assert response.headers["content-disposition"] == 'attachment; filename="00000001.BIN"'


@pytest.mark.asyncio
async def test_growing_single_file_is_sent_at_its_collected_size(collector: LogCollector) -> None:
    path = write(autopilot_dir(collector) / "00000001.BIN")

    response = await main.download_logs(select("autopilot"))
    with path.open("ab") as file:
        file.write(b"still logging")

    assert response.headers["content-length"] == str(len(DATA))
    assert await body(response) == DATA


@pytest.mark.asyncio
async def test_single_file_deleted_before_sending_is_not_found(
    collector: LogCollector, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write(autopilot_dir(collector) / "00000001.BIN")
    collect = collector.collect

    def collect_then_delete(*args: Any) -> List[LogEntry]:
        entries = collect(*args)
        path.unlink()
        return entries

    monkeypatch.setattr(collector, "collect", collect_then_delete)

    with pytest.raises(HTTPException) as error:
        await main.download_logs(select("autopilot"))

    assert error.value.status_code == 404
    assert "00000001.BIN no longer exists" in error.value.detail


@pytest.mark.asyncio
async def test_multiple_files_are_streamed_as_a_zip(collector: LogCollector, upstream: Upstream) -> None:
    write(autopilot_dir(collector) / "00000001.BIN")
    write(collector.categories[TELEMETRY].directory / "a,b.tlog")

    response = await main.download_logs(select("autopilot,telemetry"))

    assert response.status_code == 200
    assert await body(response) == b"zip bytes"
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["x-accel-buffering"] == "no"
    assert response.headers["content-disposition"].startswith('attachment; filename="blueos-logs-')
    assert upstream.zipped_paths() == ["ardupilot_logs/firmware/logs/00000001.BIN", "ardupilot_logs/logs/a,b.tlog"]
    assert upstream.download.closed


@pytest.mark.asyncio
async def test_upstream_errors_are_bad_gateway(collector: LogCollector, upstream: Upstream) -> None:
    write(autopilot_dir(collector) / "00000001.BIN")
    write(autopilot_dir(collector) / "00000002.BIN")
    upstream.error = RuntimeError("Could not download 2 files: HTTP 431 Request Header Fields Too Large")

    with pytest.raises(HTTPException) as error:
        await main.download_logs(select("autopilot"))

    assert error.value.status_code == 502
    assert "HTTP 431" in error.value.detail


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint", DOWNLOAD_ENDPOINTS)
async def test_too_many_files_is_rejected_before_filebrowser(
    collector: LogCollector,
    upstream: Upstream,
    monkeypatch: pytest.MonkeyPatch,
    endpoint: Callable[[main.LogSelection], Awaitable[Any]],
) -> None:
    for index in range(3):
        write(autopilot_dir(collector) / f"0000000{index}.BIN")
    monkeypatch.setattr(main, "MAX_FILEBROWSER_URL_LENGTH", 100)

    with pytest.raises(HTTPException) as error:
        await endpoint(select("autopilot"))

    assert error.value.status_code == 413
    assert error.value.detail.startswith("Too many files (3) for one download")
    assert not upstream.urls


@pytest.mark.asyncio
async def test_check_reports_the_selection(collector: LogCollector, upstream: Upstream) -> None:
    write(autopilot_dir(collector) / "00000001.BIN", b"x" * 200)
    write(autopilot_dir(collector) / "00000002.BIN", b"x" * 300)

    assert await main.check_logs_download(select("autopilot")) == {"files": 2, "bytes": 500}
    assert not upstream.urls


@pytest.mark.asyncio
async def test_check_accepts_empty_system_logs(prepare_calls: List[None]) -> None:
    assert await main.check_logs_download(select("system")) == {"files": 0, "bytes": 0}
    assert not prepare_calls


@pytest.mark.asyncio
async def test_system_diagnostics_are_only_prepared_for_system_logs(
    collector: LogCollector, prepare_calls: List[None]
) -> None:
    write(autopilot_dir(collector) / "00000001.BIN")
    write(collector.categories[SYSTEM].directory / "commander" / "usage.log")

    await body(await main.download_logs(select("autopilot")))
    assert not prepare_calls

    await body(await main.download_logs(select("autopilot,system")))
    assert len(prepare_calls) == 1


@pytest.mark.asyncio
async def test_system_logs_folder_download(prepare_calls: List[None], upstream: Upstream) -> None:
    response = await main.download_system_logs()

    assert response.status_code == 200
    assert await body(response) == b"zip bytes"
    assert response.headers["x-accel-buffering"] == "no"
    assert upstream.urls == [filebrowser.folder_zip_relative_url(f"system_root{main.LOG_FOLDER_PATH}")]
    assert len(prepare_calls) == 1
    assert upstream.download.closed
