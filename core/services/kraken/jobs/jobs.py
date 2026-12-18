import asyncio
import time
from typing import List, Optional

import aiohttp
from commonwealth.utils.streaming import last_stream_error
from loguru import logger

from jobs.exceptions import JobNotFound, JobOperationNotAllowed, JobRequestFailed
from jobs.models import Job, JobStatus

# The error stays in memory and in every GET /jobs answer. 1 KiB holds an error message, and a Pi does not hold a page.
MAX_ERROR_BODY_BYTES = 1024
# Far longer than a client poll, short enough that failed jobs do not pile up in the RAM of a Pi.
FAILED_JOB_TTL_SECONDS = 3600


async def read_error_body(response: aiohttp.ClientResponse) -> str:
    try:
        body = await response.content.readexactly(MAX_ERROR_BODY_BYTES)
    except asyncio.IncompleteReadError as error:
        body = error.partial
    return body.decode(errors="replace")


class JobsManager:
    _jobs: List[Job] = []
    _failed: List[Job] = []
    _executing_job: Optional[Job] = None

    def __init__(self) -> None:
        self.is_running = True
        self.base_host = ""

    async def execute_job(self, job: Job) -> None:
        job_name = f"{job.method.value} - {job.route}"
        logger.info(f"Executing job {job_name}")
        last_error = "job has no retries"
        async with aiohttp.ClientSession() as session:
            for i in range(job.retries):
                try:
                    async with session.request(
                        method=job.method, url=f"{self.base_host}/{job.route}", json=job.body
                    ) as response:
                        if response.status >= 400:
                            raise JobRequestFailed(f"HTTP {response.status}: {await read_error_body(response)}")
                        if stream_error := await last_stream_error(response.content.iter_any()):
                            reason = (stream_error.error or "")[:MAX_ERROR_BODY_BYTES]
                            raise JobRequestFailed(f"HTTP {stream_error.status}: {reason}")
                        return
                except Exception as error:
                    last_error = f"{type(error).__name__}: {error}"
                    logger.warning(f"Failed job {job_name} attempt {i + 1}/{job.retries}: {last_error}")
                    await asyncio.sleep(5)
            logger.error(f"Job {job_name} failed to be executed: {last_error}")
            job.status = JobStatus.FAILED
            job.error = last_error
            job._failed_at = time.monotonic()  # pylint: disable=protected-access
            JobsManager._failed.append(job)

    async def start(self) -> None:
        while self.is_running:
            await asyncio.sleep(1)
            if self._jobs:
                JobsManager._executing_job = self._jobs.pop(0)
                try:
                    await self.execute_job(JobsManager._executing_job)
                finally:
                    JobsManager._executing_job = None

    async def stop(self) -> None:
        self.is_running = False

    def set_base_host(self, host: str) -> None:
        self.base_host = host

    @classmethod
    def _expire_failed(cls) -> None:
        now = time.monotonic()
        # pylint: disable-next=protected-access
        cls._failed = [job for job in cls._failed if now - job._failed_at < FAILED_JOB_TTL_SECONDS]

    @classmethod
    def add(cls, job: Job) -> None:
        cls._expire_failed()
        cls._failed = [failed for failed in cls._failed if failed.id != job.id]
        cls._jobs.append(job)

    @classmethod
    def get(cls) -> List[Job]:
        cls._expire_failed()
        return ([cls._executing_job] if cls._executing_job else []) + cls._jobs + cls._failed

    @classmethod
    def get_by_identifier(cls, identifier: str) -> Job:
        job = next((job for job in cls.get() if job.id == identifier), None)
        if job is None:
            raise JobNotFound(f"Job with id {identifier} not found")
        return job

    @classmethod
    def delete(cls, identifier: str) -> None:
        job = cls.get_by_identifier(identifier)
        if job is cls._executing_job:
            raise JobOperationNotAllowed(f"Job {identifier} is currently executing")
        if job in cls._failed:
            cls._failed.remove(job)
        else:
            cls._jobs.remove(job)
