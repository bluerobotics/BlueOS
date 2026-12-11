"""Runs each job in its own task, so it outlives the request that started it; only the job decides when it's done."""

import asyncio
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, assert_never

from commonwealth.jobs.bus import Bus
from commonwealth.jobs.job import (
    CommandT,
    Deadline,
    Done,
    Effect,
    Failure,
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
    kind: str


class UnknownJob(Exception):
    pass


@dataclass
class ActiveJob:
    kind: JobKind[Any]
    job: Job
    inbox: asyncio.Queue[Any] = field(default_factory=asyncio.Queue)
    task: Optional[asyncio.Task[None]] = None
    deadline: Optional[float] = None  # event loop time


class Kernel:
    def __init__(self, bus: Bus, kinds: List[JobKind[Any]]) -> None:
        self.bus = bus
        self.kinds = kinds
        self.active: Dict[str, ActiveJob] = {}
        # Seeded so state() answers null instead of failing before the first job of each kind
        self.published: Dict[str, Any] = {
            "jobs": [],
            **{topic: None for kind in kinds for topic in kind.topics},
        }

    # Puts the seeded states on the bus, so subscribers get null instead of nothing; state() works without it
    def announce(self) -> None:
        for topic, payload in self.published.items():
            self.send(topic, payload)

    async def submit(self, kind: JobKind[CommandT], command: CommandT) -> JobRef:
        # A kind the kernel wasn't built with has no seeded topics; that's a bug in the caller, not a client error
        if kind not in self.kinds:
            raise ValueError(f"job kind {kind.name} isn't registered with this kernel")

        if kind.lock is not None:
            if kind.lock.locked():
                raise Refused("busy")
            await kind.lock.acquire()

        try:
            job_id = uuid.uuid4().hex
            active = ActiveJob(kind, await kind.create(job_id, command))
        except BaseException:
            if kind.lock is not None:
                kind.lock.release()
            raise

        self.active[job_id] = active
        active.task = asyncio.create_task(self.run_job(job_id, active))
        self.publish_jobs()
        return JobRef(job_id=job_id)

    def signal(self, message: JobRef) -> JobRef:
        active = self.active.get(message.job_id)
        if active is None:
            raise UnknownJob(f"no job {message.job_id}")

        active.inbox.put_nowait(message)
        return JobRef(job_id=message.job_id)

    # The last payload published on a topic, for clients that read it once before following the samples
    def state(self, topic: str) -> Any:
        return self.published[topic]

    async def stop(self) -> None:
        tasks = [active.task for active in self.active.values() if active.task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def run_job(self, job_id: str, active: ActiveJob) -> None:
        kind, job = active.kind, active.job
        deliver = active.inbox.put_nowait
        done = opened = False
        try:
            async with kind.open_io(deliver) as perform:
                opened = True
                done = await self.apply(job_id, active, perform, job.start())
                while not done:
                    done = await self.apply(job_id, active, perform, job.handle(await self.next_event(active)))

            logger.info(f"Job {active.kind.name} {job_id} finished")
        except asyncio.CancelledError:
            logger.info(f"Job {active.kind.name} {job_id} cancelled")
            # Clients would otherwise keep showing the job as running
            if not done:
                self.fail(job_id, active, Failure.STOPPED, "")
        except Exception as error:
            logger.exception(f"Job {active.kind.name} {job_id} failed: {error}")
            # After Done (e.g. the IO scope failing to close) the job's final state already stands
            if not done:
                # The IO's message describes the outside world; anything raised once it's open is a bug
                self.fail(job_id, active, Failure.INTERNAL_ERROR if opened else Failure.UNREACHABLE, str(error))
        finally:
            if kind.lock is not None:
                kind.lock.release()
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
                    # ConnectionError and TimeoutError are OSErrors; anything else is a bug and fails the job
                    except OSError as error:
                        logger.error(f"Job {job_id} failed to run {effect}: {error}")
                        answer = IoFailed(effect, str(error))
                    if answer is not None:
                        pending.extend(active.job.handle(answer))
                case _:
                    assert_never(effect)
        return False

    # The job can't go on, so it only gets to publish: no more IO or deadlines
    def fail(self, job_id: str, active: ActiveJob, failure: Failure, detail: str) -> None:
        try:
            effects = list(active.job.failed(failure, detail))
        except Exception as hook_error:
            logger.exception(f"Job {active.kind.name} {job_id} failed to report its failure: {hook_error}")
            return

        for effect in effects:
            self.publish_state(active.kind, effect)

    def publish_state(self, kind: JobKind[Any], effect: Publish) -> None:
        topic = effect.topic
        if topic is None and len(kind.topics) == 1:
            topic = kind.topics[0]

        if topic is None or topic not in kind.topics:
            logger.error(f"Dropping a Publish to {effect.topic}, not one of {kind.topics}")
            return
        self.publish(topic, effect.payload.model_dump(mode="json"))

    def publish_jobs(self) -> None:
        jobs: List[Any] = [
            RunningJob(job_id=job_id, kind=active.kind.name).model_dump(mode="json")
            for job_id, active in self.active.items()
        ]
        self.publish("jobs", jobs)

    def publish(self, topic: str, payload: Any) -> None:
        if topic in self.published and self.published[topic] == payload:
            return

        self.published[topic] = payload
        self.send(topic, payload)

    def send(self, topic: str, payload: Any) -> None:
        try:
            self.bus.publish(topic, payload)
        except Exception as error:
            logger.error(f"Failed to publish {topic}: {error}")
