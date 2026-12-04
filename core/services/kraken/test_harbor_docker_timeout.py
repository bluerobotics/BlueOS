# isort: skip_file
import asyncio
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from harbor import docker_timeout  # noqa: E402

pytestmark = pytest.mark.asyncio

LIMIT = 0.05


async def test_block_that_never_ends_raises_timeout_error() -> None:
    with mock.patch("harbor.contexts.DOCKER_TIMEOUT_SECONDS", LIMIT):
        with pytest.raises(TimeoutError, match=f"Docker did not answer in {LIMIT} s"):
            async with docker_timeout():
                await asyncio.Event().wait()


async def test_block_that_ends_in_time_returns_normally() -> None:
    with mock.patch("harbor.contexts.DOCKER_TIMEOUT_SECONDS", LIMIT):
        async with docker_timeout():
            await asyncio.sleep(0)


async def test_timeout_error_from_the_block_is_not_relabeled() -> None:
    with mock.patch("harbor.contexts.DOCKER_TIMEOUT_SECONDS", LIMIT):
        with pytest.raises(TimeoutError, match="^other$"):
            async with docker_timeout():
                raise TimeoutError("other")
