"""What a job is, and the values it exchanges with the kernel. A job never does IO: it returns what it wants done.

Lifecycle:
    - The kernel takes the kind's lock (refusing with "busy" if it's taken), creates the job and opens its IO.
    - It calls start(), then handle() with each event: a client signal, what the IO delivers or answers, IoFailed
      or TimedOut.

Effects:
    - Applied in the order they're returned.
    - An IoRequest is awaited; the effects for its answer run after the ones already returned.
    - Done ends the job at once and drops what follows it, so publish the final state first.

Deadlines:
    - A Deadline replaces the previous one; Deadline(None) clears it.
    - It fires once as TimedOut; only another Deadline re-arms it.

Failure:
    - When the kernel ends a job that hasn't returned Done (the service stopped, its IO failed to open, or something
      raised), it calls failed().
    - failed() returns only Publish effects, and they must leave every topic in a final state.

Lock:
    - The kernel releases it however the job ends; a job never touches it.
"""

import asyncio
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from enum import Enum
from typing import (
    Any,
    Awaitable,
    Callable,
    Dict,
    Generic,
    Iterable,
    List,
    Optional,
    Protocol,
    TypeVar,
    Union,
)

from pydantic import BaseModel


class Job(Protocol):
    def start(self) -> Iterable["Effect"]:
        ...

    def handle(self, event: Any) -> Iterable["Effect"]:
        ...

    # detail is the error, if any
    def failed(self, failure: "Failure", detail: str) -> Iterable["Publish"]:
        ...


# Why the kernel ended a job the job itself didn't end, so clients can word it in their own language
class Failure(str, Enum):
    STOPPED = "stopped"  # the service stopped under it
    UNREACHABLE = "unreachable"  # its IO failed to open
    INTERNAL_ERROR = "internal_error"  # start, handle or an effect raised


@dataclass(frozen=True)
class Publish:
    payload: BaseModel
    topic: Optional[str] = None  # None for a kind with a single topic


@dataclass(frozen=True)
class Deadline:
    seconds: Optional[float]


@dataclass(frozen=True)
class Done:
    pass


class IoRequest:
    """Base of what a job hands to its kind's IO; an answer other than None comes back to the job as an event."""


Effect = Publish | Deadline | Done | IoRequest


@dataclass(frozen=True)
class TimedOut:
    pass


@dataclass(frozen=True)
class IoFailed:
    request: IoRequest
    error: str


# Raises an OSError (e.g. ConnectionError) when the outside world fails, which the job gets as IoFailed; anything
# else is a bug and fails the job
PerformIo = Callable[[IoRequest], Awaitable[Any]]
# Given the function that delivers unsolicited events to the job, yields the job's IO for as long as it runs
OpenIo = Callable[[Callable[[Any], None]], AbstractAsyncContextManager[PerformIo]]


CommandT = TypeVar("CommandT")


# Registering a kind: how to create its jobs, the IO they get, and when they may run.
# Generic over its command, so mypy checks what a caller submits; eq=False compares kinds by identity
@dataclass(eq=False)
class JobKind(Generic[CommandT]):
    name: str
    # May read the outside world and raise Refused; the job doesn't exist until it returns
    create: Callable[[str, CommandT], Awaitable[Job]]
    open_io: OpenIo
    # "jobs" is taken by the kernel's list of running jobs
    topics: List[str] = field(default_factory=list)
    # Shared by every kind that must not run alongside it
    lock: Optional[asyncio.Lock] = None


# What a client sends to a running job, and what submit returns
class JobRef(BaseModel):
    job_id: str


class Cancel(JobRef):
    pass


# Raised by a kind's create, or by the kernel when the lock is taken ("busy"), to turn a job down before it exists.
# A code and params instead of a sentence, so clients can word it in their own language
class Refused(Exception):
    def __init__(self, code: str, params: Optional[Dict[str, Union[int, str]]] = None) -> None:
        super().__init__(code)
        self.code = code
        self.params = params or {}
