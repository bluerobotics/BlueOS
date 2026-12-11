import asyncio
import socket
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Any, TypeVar

import aiohttp
from loguru import logger

RETRY_ATTEMPTS = 3
# Unreachable Docker Hub used to hang on aiohttp's 5-minute default timeout.
DOCKER_HUB_TIMEOUT = aiohttp.ClientTimeout(total=60, connect=10)
# getaddrinfo is not cancellable. Cap threads so leftover AAAA cannot fill the default pool.
_HUB_DNS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="hub-dns")
_DNS_FAMILY_TIMEOUT_S = 2.0
_T = TypeVar("_T")


def is_name_resolution_error(error: BaseException) -> bool:
    current: BaseException | None = error
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, socket.gaierror):
            return True
        if isinstance(getattr(current, "os_error", None), socket.gaierror):
            return True
        # e.g. lookup auth.docker.io on 192.168.31.1:53: i/o timeout
        message = str(current).lower()
        if "lookup " in message and ":53" in message:
            return True
        current = current.__cause__
    return False


class _FamilyRaceResolver(aiohttp.abc.AbstractResolver):
    """Resolve AF_INET and AF_INET6 in parallel. Keep every family that answers."""

    async def _resolve_family(self, host: str, port: int, family: int) -> list[Any]:
        loop = asyncio.get_running_loop()
        infos = await loop.run_in_executor(
            _HUB_DNS,
            partial(socket.getaddrinfo, host, port, family, socket.SOCK_STREAM, socket.IPPROTO_TCP),
        )
        hosts: list[Any] = []
        for address_family, _type, proto, _name, address in infos:
            hosts.append(
                {
                    "hostname": host,
                    "host": address[0],
                    "port": address[1],
                    "family": address_family,
                    "proto": proto,
                    "flags": socket.AI_NUMERICHOST | socket.AI_NUMERICSERV,
                }
            )
        return hosts

    async def resolve(self, host: str, port: int = 0, family: int = socket.AF_UNSPEC) -> list[Any]:
        if family != socket.AF_UNSPEC:
            return await self._resolve_family(host, port, family)

        last_error: BaseException | None = None

        async def lookup(fam: int) -> list[Any]:
            nonlocal last_error
            try:
                return await asyncio.wait_for(self._resolve_family(host, port, fam), timeout=_DNS_FAMILY_TIMEOUT_S)
            except OSError as error:
                last_error = error
                return []

        v4, v6 = await asyncio.gather(lookup(socket.AF_INET), lookup(socket.AF_INET6))
        hosts = [*v4, *v6]
        if hosts:
            return hosts
        if last_error is not None:
            raise last_error
        raise socket.gaierror(socket.EAI_NONAME, f"Name or service not known: {host}")

    async def close(self) -> None:
        pass


def open_session() -> aiohttp.ClientSession:
    return aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(resolver=_FamilyRaceResolver(), happy_eyeballs_delay=0.25),
        timeout=DOCKER_HUB_TIMEOUT,
    )


async def with_hub_retry(url: str, operation: Callable[[], Awaitable[_T]]) -> _T:
    last_error: BaseException | None = None
    for attempt in range(1, RETRY_ATTEMPTS + 1):
        try:
            return await operation()
        except Exception as error:
            if not (isinstance(error, aiohttp.ClientConnectorError) or is_name_resolution_error(error)):
                raise
            last_error = error
            if attempt == RETRY_ATTEMPTS:
                raise
            logger.warning(f"Docker Hub GET {url} failed: {error} (attempt {attempt}/{RETRY_ATTEMPTS})")
            await asyncio.sleep(0.5)
    assert last_error is not None
    raise last_error


async def get_json_with_retry(session: aiohttp.ClientSession, url: str, **kwargs: Any) -> tuple[int, str, Any]:
    async def once() -> tuple[int, str, Any]:
        async with session.get(url, **kwargs) as response:
            if response.status != 200:
                return response.status, await response.text(), None
            return response.status, "", await response.json(content_type=None)

    return await with_hub_retry(url, once)
