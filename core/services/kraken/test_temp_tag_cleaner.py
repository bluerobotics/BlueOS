# isort: skip_file
import asyncio
import sys
from pathlib import Path
from typing import List, Set
from unittest import mock

import pytest

_KRAKEN_DIR = str(Path(__file__).resolve().parent)
sys.path.insert(0, _KRAKEN_DIR)
_saved = {module_name: sys.modules.get(module_name) for module_name in ("config", "settings", "utils")}
for module_name in _saved:
    sys.modules.pop(module_name, None)

from extension.extension import Extension  # noqa: E402
from test_extension_install_rollback import FakeDocker, use_docker  # noqa: E402

for module_name, module in _saved.items():
    if module is not None:
        sys.modules[module_name] = module
    else:
        sys.modules.pop(module_name, None)

pytestmark = pytest.mark.asyncio


async def cleaned_references(repo_tags: List[str], active: Set[str], identifier: str = "") -> List[str]:
    entries = [
        mock.MagicMock(identifier=identifier, docker=ref.rsplit(":", 1)[0], tag=ref.rsplit(":", 1)[1]) for ref in active
    ]
    client = mock.MagicMock()
    client.images.list = mock.AsyncMock(return_value=[{"RepoTags": repo_tags}])
    client.images.delete = mock.AsyncMock()
    ctx = mock.MagicMock()
    ctx.__aenter__ = mock.AsyncMock(return_value=client)
    ctx.__aexit__ = mock.AsyncMock(return_value=False)
    with mock.patch("extension.extension.DockerCtx", return_value=ctx), mock.patch.object(
        Extension, "_fetch_settings", return_value=entries
    ):
        await Extension._cleanup_orphan_temp_tags()
    return [call.args[0] for call in client.images.delete.call_args_list]


async def test_orphan_kraken_temp_tag_is_removed() -> None:
    assert await cleaned_references(["acme/ext:temp-0123abcd"], set()) == ["acme/ext:temp-0123abcd"]


@pytest.mark.parametrize("tag", ["temp-1", "temp-release", "temp-0123ABCD", "temp-0123abcdef"])
async def test_tags_not_made_by_kraken_survive(tag: str) -> None:
    assert await cleaned_references([f"acme/ext:{tag}"], set()) == []


@pytest.mark.parametrize("identifier", ["", "acme.ext"])
async def test_temp_tag_with_a_settings_entry_survives(identifier: str) -> None:
    assert await cleaned_references(["acme/ext:temp-0123abcd"], {"acme/ext:temp-0123abcd"}, identifier) == []


async def test_cleaner_keeps_tag_of_an_upload_that_ends_while_it_lists_images() -> None:
    fake = FakeDocker({"loaded:1": "sha256:a"})
    uploaded = asyncio.Event()

    async def list_after_the_upload() -> List[dict]:  # type: ignore
        await uploaded.wait()
        return [{"RepoTags": list(fake.images)}]

    async def delete(reference: str, **_: object) -> None:
        fake.images.pop(reference, None)

    async def upload() -> Extension:
        extension = await Extension.create_temporary_extension("loaded:1", {"docker": "acme/ext"})
        uploaded.set()
        return extension

    fake.client.images.list.side_effect = list_after_the_upload
    fake.client.images.delete.side_effect = delete
    patch_ctx, patch_running = use_docker(fake)
    settings = mock.Mock(extensions=[])
    with patch_ctx, patch_running, mock.patch.object(Extension, "_settings", settings), mock.patch.object(
        Extension, "temp_extension_activity", {}
    ):
        _, extension = await asyncio.gather(Extension.cleanup_temporary_extensions(), upload())
    assert [ext.tag for ext in settings.extensions] == [extension.tag]
    assert f"acme/ext:{extension.tag}" in fake.images
