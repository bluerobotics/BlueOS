# isort: skip_file
import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, AsyncIterator, Dict, List, Optional, Set
from unittest import mock

import pytest

_KRAKEN_DIR = str(Path(__file__).resolve().parent)
sys.path.insert(0, _KRAKEN_DIR)
_saved = {module_name: sys.modules.get(module_name) for module_name in ("config", "settings", "utils")}
for module_name in _saved:
    sys.modules.pop(module_name, None)

from aiodocker.exceptions import DockerError  # noqa: E402
from commonwealth.utils.streaming import streamer  # noqa: E402
from extension.extension import Extension  # noqa: E402
from extension.models import ExtensionSource  # noqa: E402
from settings import ExtensionSettings  # noqa: E402

for module_name, module in _saved.items():
    if module is not None:
        sys.modules[module_name] = module
    else:
        sys.modules.pop(module_name, None)

pytestmark = pytest.mark.asyncio

DOCKER = "bluerobotics/blueos-ext"
DIGEST = "sha256:" + "a" * 64
LIMIT = 0.2  # stands for DOCKER_TIMEOUT_SECONDS
GUARD = 2.0  # how long the test waits for the stream to end
HEARTBEAT = 0.05  # stands for HEARTBEAT_PERIOD_SECONDS (30 s)


def make_settings(tag: str, enabled: bool = True) -> ExtensionSettings:
    return ExtensionSettings(
        identifier="ext", name="Ext", docker=DOCKER, tag=tag, permissions="{}", enabled=enabled, user_permissions=""
    )


def make_extension(tag: str, digest: Optional[str] = None) -> Extension:
    source = ExtensionSource(identifier="ext", tag=tag, name="Ext", docker=DOCKER, enabled=False, permissions="{}")
    return Extension(source, digest)


class FakeContainer:
    def __init__(self, fake: "FakeDocker", name: str, image: str) -> None:
        self.fake, self.name, self.image = fake, name, image

    def __getitem__(self, key: str) -> Any:
        return {"Image": self.image}[key]

    async def stop(self, **_: Any) -> None:
        await self.fake.call("container.stop")

    async def wait(self, **_: Any) -> Dict[str, Any]:
        await self.fake.call("container.wait")
        return {}

    async def delete(self, **_: Any) -> None:
        await self.fake.call("container.delete")
        self.fake.containers.pop(self.name, None)


class FakeDocker:
    """Docker client with images (ref -> Id) and containers (name -> container). Calls named in `hang` never answer."""

    def __init__(self, hang: Set[str]) -> None:
        self.hang = hang
        self.release = asyncio.Event()
        self.calls: List[str] = []
        self.images: Dict[str, str] = {}
        self.containers: Dict[str, FakeContainer] = {}
        self.client = mock.MagicMock()
        self.client.containers.list = self._list
        self.client.images.inspect = self._inspect
        self.client.images.tag = self._tag
        self.client.images.delete = self._delete
        self.client.images.pull = self._pull

    async def call(self, name: str) -> None:
        self.calls.append(name)
        if name in self.hang:
            await self.release.wait()
            raise RuntimeError("released at teardown")

    def add_container(self, settings: ExtensionSettings) -> None:
        name = settings.container_name()
        self.containers[name] = FakeContainer(self, name, settings.fullname())

    async def _list(self, filters: Dict[str, Any], **_: Any) -> List[FakeContainer]:
        await self.call("container.list")
        wanted = next(iter(filters["name"]))
        return [container for name, container in self.containers.items() if wanted in name]

    async def _inspect(self, ref: str) -> Dict[str, str]:
        await self.call("image.inspect")
        if ref not in self.images:
            raise DockerError(404, {"message": "no such image"})  # type: ignore
        return {"Id": self.images[ref]}

    async def _tag(self, source: str, repo: str, tag: Optional[str] = None) -> None:
        await self.call("image.tag")
        self.images[f"{repo}:{tag}" if tag else repo] = self.images[source]

    async def _delete(self, ref: str, **_: Any) -> None:
        await self.call("image.delete")
        self.images.pop(ref, None)

    async def _pull(self, *_: Any, repo: str, tag: str, **__: Any) -> AsyncIterator[Dict[str, Any]]:
        self.calls.append("image.pull")
        yield {"status": "Pulling fs layer"}
        self.images[f"{repo}:{tag}"] = f"id-{tag}"
        yield {"status": "Digest: sha256:abc"}


@pytest.fixture(name="env")
def fixture_env() -> Any:
    settings = SimpleNamespace(extensions=[])
    with (
        mock.patch.object(Extension, "_settings", settings),
        mock.patch.object(Extension, "_manager", mock.Mock()),
        mock.patch.object(Extension, "locked_entries", {}),
        mock.patch.object(Extension, "start_attempts", {}),
        mock.patch("harbor.contexts.DOCKER_TIMEOUT_SECONDS", LIMIT),
    ):
        yield settings


def use_docker(fake: FakeDocker) -> Any:
    ctx = mock.MagicMock()
    ctx.return_value.__aenter__ = mock.AsyncMock(return_value=fake.client)
    ctx.return_value.__aexit__ = mock.AsyncMock(return_value=False)
    return mock.patch("extension.extension.DockerCtx", ctx)


async def run_stream(gen: Any) -> SimpleNamespace:
    """Consume the install stream like the browser does, for at most GUARD seconds."""
    lines: List[Dict[str, Any]] = []

    async def consume() -> None:
        async for line in streamer(gen, heartbeats=HEARTBEAT):
            lines.append(json.loads(line.split("|")[0]))

    try:
        await asyncio.wait_for(consume(), GUARD)
        ended = True
    except asyncio.TimeoutError:
        ended = False
    return SimpleNamespace(
        ended=ended,
        errors=[line["error"] for line in lines if line.get("error")],
        heartbeats=[line for line in lines if line["fragment"] == -1],
    )


def tags(settings: Any) -> Dict[str, bool]:
    return {ext.tag: ext.enabled for ext in settings.extensions}


async def release(fake: FakeDocker) -> None:
    fake.release.set()
    await asyncio.sleep(0.05)


async def test_update_stop_of_running_tag_hangs(env: Any) -> None:
    fake = FakeDocker(hang={"container.stop"})
    old = make_settings("1")
    env.extensions.append(old)
    fake.images[old.fullname()] = "id-1"
    fake.add_container(old)
    with use_docker(fake):
        result = await run_stream(make_extension("2").install())
        await release(fake)
    assert result.ended, "the stream must end, so the browser shows an error"
    assert any("Docker did not answer" in error for error in result.errors)
    assert tags(env) == {"1": True}, "the running tag stays enabled"
    assert not Extension.locked_entries


async def test_update_image_inspect_hangs_during_digest_check(env: Any) -> None:
    fake = FakeDocker(hang={"image.inspect"})
    old = make_settings("1")
    env.extensions.append(old)
    fake.images[old.fullname()] = "id-1"
    fake.add_container(old)
    with use_docker(fake):
        result = await run_stream(make_extension("2", DIGEST).install())
        await release(fake)
    assert result.ended
    assert any(
        "Failed to pull extension ext:2" in error and "Docker did not answer" in error for error in result.errors
    )
    assert tags(env) == {"1": True}, "the rollback enables the old tag again"
    assert not Extension.locked_entries


async def test_update_image_delete_hangs_while_clearing_old_tags(env: Any) -> None:
    fake = FakeDocker(hang={"image.delete"})
    stale = make_settings("0", enabled=False)
    old = make_settings("1")
    env.extensions.extend([stale, old])
    for settings in (stale, old):
        fake.images[settings.fullname()] = f"id-{settings.tag}"
        fake.add_container(settings)
    with use_docker(fake):
        result = await run_stream(make_extension("2").install())
        await release(fake)
    assert result.ended
    assert tags(env) == {"2": True}, "the new tag is installed and the old entries are gone"
    assert not Extension.locked_entries


def make_upload() -> Any:
    """A temporary upload and the source that finalizes it."""
    temp = ExtensionSettings(
        identifier="",
        name="Up",
        docker="local/up",
        tag="temp-abc",
        permissions="{}",
        enabled=False,
        user_permissions="",
    )
    source = ExtensionSource(identifier="org.up", tag="1.0", name="Up", docker="org/up", enabled=True, permissions="{}")
    return temp, source


async def test_finalize_retag_hangs(env: Any) -> None:
    fake = FakeDocker(hang={"image.tag"})
    temp, source = make_upload()
    env.extensions.append(temp)
    fake.images[temp.fullname()] = "id-up"
    with use_docker(fake):
        task = asyncio.ensure_future(
            Extension.finalize_temporary_extension(Extension(ExtensionSource.from_settings(temp)), source)
        )
        done, _ = await asyncio.wait({task}, timeout=GUARD)
        await release(fake)
        if not done:
            task.cancel()
    assert done, "finalize must return or raise"
    assert isinstance(task.exception(), TimeoutError)
    assert "image.delete" not in fake.calls, "the temporary tag is the last reference to the upload"


async def test_finalize_retag_hangs_streams_heartbeats(env: Any) -> None:
    fake = FakeDocker(hang={"image.tag"})
    temp, source = make_upload()
    env.extensions.append(temp)
    fake.images[temp.fullname()] = "id-up"
    with use_docker(fake):
        result = await run_stream(
            Extension.finalize_and_install(Extension(ExtensionSource.from_settings(temp)), source)
        )
        await release(fake)
    assert result.heartbeats, "the retag runs in the stream, so the heartbeats cover it"
    assert any("Docker did not answer" in error for error in result.errors)


@pytest.mark.usefixtures("env")
async def test_install_without_pull_hangs_while_checking_the_local_image() -> None:
    fake = FakeDocker(hang={"image.inspect"})
    with use_docker(fake):
        result = await run_stream(make_extension("2").install(pull=False))
        await release(fake)
    assert result.ended
    assert any("Docker did not answer" in error for error in result.errors)
    assert not Extension.locked_entries
