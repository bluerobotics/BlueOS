"""The zenoh bus with a stub session.

The stub can't verify that zenohd delivers the samples, how zenoh-ts decodes them, or whether a client session
reconnects after zenohd restarts; those need a BlueOS install.
"""

import json
import threading
from typing import Any, List, Tuple

from commonwealth.jobs.bus import ZenohBus
from loguru import logger

NAME = "example"
TOPIC = f"service/state/{NAME}"


class FakeSession:
    def __init__(self, failures: int = 0) -> None:
        self.failures = failures
        self.puts: List[Tuple[str, Any]] = []

    def put(self, key: str, payload: str, **_options: Any) -> None:
        if self.failures:
            self.failures -= 1
            raise ConnectionError("the router is gone")
        self.puts.append((key, json.loads(payload)))


def test_publish_never_waits_for_the_put_and_keeps_the_order() -> None:
    release = threading.Event()
    session = FakeSession()

    def connect() -> FakeSession:
        release.wait(timeout=5)
        return session

    bus = ZenohBus("service", connect=connect)  # type: ignore[arg-type]
    bus.publish(NAME, {"status": "running"})
    bus.publish(NAME, None)
    assert not session.puts
    release.set()
    bus.close()
    assert session.puts == [(TOPIC, {"status": "running"}), (TOPIC, None)]


def test_a_failing_router_is_logged_and_retried_on_the_next_publish() -> None:
    session = FakeSession(failures=1)
    attempts: List[int] = []

    def connect() -> FakeSession:
        attempts.append(len(attempts))
        if len(attempts) == 1:
            raise ConnectionError("no router")
        return session

    warnings: List[str] = []
    sink = logger.add(warnings.append, level="WARNING")
    bus = ZenohBus("service", connect=connect)  # type: ignore[arg-type]
    for value in (1, 2, 3):
        bus.publish(NAME, value)
    bus.close()
    logger.remove(sink)
    assert session.puts == [(TOPIC, 3)] and len(attempts) == 2
    assert len(warnings) == 2 and all(f"Failed to put {TOPIC}" in warning for warning in warnings)
