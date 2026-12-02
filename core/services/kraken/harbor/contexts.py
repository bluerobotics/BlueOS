import asyncio
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Optional

import aiohttp
from aiodocker import Docker
from loguru import logger

# Bounds one Docker operation that streams nothing: container stop and delete, image inspect, tag and delete.
# Above the slowest healthy case expected (image delete on slow storage), so a timeout means the engine does not answer.
DOCKER_TIMEOUT_SECONDS = 300


@asynccontextmanager
async def docker_timeout() -> AsyncIterator[None]:
    """Raise TimeoutError when the Docker calls in the block take longer than DOCKER_TIMEOUT_SECONDS.

    aiodocker sends each request with no time limit, so a stuck engine would block the caller forever.
    Do not yield to a consumer inside the block: the limit would also count the consumer's time.
    """
    deadline = asyncio.timeout(DOCKER_TIMEOUT_SECONDS)
    try:
        async with deadline:
            yield
    except TimeoutError as error:
        if not deadline.expired():
            raise
        message = f"Docker did not answer in {DOCKER_TIMEOUT_SECONDS} s"
        logger.warning(message)
        raise TimeoutError(message) from error


class DockerCtx:
    """
    Context manager for Docker clients.
    """

    def __init__(self, timeout: Optional[int] = None) -> None:
        if timeout is None:
            self._client: Docker = Docker()
        else:
            # aiodocker will not create a session if is different from None
            self._client: Docker = Docker(session=True)  # type: ignore
            # We insert a new session with desired timeout
            self._client.session = self._client.session = aiohttp.ClientSession(
                connector=self._client.connector,
                timeout=aiohttp.ClientTimeout(
                    total=None if timeout == 0 else timeout,
                    sock_read=None if timeout == 0 else timeout,
                ),
            )

    async def __aenter__(self) -> Docker:
        return self._client

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self._client.close()
