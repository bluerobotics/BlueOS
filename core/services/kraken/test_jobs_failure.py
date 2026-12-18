# isort: skip_file
import asyncio
import sys
import time
from pathlib import Path
from typing import AsyncGenerator, Callable, Tuple, Union

import pytest

_KRAKEN_DIR = str(Path(__file__).resolve().parent)
sys.path.insert(0, _KRAKEN_DIR)

from aiohttp import web  # noqa: E402
from loguru import logger  # noqa: E402
from commonwealth.utils.apis import StackedHTTPException  # noqa: E402
from commonwealth.utils.streaming import streamer  # noqa: E402
from jobs import JobsManager  # noqa: E402
from jobs.exceptions import JobNotFound  # noqa: E402
from jobs.models import Job, JobMethod, JobStatus  # noqa: E402
from kraken import Kraken  # noqa: E402

pytestmark = pytest.mark.asyncio

real_sleep = asyncio.sleep


@pytest.fixture(autouse=True)
def clean_manager(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(JobsManager, "_jobs", [])
    monkeypatch.setattr(JobsManager, "_failed", [])
    monkeypatch.setattr("jobs.jobs.asyncio.sleep", _no_sleep)


async def _no_sleep(_: float) -> None:
    return None


def make_manager(base_host: str) -> JobsManager:
    manager = JobsManager()
    manager.set_base_host(base_host)
    return manager


async def start_server(status: int, body: Union[str, bytes]) -> Tuple[web.AppRunner, str]:
    async def handler(_: web.Request) -> web.Response:
        return web.Response(status=status, body=body.encode() if isinstance(body, str) else body)

    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore
    return runner, f"http://127.0.0.1:{port}"


async def test_failed_job_logs_reason_and_keeps_error() -> None:
    runner, host = await start_server(500, "disk exploded")
    messages = []
    sink = logger.add(lambda message: messages.append(message.record["message"]), level="WARNING")
    try:
        job = Job(id="j1", route="x", method=JobMethod.POST, body={}, retries=2)
        await make_manager(host).execute_job(job)
    finally:
        logger.remove(sink)
        await runner.cleanup()

    assert any("attempt 1/2" in m and "500" in m and "disk exploded" in m for m in messages), messages
    assert any("failed to be executed" in m and "disk exploded" in m for m in messages), messages
    assert job.status == JobStatus.FAILED
    assert job.error
    assert "disk exploded" in str(job.error)
    assert [j.id for j in JobsManager.get()] == ["j1"]
    assert JobsManager.get_by_identifier("j1").error == job.error


async def test_unreachable_target_fails_with_reason() -> None:
    job = Job(id="j2", route="x", method=JobMethod.GET, body=None, retries=1)
    await make_manager("http://127.0.0.1:1").execute_job(job)
    assert job.status == JobStatus.FAILED
    assert job.error


async def test_successful_job_is_not_kept() -> None:
    runner, host = await start_server(200, "ok")
    try:
        job = Job(id="j3", route="x", method=JobMethod.POST, body={}, retries=1)
        await make_manager(host).execute_job(job)
    finally:
        await runner.cleanup()
    assert job.status == JobStatus.PENDING
    assert job.error is None
    assert not JobsManager.get()


async def test_failed_job_can_be_deleted() -> None:
    job = Job(id="j4", route="x", method=JobMethod.GET, body=None, retries=1)
    await make_manager("http://127.0.0.1:1").execute_job(job)
    assert JobsManager.get() == [job]
    JobsManager.delete("j4")
    assert not JobsManager.get()
    assert not JobsManager._jobs


async def test_failed_job_is_replaced_by_same_id() -> None:
    old = Job(id="j5", route="x", method=JobMethod.GET, body=None, retries=1)
    await make_manager("http://127.0.0.1:1").execute_job(old)
    new = Job(id="j5", route="x", method=JobMethod.GET, body=None, retries=1)
    JobsManager.add(new)
    assert JobsManager.get() == [new]
    assert not JobsManager._failed


async def test_client_error_status_fails_the_job() -> None:
    runner, host = await start_server(404, "no such route")
    try:
        job = Job(id="j6", route="x", method=JobMethod.POST, body={}, retries=1)
        await make_manager(host).execute_job(job)
    finally:
        await runner.cleanup()
    assert job.status == JobStatus.FAILED
    assert "404" in str(job.error)
    assert "no such route" in str(job.error)
    assert JobsManager.get() == [job]


async def test_job_without_retries_fails_with_reason() -> None:
    job = Job(id="j7", route="x", method=JobMethod.GET, body=None, retries=0)
    await make_manager("http://127.0.0.1:1").execute_job(job)
    assert job.status == JobStatus.FAILED
    assert job.error == "job has no retries"
    assert JobsManager.get() == [job]


async def test_failed_default_install_job_counts_as_not_created() -> None:
    failed = Job(id="__default_install_x", route="x", method=JobMethod.POST, body={}, retries=1)
    await make_manager("http://127.0.0.1:1").execute_job(failed)
    kraken = Kraken.__new__(Kraken)
    assert not kraken.is_install_default_ext_job_created("__default_install_x")
    JobsManager.add(Job(id="__default_install_y", route="x", method=JobMethod.POST, body={}))
    assert kraken.is_install_default_ext_job_created("__default_install_y")


async def test_failed_job_keeps_status_when_body_is_not_utf8() -> None:
    runner, host = await start_server(500, b"\xff\xfe\xfa bad")
    try:
        job = Job(id="j8", route="x", method=JobMethod.POST, body={}, retries=1)
        await make_manager(host).execute_job(job)
    finally:
        await runner.cleanup()
    assert job.status == JobStatus.FAILED
    assert "HTTP 500" in str(job.error)
    assert "bad" in str(job.error)


async def test_failed_job_error_has_a_size_limit() -> None:
    runner, host = await start_server(500, "x" * 5_000_000)
    try:
        job = Job(id="j9", route="x", method=JobMethod.POST, body={}, retries=1)
        await make_manager(host).execute_job(job)
    finally:
        await runner.cleanup()
    assert job.status == JobStatus.FAILED
    assert str(job.error).startswith("JobRequestFailed: HTTP 500: xxx")
    assert len(str(job.error)) < 10_000


async def test_failed_job_error_has_a_body_sent_in_several_writes() -> None:
    async def handler(request: web.Request) -> web.StreamResponse:
        response = web.StreamResponse(status=500)
        await response.prepare(request)
        for part in (b"Internal ", b"server ", b"error"):
            await response.write(part)
            await real_sleep(0.05)
        return response

    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    host = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"  # type: ignore
    try:
        job = Job(id="j14", route="x", method=JobMethod.POST, body={}, retries=1)
        await make_manager(host).execute_job(job)
    finally:
        await runner.cleanup()
    assert job.error == "JobRequestFailed: HTTP 500: Internal server error"


async def test_failed_job_expires_after_a_while(monkeypatch: pytest.MonkeyPatch) -> None:
    job = Job(id="j10", route="x", method=JobMethod.GET, body=None, retries=1)
    await make_manager("http://127.0.0.1:1").execute_job(job)
    failed_at = time.monotonic()

    monkeypatch.setattr(time, "monotonic", lambda: failed_at + 60)
    assert JobsManager.get() == [job]
    assert JobsManager.get_by_identifier("j10") is job

    monkeypatch.setattr(time, "monotonic", lambda: failed_at + 2 * 24 * 3600)
    assert not JobsManager.get()
    assert not JobsManager._failed
    with pytest.raises(JobNotFound):
        JobsManager.get_by_identifier("j10")
    with pytest.raises(JobNotFound):
        JobsManager.delete("j10")


async def test_expiry_keeps_pending_jobs_and_newer_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    old = Job(id="j11", route="x", method=JobMethod.GET, body=None, retries=1)
    await make_manager("http://127.0.0.1:1").execute_job(old)
    start = time.monotonic()
    monkeypatch.setattr(time, "monotonic", lambda: start + 2 * 24 * 3600)
    fresh = Job(id="j12", route="x", method=JobMethod.GET, body=None, retries=1)
    await make_manager("http://127.0.0.1:1").execute_job(fresh)
    pending = Job(id="j13", route="x", method=JobMethod.GET, body=None)
    JobsManager.add(pending)
    assert JobsManager._failed == [fresh]
    assert JobsManager.get() == [pending, fresh]


async def start_streaming_server(
    make_gen: Callable[[], AsyncGenerator[Union[str, bytes], None]]
) -> Tuple[web.AppRunner, str]:
    async def handler(request: web.Request) -> web.StreamResponse:
        response = web.StreamResponse(status=200)
        await response.prepare(request)
        async for line in streamer(make_gen()):
            await response.write(line.encode())
        return response

    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    return runner, f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"  # type: ignore


async def run_streamed_job(make_gen: Callable[[], AsyncGenerator[Union[str, bytes], None]], job_id: str) -> Job:
    runner, host = await start_streaming_server(make_gen)
    try:
        job = Job(id=job_id, route="x", method=JobMethod.POST, body={}, retries=1)
        await make_manager(host).execute_job(job)
    finally:
        await runner.cleanup()
    return job


async def test_streamed_error_fragment_fails_the_job() -> None:
    async def gen() -> AsyncGenerator[Union[str, bytes], None]:
        yield "pulling layer 1"
        yield "pulling layer 2"
        raise RuntimeError("registry refused the image")

    job = await run_streamed_job(gen, "j15")
    assert job.status == JobStatus.FAILED
    assert job.error == "JobRequestFailed: HTTP 500: registry refused the image"
    assert JobsManager.get() == [job]


async def test_streamed_stacked_error_keeps_its_status() -> None:
    async def gen() -> AsyncGenerator[Union[str, bytes], None]:
        yield "ok"
        raise StackedHTTPException(409, ValueError("already installed"))

    job = await run_streamed_job(gen, "j16")
    assert job.status == JobStatus.FAILED
    assert str(job.error).startswith("JobRequestFailed: HTTP 409: ")
    assert "already installed" in str(job.error)


async def test_streamed_success_is_not_a_failed_job() -> None:
    async def gen() -> AsyncGenerator[Union[str, bytes], None]:
        for index in range(50):
            yield f"layer {index}"

    job = await run_streamed_job(gen, "j17")
    assert job.status == JobStatus.PENDING
    assert job.error is None
    assert not JobsManager.get()


async def test_streamed_error_reason_has_a_size_limit() -> None:
    async def gen() -> AsyncGenerator[Union[str, bytes], None]:
        yield "start"
        raise RuntimeError("x" * 100_000)

    job = await run_streamed_job(gen, "j18")
    assert job.status == JobStatus.FAILED
    assert str(job.error).startswith("JobRequestFailed: HTTP 500: xxx")
    assert len(str(job.error)) < 2_000
