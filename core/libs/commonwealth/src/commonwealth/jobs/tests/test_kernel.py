"""The kernel with a fake bus and fake IO: plain jobs that publish, ask for IO, and react to what they're given."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, AsyncIterator, Callable, List, Optional, Tuple, cast

import pytest
from commonwealth.jobs.job import (
    Deadline,
    Done,
    Effect,
    Failure,
    IoFailed,
    IoRequest,
    JobKind,
    JobRef,
    PerformIo,
    Publish,
    Refused,
    TimedOut,
)
from commonwealth.jobs.kernel import Kernel, UnknownJob
from pydantic import BaseModel

DEADLINE = 5.0


class Step(BaseModel):
    value: str


class Finish(JobRef):
    pass


@dataclass(frozen=True)
class Ping(IoRequest):
    pass


# The fake link answers it with None
@dataclass(frozen=True)
class Quiet(IoRequest):
    pass


class FakeJob:
    def __init__(self, job_id: str, command: Any) -> None:
        self.job_id = job_id
        self.command = command
        self.events: List[Any] = []

    def start(self) -> List[Effect]:
        return [Publish(Step(value="started")), Ping(), Deadline(DEADLINE)]

    def handle(self, event: Any) -> List[Effect]:
        self.events.append(event)
        if isinstance(event, (Finish, TimedOut, IoFailed)):
            return [Publish(Step(value=type(event).__name__)), Done()]
        if event == "pushed":
            return [Publish(Step(value="pushed")), Deadline(None)]
        if event == "rearm":
            return [Deadline(DEADLINE)]
        if event == "quiet":
            return [Quiet()]
        if event == "broken":
            raise RuntimeError("bug")
        if event == "stray":
            return [cast(Effect, "stray")]
        return []

    def failed(self, failure: Failure, detail: str) -> List[Publish]:
        if self.command == "broken hook":
            raise RuntimeError("worse bug")
        return [Publish(Step(value=f"failed: {failure.value}" + (f": {detail}" if detail else "")))]


async def fake_job(job_id: str, command: Any) -> FakeJob:
    return FakeJob(job_id, command)


class FakeBus:
    def __init__(self, failing: bool = False) -> None:
        self.failing = failing
        self.published: List[Tuple[str, Any]] = []

    def publish(self, topic: str, payload: Any) -> None:
        if self.failing:
            raise ConnectionError("the bus is down")
        self.published.append((topic, payload))

    def last(self, name: str) -> Any:
        return [payload for published, payload in self.published if published == name][-1]


class FakeLink:
    def __init__(
        self,
        failure: Optional[Exception] = None,
        failing_open: bool = False,
        failing_close: bool = False,
    ) -> None:
        self.failure = failure
        self.failing_open = failing_open
        self.failing_close = failing_close
        self.requests: List[IoRequest] = []
        self.deliver: Optional[Callable[[Any], None]] = None
        self.open = False

    @asynccontextmanager
    async def open_io(self, deliver: Callable[[Any], None]) -> AsyncIterator[PerformIo]:
        if self.failing_open:
            raise ConnectionError("no answer from the device")
        self.deliver, self.open = deliver, True
        try:
            yield self.perform
        finally:
            self.open = False
        if self.failing_close:
            raise ConnectionError("the link broke while closing")

    async def perform(self, request: IoRequest) -> Any:
        if self.failure is not None:
            raise self.failure
        self.requests.append(request)
        return None if isinstance(request, Quiet) else f"{request} answered"


async def settle() -> None:
    for _ in range(20):
        await asyncio.sleep(0)


class Clock:
    """Stands in for the event loop's clock, so a deadline passes when the test says instead of after real time."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        loop = asyncio.get_running_loop()
        self.now = loop.time()
        monkeypatch.setattr(loop, "time", lambda: self.now)

    # What was delivered runs at the current time before the clock jumps
    async def advance(self, seconds: float) -> None:
        await settle()
        self.now += seconds
        await settle()


class Setup:
    def __init__(self, bus: Optional[FakeBus] = None, link: Optional[FakeLink] = None) -> None:
        self.bus = bus or FakeBus()
        self.link = link or FakeLink()
        self.lock = asyncio.Lock()
        self.jobs: List[FakeJob] = []
        self.kind = JobKind(name="Run", create=self.create, open_io=self.link.open_io, topics=["step"], lock=self.lock)
        self.kernel = Kernel(self.bus, [self.kind])
        self.kernel.announce()

    async def create(self, job_id: str, command: Any) -> FakeJob:
        if command == "refuse":
            raise Refused("not this one")
        job = FakeJob(job_id, command)
        self.jobs.append(job)
        return job

    def released(self) -> bool:
        return not self.lock.locked() and not self.link.open and not self.kernel.active

    def listed(self) -> List[str]:
        return [job["job_id"] for job in self.bus.last("jobs")]


@pytest.mark.asyncio
async def test_a_job_runs_publishes_and_finishes() -> None:
    setup = Setup()
    assert setup.bus.published == [("jobs", []), ("step", None)]
    started = await setup.kernel.submit(setup.kind, "go")
    await settle()
    assert setup.bus.published[2] == ("jobs", [{"job_id": started.job_id, "kind": "Run"}])
    assert setup.bus.last("step") == setup.kernel.state("step") == {"value": "started"}
    assert setup.link.requests == [Ping()] and setup.jobs[0].events == ["Ping() answered"]
    assert setup.lock.locked() and setup.link.open

    # Only a change is published, and an IO answer of None never reaches the job
    assert setup.link.deliver is not None
    count = len(setup.bus.published)
    for event in ("pushed", "pushed", "quiet"):
        setup.link.deliver(event)
    await settle()
    assert setup.bus.published[count:] == [("step", {"value": "pushed"})]
    assert setup.link.requests[-1] == Quiet() and setup.jobs[0].events[1:] == ["pushed", "pushed", "quiet"]

    setup.kernel.signal(Finish(job_id=started.job_id))
    await settle()
    assert setup.bus.last("step") == {"value": "Finish"}
    assert setup.bus.last("jobs") == [] and setup.released()
    with pytest.raises(UnknownJob):
        setup.kernel.signal(Finish(job_id=started.job_id))


@pytest.mark.asyncio
async def test_a_refused_submit_leaves_nothing_behind() -> None:
    setup = Setup()
    stranger = JobKind(name="Run", create=setup.create, open_io=setup.link.open_io, topics=["step"], lock=setup.lock)
    with pytest.raises(ValueError, match="job kind Run isn't registered with this kernel"):
        await setup.kernel.submit(stranger, "go")
    with pytest.raises(Refused, match="not this one"):
        await setup.kernel.submit(setup.kind, "refuse")
    assert not setup.jobs and setup.released() and setup.listed() == []

    first = await setup.kernel.submit(setup.kind, "go")
    with pytest.raises(Refused, match="busy"):
        await setup.kernel.submit(setup.kind, "again")
    assert len(setup.jobs) == 1 and setup.listed() == [first.job_id]
    setup.kernel.signal(Finish(job_id=first.job_id))
    await settle()
    assert setup.released()
    second = await setup.kernel.submit(setup.kind, "again")
    assert setup.listed() == [second.job_id]
    await setup.kernel.stop()


@pytest.mark.asyncio
async def test_only_a_deadline_effect_moves_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Clock(monkeypatch)
    setup = Setup()
    started = await setup.kernel.submit(setup.kind, "go")
    await settle()
    assert setup.link.deliver is not None

    setup.link.deliver("pushed")  # disarms the deadline start set
    await clock.advance(DEADLINE * 10)
    assert setup.listed() == [started.job_id]

    setup.link.deliver("rearm")
    await clock.advance(DEADLINE - 1)
    setup.link.deliver("noise")  # returns no Deadline, so it must not postpone the one rearm set
    await clock.advance(2)
    assert setup.bus.last("step") == {"value": "TimedOut"} and setup.released()


@pytest.mark.asyncio
async def test_failing_io_and_bus_never_leak_the_lock() -> None:
    setup = Setup(bus=FakeBus(failing=True), link=FakeLink(failure=ConnectionError("the link is down")))
    await setup.kernel.submit(setup.kind, "go")
    await settle()
    event = setup.jobs[0].events[0]
    assert isinstance(event, IoFailed) and (event.request, event.error) == (Ping(), "the link is down")
    assert setup.released()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "link, command, event, last",
    [
        # The IO's own message describes the outside world
        (FakeLink(failing_open=True), "go", None, "failed: unreachable: no answer from the device"),
        # Anything but an OSError from an open IO is a bug, so it fails the job instead of reaching it
        (FakeLink(failure=ValueError("bad request")), "go", None, "failed: internal_error: bad request"),
        (FakeLink(), "go", "broken", "failed: internal_error: bug"),
        (
            FakeLink(),
            "go",
            "stray",
            "failed: internal_error: Expected code to be unreachable, but got: 'stray'",
        ),
        # A failing failed() leaves the last state it published
        (FakeLink(), "broken hook", "broken", "started"),
        # After Done, the IO failing to close doesn't overwrite the final state
        (FakeLink(failing_close=True), "go", Finish(job_id="any"), "Finish"),
    ],
)
async def test_a_failing_job_or_io_ends_with_one_final_state(
    link: FakeLink, command: str, event: Any, last: str
) -> None:
    setup = Setup(link=link)
    await setup.kernel.submit(setup.kind, command)
    await settle()
    if event is not None:
        assert setup.link.deliver is not None
        setup.link.deliver(event)
        await settle()
    assert setup.bus.last("step") == {"value": last} and setup.released()


class TopicJob(FakeJob):
    def start(self) -> List[Effect]:
        return [Publish(Step(value="a"), topic="a"), Publish(Step(value="b")), Publish(Step(value="c"), topic="c")]


@pytest.mark.asyncio
async def test_publish_goes_to_one_of_the_kinds_topics() -> None:
    async def create(job_id: str, command: Any) -> TopicJob:
        return TopicJob(job_id, command)

    bus, link = FakeBus(), FakeLink()
    kind = JobKind(name="Run", create=create, open_io=link.open_io, topics=["a", "b"])
    kernel = Kernel(bus, [kind])
    assert not bus.published and kernel.state("a") is None
    kernel.announce()
    assert bus.published == [("jobs", []), ("a", None), ("b", None)]
    await kernel.submit(kind, "go")
    await settle()
    assert [name for name, _ in bus.published if name != "jobs"] == ["a", "b", "a"]
    assert bus.last("a") == {"value": "a"} and bus.last("b") is None
    await kernel.stop()


@pytest.mark.asyncio
async def test_stop_cancels_every_job() -> None:
    bus, link = FakeBus(), FakeLink()
    kind = JobKind(name="Run", create=fake_job, open_io=link.open_io, topics=["step"])
    kernel = Kernel(bus, [kind])
    kernel.announce()
    await kernel.submit(kind, "go")
    await kernel.submit(kind, "again")
    await settle()
    assert len(bus.last("jobs")) == 2
    await kernel.stop()
    assert bus.last("jobs") == [] and not kernel.active and not link.open
    assert bus.last("step") == {"value": "failed: stopped"}
