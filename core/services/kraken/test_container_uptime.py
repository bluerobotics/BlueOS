import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from aiodocker.exceptions import DockerError  # noqa: E402

from harbor.container import ContainerManager  # noqa: E402
from harbor.uptime import compute_uptime_seconds  # noqa: E402

pytestmark = pytest.mark.asyncio

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
HOUR = 3600.0


def test_uptime_is_clamped_to_host_uptime_after_clock_step() -> None:
    assert compute_uptime_seconds(NOW - timedelta(hours=17), NOW, 4 * HOUR) == 4 * HOUR


def test_uptime_without_clock_step() -> None:
    assert compute_uptime_seconds(NOW - timedelta(minutes=5), NOW, 4 * HOUR) == 300.0


def test_uptime_of_future_start_is_zero() -> None:
    assert compute_uptime_seconds(NOW + timedelta(hours=1), NOW, 4 * HOUR) == 0.0


def make_listed_container(name: str, gone: bool = False) -> mock.MagicMock:
    raw: Dict[str, Any] = {"Names": [f"/{name}"], "Image": "img", "ImageID": "sha256:1", "Status": "Up 1 minute"}
    container = mock.MagicMock()
    container.__getitem__.side_effect = raw.__getitem__
    if gone:
        container.show = mock.AsyncMock(side_effect=DockerError(404, {"message": "no such container"}))  # type: ignore
    else:
        container.show = mock.AsyncMock(return_value={"State": {"StartedAt": "2026-01-01T12:00:00.123456789Z"}})
    return container


def patch_docker(containers: List[mock.MagicMock]) -> Any:
    client = mock.MagicMock()
    client.containers.list = mock.AsyncMock(return_value=containers)
    ctx = mock.MagicMock()
    ctx.return_value.__aenter__ = mock.AsyncMock(return_value=client)
    ctx.return_value.__aexit__ = mock.AsyncMock(return_value=False)
    return mock.patch("harbor.container.DockerCtx", ctx)


async def test_running_container_names_do_not_inspect_containers() -> None:
    containers = [make_listed_container("a"), make_listed_container("b")]
    with patch_docker(containers):
        assert await ContainerManager.get_running_container_names() == ["a", "b"]
    assert sum(container.show.await_count for container in containers) == 0


async def test_running_containers_skips_container_removed_before_inspect() -> None:
    containers = [make_listed_container("a"), make_listed_container("gone", gone=True), make_listed_container("c")]
    with patch_docker(containers):
        result = await ContainerManager.get_running_containers()
    assert [container.name for container in result] == ["/a", "/c"]
