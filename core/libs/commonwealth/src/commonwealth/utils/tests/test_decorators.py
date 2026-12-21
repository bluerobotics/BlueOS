import asyncio
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime
from typing import Any, List

import pytest

from .. import decorators

CACHE_TIME = 0.3
CACHE_WAIT_TIME = CACHE_TIME + 0.2


@decorators.temporary_cache(timeout_seconds=CACHE_TIME)
def cached_function(_entry: str) -> datetime:
    return datetime.now()


def test_nested_settings_save_load() -> None:
    inputs = ["first", "second", "third", "fourth", "fifth", "sixth"]
    original_output = {key: cached_function(key) for key in inputs}

    # Check cache faster than light, sue me Einstein
    assert all(original_output[key] == cached_function(key) for key in inputs)

    # Wait for cache to be invalid
    time.sleep(CACHE_WAIT_TIME)

    # Check if all cache values are invalid after waiting for a long time
    assert all(original_output[key] != cached_function(key) for key in inputs)


def test_temporary_cache_invalidate() -> None:
    inputs = ["first", "second", "third"]
    original_output = {key: cached_function(key) for key in inputs}

    # Cache is still warm: same call returns the same value
    assert all(original_output[key] == cached_function(key) for key in inputs)

    # Force invalidation; subsequent calls must re-execute the function
    cached_function.invalidate()  # type: ignore[attr-defined]

    assert all(original_output[key] != cached_function(key) for key in inputs)


def test_temporary_cache_coalesces_in_flight() -> None:
    calls = []

    @decorators.temporary_cache(timeout_seconds=1.0)
    def slow(_entry: str) -> int:
        calls.append(1)
        time.sleep(0.5)
        return len(calls)

    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = [executor.submit(slow, "same") for _ in range(4)]
        wait(futures)
        results = [future.result() for future in futures]

    assert len(calls) == 1
    assert results == [1, 1, 1, 1]


def test_call_running_during_invalidate_is_not_cached() -> None:
    state = ["old"]

    @decorators.temporary_cache(timeout_seconds=10)
    def probe(_entry: str) -> str:
        result = state[0]
        time.sleep(0.2)
        return result

    with ThreadPoolExecutor(max_workers=1) as executor:
        running = executor.submit(probe, "key")
        time.sleep(0.05)
        state[0] = "new"
        probe.invalidate()  # type: ignore[attr-defined]
        assert running.result() == "old"
    assert probe("key") == "new"


@pytest.mark.asyncio
async def test_async_call_running_during_invalidate_is_not_cached() -> None:
    state = ["old"]

    @decorators.temporary_cache(timeout_seconds=10)
    async def probe(_entry: str) -> str:
        result = state[0]
        await asyncio.sleep(0.2)
        return result

    running = asyncio.create_task(probe("key"))
    await asyncio.sleep(0.05)
    state[0] = "new"
    probe.invalidate()  # type: ignore[attr-defined]
    assert await running == "old"
    assert await probe("key") == "new"


@pytest.mark.asyncio
async def test_async_cache_not_called_on_hit() -> None:
    call_count = 0

    @decorators.temporary_cache(timeout_seconds=CACHE_TIME)
    async def counting_function(_key: str) -> int:
        nonlocal call_count
        call_count += 1
        await asyncio.sleep(0.01)
        return call_count

    result1 = await counting_function("test_key")
    assert result1 == 1
    assert call_count == 1

    result2 = await counting_function("test_key")
    assert result2 == 1
    assert call_count == 1

    result3 = await counting_function("test_key")
    assert result3 == 1
    assert call_count == 1


@pytest.mark.asyncio
async def test_async_cache_timeout() -> None:
    call_count = 0

    @decorators.temporary_cache(timeout_seconds=CACHE_TIME)
    async def counting_function(_key: str) -> int:
        nonlocal call_count
        call_count += 1
        await asyncio.sleep(0.01)
        return call_count

    result1 = await counting_function("timeout_test")
    assert result1 == 1
    assert call_count == 1

    result2 = await counting_function("timeout_test")
    assert result2 == 1
    assert call_count == 1

    await asyncio.sleep(CACHE_WAIT_TIME)

    result3 = await counting_function("timeout_test")
    assert result3 == 2
    assert call_count == 2


@pytest.mark.asyncio
async def test_async_cache_no_coroutine_reuse_error() -> None:
    @decorators.temporary_cache(timeout_seconds=CACHE_TIME)
    async def async_function(key: str) -> str:
        await asyncio.sleep(0.01)
        return f"result_{key}"

    key = "reuse_test"

    first_result = await async_function(key)
    assert first_result == "result_reuse_test"

    second_result = await async_function(key)
    assert second_result == first_result


class RefreshError(Exception):
    pass


@pytest.mark.asyncio
async def test_async_failed_refresh_is_not_cached() -> None:
    results: List[Any] = [1, RefreshError(), 2]

    @decorators.temporary_cache(timeout_seconds=CACHE_TIME)
    async def refresh(_key: str) -> Any:
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    assert await refresh("key") == 1
    await asyncio.sleep(CACHE_WAIT_TIME)
    with pytest.raises(RefreshError):
        await refresh("key")
    assert await refresh("key") == 2
