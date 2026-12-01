"""Runs each job in its own task, so it outlives the request that started it; only the job decides when it's done."""

import asyncio
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, assert_never

from commonwealth.jobs.bus import Bus
from commonwealth.jobs.job import (
    Deadline,
    Done,
    Effect,
    IoFailed,
    IoRequest,
    Job,
    JobKind,
    JobRef,
    PerformIo,
    Publish,
    Refused,
    TimedOut,
)
from loguru import logger
from pydantic import BaseModel


class RunningJob(BaseModel):
    job_id: str
    job: str


class UnknownJob(Exception):
    pass


@dataclass
class ActiveJob:
    job: str
    kind: JobKind
    instance: Job
    inbox: asyncio.Queue[Any] = field(default_factory=asyncio.Queue)
    task: Optional[asyncio.Task[None]] = None
    deadline: Optional[float] = None  # event loop time


class Kernel:
    def __init__(self, bus: Bus, kinds: Dict[str, JobKind]) -> None:
        self.bus = bus
        self.kinds = kinds
        self.active: Dict[str, ActiveJob] = {}
        self.published: Dict[str, Any] = {}
        self.publish_jobs()
        # A subscriber or GET gets null instead of nothing before the first job of each kind
        for kind in kinds.values():
            for name in kind.topics:
                self.publish(name, None)

    async def submit(self, name: str, command: Any) -> JobRef:
        kind = self.kinds[name]
        if kind.limit is not None:
            if kind.limit.locked():
                raise Refused("busy: another job that can't run alongside this one is running")
            await kind.limit.acquire()

        try:
            if kind.precondition is not None:
                command = await kind.precondition(command)
            job_id = uuid.uuid4().hex
            active = ActiveJob(name, kind, kind.create(job_id, command))
        except BaseException:
            if kind.limit is not None:
                kind.limit.release()
            raise

        self.active[job_id] = active
        active.task = asyncio.create_task(self.run_job(job_id, active))
        self.publish_jobs()
        return JobRef(job_id=job_id)

    def signal(self, signal: JobRef) -> JobRef:
        active = self.active.get(signal.job_id)
        if active is None:
            raise UnknownJob(f"no job {signal.job_id}")

        active.inbox.put_nowait(signal)
        return JobRef(job_id=signal.job_id)

    async def stop(self) -> None:
        tasks = [active.task for active in self.active.values() if active.task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def run_job(self, job_id: str, active: ActiveJob) -> None:
        kind, job = active.kind, active.instance
        deliver = active.inbox.put_nowait
        done = False
        try:
            async with kind.open_io(deliver) as perform:
                done = await self.apply(job_id, active, perform, job.start())
                while not done:
                    done = await self.apply(job_id, active, perform, job.handle(await self.next_event(active)))

            logger.info(f"Job {active.job} {job_id} finished")
        except asyncio.CancelledError:
            logger.info(f"Job {active.job} {job_id} cancelled")
        except Exception as error:
            logger.exception(f"Job {active.job} {job_id} failed: {error}")
            # After Done (e.g. the IO scope failing to close) the job's final state already stands
            if not done:
                self.fail(job_id, active, str(error))
        finally:
            if kind.limit is not None:
                kind.limit.release()
            self.active.pop(job_id, None)
            self.publish_jobs()

    @staticmethod
    async def next_event(active: ActiveJob) -> Any:
        try:
            async with asyncio.timeout_at(active.deadline):
                return await active.inbox.get()
        except TimeoutError:
            active.deadline = None
            return TimedOut()

    # An IO answer's effects queue behind the ones the job already returned
    async def apply(self, job_id: str, active: ActiveJob, perform: PerformIo, effects: Iterable[Effect]) -> bool:
        pending = deque(effects)
        while pending:
            match effect := pending.popleft():
                case Done():
                    return True
                case Publish():
                    self.publish_state(active.kind, effect)
                case Deadline(seconds):
                    active.deadline = None if seconds is None else asyncio.get_running_loop().time() + seconds
                case IoRequest():
                    try:
                        answer = await perform(effect)
                    except Exception as error:
                        logger.error(f"Job {job_id} failed to run {effect}: {error}")
                        answer = IoFailed(effect, str(error))
                    if answer is not None:
                        pending.extend(active.instance.handle(answer))
                case _:
                    assert_never(effect)
        return False

    # The job is broken, so only its Publish effects are trusted: no more IO or deadlines
    def fail(self, job_id: str, active: ActiveJob, error: str) -> None:
        try:
            effects = list(active.instance.failed(error))
        except Exception as hook_error:
            logger.exception(f"Job {active.job} {job_id} failed to report its failure: {hook_error}")
            return

        for effect in effects:
            if isinstance(effect, Publish):
                self.publish_state(active.kind, effect)

    def publish_state(self, kind: JobKind, effect: Publish) -> None:
        name = effect.topic
        if name is None and len(kind.topics) == 1:
            name = kind.topics[0]

        if name is None or name not in kind.topics:
            logger.error(f"Dropping a Publish to {effect.topic}, not one of {kind.topics}")
            return
        self.publish(name, effect.payload.model_dump(mode="json"))

    def publish_jobs(self) -> None:
        jobs: List[Any] = [
            RunningJob(job_id=job_id, job=active.job).model_dump(mode="json") for job_id, active in self.active.items()
        ]
        self.publish("jobs", jobs)

    def publish(self, name: str, payload: Any) -> None:
        if name in self.published and self.published[name] == payload:
            return

        self.published[name] = payload
        try:
            self.bus.publish(name, payload)
        except Exception as error:
            logger.error(f"Failed to publish {name}: {error}")
