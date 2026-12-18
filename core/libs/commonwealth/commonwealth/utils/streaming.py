import asyncio
import base64
import json
from dataclasses import asdict, dataclass
from typing import AsyncGenerator, AsyncIterable, Optional, Tuple

from fastapi import status

from commonwealth.utils.apis import StackedHTTPException

STREAM_SEPARATOR = "|\n\n|"
# shortcut: a fragment above this size is dropped unread, raise it if a stream error text can be larger.
MAX_FRAGMENT_BYTES = 1 << 20


@dataclass
class StreamingResponse:
    fragment: int
    status: int
    data: Optional[str] = None
    error: Optional[str] = None


def response_line(response: StreamingResponse) -> str:
    return json.dumps(asdict(response)) + STREAM_SEPARATOR


def _error_fragment(line: bytes) -> Optional[StreamingResponse]:
    try:
        parsed = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(parsed, dict) or not {"fragment", "data", "status"} <= parsed.keys():
        return None
    code, text = parsed["status"], parsed.get("error")
    if not isinstance(code, int):
        return None
    # Same rule as defaultValidator in core/frontend/src/utils/streaming.ts
    if code < status.HTTP_400_BAD_REQUEST and not text:
        return None
    return StreamingResponse(
        fragment=parsed["fragment"], status=code, data=parsed["data"], error=None if text is None else str(text)
    )


async def last_stream_error(chunks: AsyncIterable[bytes]) -> Optional[StreamingResponse]:
    """
    Read a body that `streamer` wrote and return its last error fragment, or None if it has no error.
    Only the part of the last fragment that is not complete stays in memory. A body that is not a stream gives None.
    """
    error = None
    pending = b""
    async for chunk in chunks:
        *lines, pending = (pending + chunk).split(STREAM_SEPARATOR.encode())
        if len(pending) > MAX_FRAGMENT_BYTES:
            pending = b""
        for line in lines:
            error = _error_fragment(line) or error
    return error


def streaming_timeout_exception(fragment: int) -> str:
    return response_line(
        StreamingResponse(fragment=fragment, data=None, status=status.HTTP_408_REQUEST_TIMEOUT, error="Timeout reached")
    )


def streaming_error_exception(fragment: int, error: Exception) -> str:
    return response_line(
        StreamingResponse(fragment=fragment, data=None, status=status.HTTP_500_INTERNAL_SERVER_ERROR, error=str(error))
    )


def streaming_stack_exception(fragment: int, error: StackedHTTPException) -> str:
    return response_line(StreamingResponse(fragment=fragment, data=None, status=error.status_code, error=error.detail))


def streaming_response(fragment: int, data: str | bytes) -> str:
    buffer = data.encode("utf-8") if isinstance(data, str) else data
    data_encoded = base64.b64encode(buffer).decode()
    return response_line(StreamingResponse(fragment=fragment, data=data_encoded, status=status.HTTP_200_OK))


async def streamer(gen: AsyncGenerator[str | bytes, None], heartbeats: float = -1.0) -> AsyncGenerator[str, None]:
    """
    Streamer wrapper for async generators and provide a consistent response format
    with error handling. Data is encoded in base64 to avoid any new line jsons conflicts.
    """

    async def send_heartbeat(period: float, queue: asyncio.Queue[Optional[str]]) -> None:
        while True:
            await asyncio.sleep(period)
            await queue.put(streaming_response(-1, "heartbeat"))

    queue: asyncio.Queue[Optional[str]] = asyncio.Queue()

    if heartbeats > 0:
        heartbeat_task = asyncio.create_task(send_heartbeat(heartbeats, queue))
    else:
        heartbeat_task = None

    async def generator_wrapper(gen: AsyncGenerator[str | bytes, None], queue: asyncio.Queue[Optional[str]]) -> None:
        fragment = 0
        try:
            async for data in gen:
                await queue.put(streaming_response(fragment, data))
                fragment += 1
        except StackedHTTPException as e:
            await queue.put(streaming_stack_exception(fragment, e))
        except Exception as e:
            await queue.put(streaming_error_exception(fragment, e))
        finally:
            if heartbeat_task:
                heartbeat_task.cancel()
            await queue.put(None)

    asyncio.create_task(generator_wrapper(gen, queue))

    while True:
        item = await queue.get()
        if item is None:
            break
        yield item


async def _fetch_stream(
    gen: AsyncGenerator[str | bytes, None], queue: asyncio.Queue[Optional[Tuple[str | bytes | None, Exception | None]]]
) -> None:
    try:
        async for data in gen:
            await queue.put((data, None))
    except Exception as e:
        await queue.put((None, e))
    finally:
        await queue.put((None, None))


async def timeout_streamer(gen: AsyncGenerator[str | bytes, None], timeout: int = 3) -> AsyncGenerator[str, None]:
    """
    Streamer wrapper for async generators and provide a consistent response format
    with error handling with additional timeout limit for each item iteration.
    Data is encoded in base64 to avoid any new line jsons conflicts.
    """

    queue: asyncio.Queue[Optional[Tuple[str | bytes | None, Exception | None]]] = asyncio.Queue()
    task = asyncio.create_task(_fetch_stream(gen, queue))

    fragment = 0
    try:
        while True:
            item = await asyncio.wait_for(queue.get(), timeout=timeout)
            data, error = item if item else (None, None)
            if error:
                raise error
            if data is None:
                break
            yield streaming_response(fragment, data)
            fragment += 1
    except asyncio.TimeoutError:
        yield streaming_timeout_exception(fragment)
    except StackedHTTPException as e:
        yield streaming_stack_exception(fragment, e)
    except Exception as e:
        yield streaming_error_exception(fragment, e)
    finally:
        task.cancel()
