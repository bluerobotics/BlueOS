from typing import AsyncGenerator

import pytest

from commonwealth.utils.apis import StackedHTTPException
from commonwealth.utils.streaming import STREAM_SEPARATOR, last_stream_error, streamer

pytestmark = pytest.mark.asyncio


async def chunked(data: bytes, size: int) -> AsyncGenerator[bytes, None]:
    for start in range(0, len(data), size):
        yield data[start : start + size]


async def stream_of(gen: AsyncGenerator[str | bytes, None]) -> bytes:
    return "".join([line async for line in streamer(gen)]).encode()


async def test_stream_without_error_gives_none() -> None:
    async def gen() -> AsyncGenerator[str | bytes, None]:
        yield "a"
        yield "b"

    assert await last_stream_error(chunked(await stream_of(gen()), 7)) is None


async def test_error_fragment_is_found_when_chunks_split_it() -> None:
    async def gen() -> AsyncGenerator[str | bytes, None]:
        yield "a"
        raise StackedHTTPException(409, ValueError("não é válido"))

    data = await stream_of(gen())
    for size in (1, 3, len(data)):
        error = await last_stream_error(chunked(data, size))
        assert error is not None
        assert error.status == 409
        assert "não é válido" in str(error.error)


async def test_last_error_wins() -> None:
    async def first() -> AsyncGenerator[str | bytes, None]:
        yield "a"
        raise RuntimeError("first")

    async def second() -> AsyncGenerator[str | bytes, None]:
        yield "a"
        raise RuntimeError("second")

    data = await stream_of(first()) + await stream_of(second())
    error = await last_stream_error(chunked(data, 5))
    assert error is not None and error.error == "second"


async def test_status_of_400_or_more_without_text_is_an_error() -> None:
    line = b'{"fragment": 0, "data": null, "status": 404, "error": null}' + STREAM_SEPARATOR.encode()
    error = await last_stream_error(chunked(line, 10))
    assert error is not None and error.status == 404


async def test_error_text_with_a_good_status_is_an_error() -> None:
    line = b'{"fragment": 0, "data": null, "status": 200, "error": "boom"}' + STREAM_SEPARATOR.encode()
    error = await last_stream_error(chunked(line, 10))
    assert error is not None and error.error == "boom"


async def test_body_that_is_not_a_stream_gives_none() -> None:
    for body in (b'{"error": "x"}', b"[1, 2]", b"\xff\xfe binary", b'{"fragment": 0}'):
        assert await last_stream_error(chunked(body + STREAM_SEPARATOR.encode(), 4)) is None


async def test_big_junk_without_separator_does_not_hide_a_later_error() -> None:
    async def body() -> AsyncGenerator[bytes, None]:
        yield b"x" * (1 << 20)
        yield b"x" * (1 << 20)
        yield b'{"fragment": 0, "data": null, "status": 500, "error": "late"}' + STREAM_SEPARATOR.encode()

    error = await last_stream_error(body())
    assert error is not None and error.error == "late"


async def test_foreign_json_shapes_give_none() -> None:
    for body in (
        b'{"fragment": 0, "data": null, "status": "x"}',
        b'{"fragment": 0, "data": null, "status": null, "error": "boom"}',
        b"[" * 100_000,
    ):
        assert await last_stream_error(chunked(body + STREAM_SEPARATOR.encode(), 1 << 16)) is None


async def test_extra_key_and_odd_error_type_are_tolerated() -> None:
    line = b'{"fragment": 0, "data": null, "status": 500, "error": {"a": 1}, "more": true}'
    error = await last_stream_error(chunked(line + STREAM_SEPARATOR.encode(), 10))
    assert error is not None
    assert error.status == 500
    assert error.error == "{'a': 1}"
