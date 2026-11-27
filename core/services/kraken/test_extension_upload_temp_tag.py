# isort: skip_file
from typing import Any, Dict, List, Tuple
from unittest import mock

import pytest
from aiodocker.exceptions import DockerError
from loguru import logger

from test_extension_install_rollback import DOCKER, FakeDocker, use_docker
from test_extension_install_rollback import fixture_env  # noqa: F401  # pylint: disable=unused-import
from extension.exceptions import ExtensionPullFailed
from extension.extension import Extension

pytestmark = pytest.mark.asyncio


async def test_failing_temp_tag_fails_the_upload_and_leaves_no_entry(env):  # type: ignore
    fake = FakeDocker({"loaded:1": "sha256:a"})
    fake.client.images.tag.side_effect = DockerError(500, {"message": "tag boom"})  # type: ignore
    patch_ctx, patch_running = use_docker(fake)
    activity: Dict[str, Tuple[int, int]] = {}

    with patch_ctx, patch_running, mock.patch.object(Extension, "temp_extension_activity", activity):
        with pytest.raises(ExtensionPullFailed, match="tag boom"):
            await Extension.create_temporary_extension("loaded:1", {"docker": DOCKER})

    assert not env.settings.extensions
    assert not activity
    assert not any(ref.split(":")[-1].startswith("temp") for ref in fake.images)


@pytest.mark.usefixtures("env")
async def test_failing_rollback_save_keeps_the_tag_error_in_the_log_and_drops_the_activity() -> None:
    fake = FakeDocker({"loaded:1": "sha256:a"})
    fake.client.images.tag.side_effect = RuntimeError("tag boom")
    patch_ctx, patch_running = use_docker(fake)
    activity: Dict[str, Tuple[int, int]] = {}
    messages: List[str] = []
    sink = logger.add(messages.append, level="ERROR")
    saves = mock.patch.object(Extension, "_save_settings", side_effect=[None, OSError("disk full")])

    try:
        with patch_ctx, patch_running, saves, mock.patch.object(Extension, "temp_extension_activity", activity):
            with pytest.raises(OSError, match="disk full"):
                await Extension.create_temporary_extension("loaded:1", {"docker": DOCKER})
    finally:
        logger.remove(sink)

    assert not activity
    assert any("tag boom" in message for message in messages)


async def test_cleaner_running_during_the_upload_keeps_the_temp_tag(env):  # type: ignore
    fake = FakeDocker({"loaded:1": "sha256:a"})

    async def images_list() -> List[Dict[str, List[str]]]:
        return [{"RepoTags": list(fake.images)}]

    async def images_delete(reference: str, **_: Any) -> None:
        fake.images.pop(reference, None)

    fake.client.images.list.side_effect = images_list
    fake.client.images.delete.side_effect = images_delete
    real_tag = fake.client.images.tag.side_effect
    cleaner_busy = False

    async def run_cleaner() -> None:
        nonlocal cleaner_busy
        if cleaner_busy:
            return
        cleaner_busy = True
        try:
            await Extension.cleanup_temporary_extensions()
        finally:
            cleaner_busy = False

    async def tag_then_yield(*args: Any, **kwargs: Any) -> None:
        await real_tag(*args, **kwargs)
        await run_cleaner()

    async def close_then_yield(*_: Any) -> bool:
        await run_cleaner()
        return False

    fake.client.images.tag.side_effect = tag_then_yield
    patch_ctx, patch_running = use_docker(fake)
    activity: Dict[str, Tuple[int, int]] = {}

    with patch_running, mock.patch.object(Extension, "temp_extension_activity", activity):
        with patch_ctx as docker_ctx:
            # DockerCtx.__aexit__ awaits client.close(): the event loop can run the cleaner there
            docker_ctx.return_value.__aexit__ = close_then_yield
            extension = await Extension.create_temporary_extension("loaded:1", {"docker": DOCKER})

    assert f"{DOCKER}:{extension.tag}" in fake.images
    assert [ext.tag for ext in env.settings.extensions] == [extension.tag]
    assert extension.tag in activity
