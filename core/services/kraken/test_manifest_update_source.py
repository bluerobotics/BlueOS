# isort: skip_file
import asyncio
import atexit
import json
import sys
import tempfile
from pathlib import Path
from typing import Any, Iterator, List
from unittest import mock

import pytest

_KRAKEN_DIR = str(Path(__file__).resolve().parent)
sys.path.insert(0, _KRAKEN_DIR)
# Root pytest also collects the other services, whose top-level `config` and
# `settings` modules would otherwise be the ones imported here.
_saved = {module_name: sys.modules.get(module_name) for module_name in ("config", "settings", "utils")}
for module_name in _saved:
    sys.modules.pop(module_name, None)

# The manager reads and writes the settings file of the current user, so give it a folder of its own.
_CONFIG_DIR = tempfile.TemporaryDirectory(prefix="kraken-test-")  # pylint: disable=consider-using-with
atexit.register(_CONFIG_DIR.cleanup)
with mock.patch("appdirs.user_config_dir", return_value=_CONFIG_DIR.name):
    from manifest.exceptions import ManifestDataFetchFailed, ManifestNotFound  # noqa: E402
    from manifest.manifest import ManifestManager  # noqa: E402
    from manifest.models import ManifestSource, UpdateManifestSource  # noqa: E402

for module_name, module in _saved.items():
    if module is not None:
        sys.modules[module_name] = module
    else:
        sys.modules.pop(module_name, None)

pytestmark = pytest.mark.asyncio

OLD_URL = "http://127.0.0.1:9/old.json"
NEW_URL = "http://127.0.0.1:9/new.json"
UPDATE = UpdateManifestSource(name="new-name", url=NEW_URL, enabled=True)


@pytest.fixture(name="manager")
def fixture_manager() -> Iterator[ManifestManager]:
    manager = ManifestManager.instance()
    yield manager
    ManifestManager._settings.manifests = [m for m in ManifestManager._settings.manifests if m.factory]
    ManifestManager._manager.save()


async def add_old_source(manager: ManifestManager) -> str:
    added = await manager.add_source(ManifestSource(name="old-name", url=OLD_URL, enabled=False), validate_url=False)
    return str(added.identifier)


def saved_row(identifier: str) -> List[Any]:
    saved = json.loads(ManifestManager._manager.settings_file_path().read_text(encoding="utf-8"))
    row = next(m for m in saved["manifests"] if m["identifier"] == identifier)
    return [row["name"], row["url"], row["enabled"]]


def memory_row(identifier: str) -> List[Any]:
    row = ManifestManager._get_settings_by_identifier(identifier)
    return [row.name, row.url, row.enabled]


async def test_failed_validation_changes_nothing_in_memory_or_on_disk(manager: ManifestManager) -> None:
    identifier = await add_old_source(manager)
    failure = ManifestDataFetchFailed("Failed to fetch manifest data with status 502")

    with mock.patch.object(ManifestManager, "_fetch_manifest", mock.AsyncMock(side_effect=failure)):
        with pytest.raises(ManifestDataFetchFailed):
            await manager.update_source(identifier, UPDATE, validate_url=True)

    assert memory_row(identifier) == ["old-name", OLD_URL, False]
    # Any other change saves the whole list, so it would write a leftover of the failed edit.
    await manager.order_source(identifier, 0)
    assert saved_row(identifier) == ["old-name", OLD_URL, False]


async def test_valid_update_validates_the_new_url_then_saves_all_fields(manager: ManifestManager) -> None:
    identifier = await add_old_source(manager)
    validated: List[Any] = []

    async def record(_self: Any, settings: Any, *_: Any, **__: Any) -> None:
        validated.append(settings.url)

    with mock.patch.object(ManifestManager, "_fetch_manifest", record):
        await manager.update_source(identifier, UPDATE, validate_url=True)

    assert validated == [NEW_URL]
    assert memory_row(identifier) == ["new-name", NEW_URL, True]
    assert saved_row(identifier) == ["new-name", NEW_URL, True]


async def test_update_without_validation_saves_all_fields(manager: ManifestManager) -> None:
    identifier = await add_old_source(manager)
    fetch = mock.AsyncMock()

    with mock.patch.object(ManifestManager, "_fetch_manifest", fetch):
        await manager.update_source(identifier, UPDATE, validate_url=False)

    fetch.assert_not_awaited()
    assert saved_row(identifier) == ["new-name", NEW_URL, True]


async def test_partial_update_keeps_the_other_fields(manager: ManifestManager) -> None:
    identifier = await add_old_source(manager)

    with mock.patch.object(ManifestManager, "_fetch_manifest", mock.AsyncMock()):
        await manager.update_source(identifier, UpdateManifestSource(enabled=True), validate_url=True)

    assert saved_row(identifier) == ["old-name", OLD_URL, True]


class GatedCheck:
    """A validation that waits until the test opens the gate, so other calls can run during the check."""

    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self.gate = asyncio.Event()

    async def __call__(self, *_: Any, **__: Any) -> None:
        self.entered.set()
        await self.gate.wait()

    async def wait_entered(self) -> None:
        await asyncio.wait_for(self.entered.wait(), timeout=5)


async def test_edit_keeps_a_change_made_during_the_check(manager: ManifestManager) -> None:
    identifier = await add_old_source(manager)
    check = GatedCheck()

    with mock.patch.object(ManifestManager, "_fetch_manifest", check):
        edit = asyncio.create_task(manager.update_source(identifier, UpdateManifestSource(name="new-name"), True))
        await check.wait_entered()
        await manager.enable_source(identifier)
        check.gate.set()
        await edit

    assert saved_row(identifier) == ["new-name", OLD_URL, True]


async def test_edit_of_a_source_removed_during_the_check_is_not_found(manager: ManifestManager) -> None:
    identifier = await add_old_source(manager)
    check = GatedCheck()

    with mock.patch.object(ManifestManager, "_fetch_manifest", check):
        edit = asyncio.create_task(manager.update_source(identifier, UPDATE, True))
        await check.wait_entered()
        await manager.remove_source(identifier)
        check.gate.set()
        with pytest.raises(ManifestNotFound):
            await edit
