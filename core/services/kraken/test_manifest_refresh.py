# isort: skip_file
import asyncio
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest import mock

import aiohttp
import pytest

_KRAKEN_DIR = str(Path(__file__).resolve().parent)
sys.path.insert(0, _KRAKEN_DIR)
# Root pytest also collects the other services, whose top-level `config` and
# `settings` modules would otherwise be the ones imported here.
_saved = {module_name: sys.modules.get(module_name) for module_name in ("config", "settings", "utils")}
for module_name in _saved:
    sys.modules.pop(module_name, None)

from manifest.exceptions import ManifestBackendOffline, ManifestDataFetchFailed  # noqa: E402
from manifest.manifest import ManifestManager  # noqa: E402
from settings import ManifestSettings  # noqa: E402

for module_name, module in _saved.items():
    if module is not None:
        sys.modules[module_name] = module
    else:
        sys.modules.pop(module_name, None)

pytestmark = pytest.mark.asyncio


def entry(identifier: str) -> Dict[str, Any]:
    return {
        "identifier": identifier,
        "name": identifier,
        "website": "https://example.com",
        "docker": f"bluerobotics/{identifier}",
        "description": "desc",
        "versions": {},
    }


class FakeHost:
    """The network edge: what each catalog URL answers. A body is read when the request arrives, as a server does."""

    def __init__(self) -> None:
        self.bodies: Dict[str, Any] = {}
        self.status: Dict[str, int] = {}
        self.offline: set[str] = set()
        self.downloads: List[str] = []
        self.holds: Dict[str, asyncio.Event] = {}

    def session(self, *_: Any, **__: Any) -> "FakeHost":
        return self

    async def __aenter__(self) -> "FakeHost":
        return self

    async def __aexit__(self, *_: Any) -> None:
        return None

    def get(self, url: str, **_: Any) -> "FakeResponse":
        self.downloads.append(url)
        if url in self.offline:
            raise aiohttp.ClientConnectionError("offline")
        hold = self.holds.pop(url, None)
        return FakeResponse(self.status.get(url, 200), self.bodies[url], hold)


class FakeResponse:
    def __init__(self, status: int, body: Any, hold: Optional[asyncio.Event]) -> None:
        self.status = status
        self._body = body
        self._hold = hold

    async def __aenter__(self) -> "FakeResponse":
        if self._hold is not None:
            await self._hold.wait()
        return self

    async def __aexit__(self, *_: Any) -> None:
        return None

    async def json(self, content_type: Optional[str] = None) -> Any:  # pylint: disable=unused-argument
        return self._body


@pytest.fixture(name="host")
def fixture_host() -> Any:
    host = FakeHost()
    with mock.patch("manifest.manifest.aiohttp.ClientSession", host.session):
        yield host


def make_manager(
    request: pytest.FixtureRequest, count: int = 1, enabled: bool = True
) -> Tuple[ManifestManager, List[str]]:
    """One manager and its own URLs per test, so the process-wide cache of `@cached` cannot leak between tests."""
    urls = [f"http://{request.node.name}-{index}.invalid/manifest.json" for index in range(count)]
    sources = [
        ManifestSettings(
            identifier=f"source-{index}", enabled=enabled, priority=index, factory=False, name=f"s{index}", url=url
        )
        for index, url in enumerate(urls)
    ]
    patcher = mock.patch.object(ManifestManager, "_get_settings", return_value=sources)
    patcher.start()
    request.addfinalizer(patcher.stop)
    return ManifestManager.__new__(ManifestManager), urls


async def identifiers(manager: ManifestManager) -> List[str]:
    return [item.identifier for item in await manager.fetch_consolidated()]


async def test_refresh_serves_the_changed_catalog(request: pytest.FixtureRequest, host: FakeHost) -> None:
    manager, [url] = make_manager(request)
    host.bodies[url] = [entry("a.old")]
    assert await identifiers(manager) == ["a.old"]

    host.bodies[url] = [entry("a.new")]
    assert await identifiers(manager) == ["a.old"]  # the cache still answers until a refresh
    await manager.refresh()
    assert await identifiers(manager) == ["a.new"]
    assert host.downloads == [url, url]  # one download for the first read, one for the refresh, none for the reads


async def test_failed_refresh_keeps_the_old_catalog_and_raises(request: pytest.FixtureRequest, host: FakeHost) -> None:
    manager, [url] = make_manager(request)
    host.bodies[url] = [entry("a.old")]
    assert await identifiers(manager) == ["a.old"]

    host.bodies[url] = [entry("a.new")]
    host.status[url] = 503
    with pytest.raises(ManifestDataFetchFailed):
        await manager.refresh()
    assert await identifiers(manager) == ["a.old"]
    assert len(host.downloads) == 2  # the failed refresh downloaded once, the read after it hit the cache


async def test_offline_refresh_raises_the_offline_error_and_keeps_the_old_catalog(
    request: pytest.FixtureRequest, host: FakeHost
) -> None:
    manager, [url] = make_manager(request)
    host.bodies[url] = [entry("a.old")]
    assert await identifiers(manager) == ["a.old"]

    host.offline.add(url)
    with pytest.raises(ManifestBackendOffline):
        await manager.refresh()
    assert await identifiers(manager) == ["a.old"]


async def test_one_failing_source_does_not_stop_the_other_from_refreshing(
    request: pytest.FixtureRequest, host: FakeHost
) -> None:
    manager, [first, second] = make_manager(request, count=2)
    host.bodies[first] = [entry("a.old")]
    host.bodies[second] = [entry("b.old")]
    assert await identifiers(manager) == ["a.old", "b.old"]

    host.bodies[first] = [entry("a.new")]
    host.bodies[second] = [entry("b.new")]
    host.status[first] = 500
    with pytest.raises(ManifestDataFetchFailed):
        await manager.refresh()
    host.status.pop(first)
    assert await identifiers(manager) == ["a.old", "b.new"]


async def test_refresh_skips_disabled_sources(request: pytest.FixtureRequest, host: FakeHost) -> None:
    manager, _ = make_manager(request, enabled=False)
    await manager.refresh()
    assert not host.downloads


async def test_refresh_during_a_download_ends_with_the_catalog_the_refresh_read(
    request: pytest.FixtureRequest, host: FakeHost
) -> None:
    manager, [url] = make_manager(request)
    host.bodies[url] = [entry("a.old")]
    slow = asyncio.Event()
    host.holds[url] = slow
    reader = asyncio.create_task(manager.fetch_consolidated())  # reads the old body, then waits on the network
    await asyncio.sleep(0.01)

    host.bodies[url] = [entry("a.new")]
    refresher = asyncio.create_task(manager.refresh())
    await asyncio.sleep(0.01)
    slow.set()
    await asyncio.gather(reader, refresher)

    assert await identifiers(manager) == ["a.new"]


async def test_a_read_during_a_refresh_waits_for_it_and_uses_its_catalog(
    request: pytest.FixtureRequest, host: FakeHost
) -> None:
    manager, [url] = make_manager(request)
    host.bodies[url] = [entry("a.old")]
    assert await identifiers(manager) == ["a.old"]

    host.bodies[url] = [entry("a.new")]
    slow = asyncio.Event()
    host.holds[url] = slow
    refresher = asyncio.create_task(manager.refresh())
    await asyncio.sleep(0.01)
    reader = asyncio.create_task(manager.fetch_consolidated())
    await asyncio.sleep(0.01)
    slow.set()
    await refresher

    assert [item.identifier for item in await reader] == ["a.new"]
    assert len(host.downloads) == 2


async def test_two_refreshes_at_once_download_one_after_the_other(
    request: pytest.FixtureRequest, host: FakeHost
) -> None:
    manager, [url] = make_manager(request)
    host.bodies[url] = [entry("a.old")]
    slow = asyncio.Event()
    host.holds[url] = slow
    first = asyncio.create_task(manager.refresh())
    second = asyncio.create_task(manager.refresh())
    await asyncio.sleep(0.01)
    assert host.downloads == [url]  # the second refresh waits for the first
    slow.set()
    await asyncio.gather(first, second)
    assert host.downloads == [url, url]


async def test_refresh_waits_for_every_source_before_it_raises(request: pytest.FixtureRequest, host: FakeHost) -> None:
    manager, [first, second] = make_manager(request, count=2)
    host.bodies[first] = [entry("a.old")]
    host.bodies[second] = [entry("b.old")]
    assert await identifiers(manager) == ["a.old", "b.old"]

    host.bodies[first] = [entry("a.new")]
    host.bodies[second] = [entry("b.new")]
    host.status[first] = 500
    slow = asyncio.Event()
    host.holds[second] = slow
    refresher = asyncio.create_task(manager.refresh())
    await asyncio.sleep(0.01)
    assert not refresher.done()  # the first source already failed, the second one still downloads

    slow.set()
    with pytest.raises(ManifestDataFetchFailed):
        await refresher
    host.status.pop(first)
    assert await identifiers(manager) == ["a.old", "b.new"]


async def test_a_slow_source_does_not_hold_back_the_download_of_another(
    request: pytest.FixtureRequest, host: FakeHost
) -> None:
    manager, [first, second] = make_manager(request, count=2)
    host.bodies[first] = [entry("a.old")]
    host.bodies[second] = [entry("b.old")]
    slow = asyncio.Event()
    host.holds[first] = slow
    refresher = asyncio.create_task(manager.refresh())
    await asyncio.sleep(0.01)
    assert host.downloads == [first, second]  # the second download did not wait for the first one
    slow.set()
    await refresher
