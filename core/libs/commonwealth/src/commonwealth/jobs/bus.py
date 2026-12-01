import json
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Optional, Protocol

import zenoh
from commonwealth.utils.zenoh_helper import ZenohSession
from loguru import logger


class Bus(Protocol):
    def publish(self, topic: str, payload: Any) -> None:
        ...


def open_session(service: str) -> zenoh.Session:
    session = ZenohSession(service).session
    if session is None:
        raise ConnectionError("the zenoh session is closed")
    return session


class ZenohBus:
    """Puts every state on its zenoh key; the kernel keeps the last values for GET."""

    def __init__(self, service: str, connect: Optional[Callable[[], zenoh.Session]] = None) -> None:
        self.prefix = f"{service}/state/"
        self.connect = connect or (lambda: open_session(service))
        self.session: Optional[zenoh.Session] = None
        # A blocking put or a reconnect never stalls the event loop; one worker keeps the states in order
        self.sender = ThreadPoolExecutor(max_workers=1, thread_name_prefix="zenoh-bus")

    def publish(self, topic: str, payload: Any) -> None:
        self.sender.submit(self.put, f"{self.prefix}{topic}", json.dumps(payload))

    # Waits for the queued states, so the last ones aren't lost on shutdown
    def close(self) -> None:
        self.sender.shutdown(wait=True)

    def put(self, key: str, text: str) -> None:
        try:
            if self.session is None:
                self.session = self.connect()

            # BLOCK: a page reads the current state once, then only hears samples, so a dropped final state leaves it
            # AdvancedPublisher would recover it instead, once zenoh-ts has AdvancedSubscriber (not in 1.10.2)
            self.session.put(
                key,
                text,
                encoding=zenoh.Encoding.APPLICATION_JSON,
                congestion_control=zenoh.CongestionControl.BLOCK,
            )
        except Exception as error:
            logger.warning(f"Failed to put {key} on zenoh: {error}")
