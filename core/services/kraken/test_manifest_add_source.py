# isort: skip_file
import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

import pytest

_KRAKEN_DIR = str(Path(__file__).resolve().parent)
sys.path.insert(0, _KRAKEN_DIR)
# Root pytest also collects the other services, whose top-level `config` and
# `settings` modules would otherwise be the ones imported here.
_saved = {module_name: sys.modules.get(module_name) for module_name in ("config", "settings", "utils")}
for module_name in _saved:
    sys.modules.pop(module_name, None)

from manifest.exceptions import ManifestOperationNotAllowed  # noqa: E402
from manifest.manifest import ManifestManager  # noqa: E402
from manifest.models import Manifest, ManifestSource  # noqa: E402
from settings import ManifestSettings  # noqa: E402

for module_name, module in _saved.items():
    if module is not None:
        sys.modules[module_name] = module
    else:
        sys.modules.pop(module_name, None)

pytestmark = pytest.mark.asyncio

SOURCE = ManifestSource(name="mirror", url="http://127.0.0.1:9/catalog.json", enabled=True)


async def slow_fetch(_self: Any, settings: Any, fetch_data: bool = True, **_kwargs: Any) -> Manifest:
    if fetch_data:
        await asyncio.sleep(0.05)
    return Manifest(
        identifier=settings.identifier,
        name=settings.name,
        url=settings.url,
        priority=settings.priority,
        enabled=settings.enabled,
        factory=settings.factory,
    )


@pytest.fixture(name="manager")
def fixture_manager(tmp_path: Path) -> Any:
    with mock.patch.object(ManifestManager, "_settings", SimpleNamespace(manifests=[])), mock.patch.object(
        ManifestManager, "_manager", mock.Mock(config_folder=str(tmp_path))
    ), mock.patch.object(ManifestManager, "_fetch_manifest", slow_fetch):
        yield ManifestManager.__new__(ManifestManager)


def other_source(name: str) -> ManifestSource:
    return ManifestSource(name=name, url=f"http://127.0.0.1:9/{name}.json", enabled=True)


async def test_two_concurrent_adds_of_one_source_make_one_row(manager: ManifestManager) -> None:
    results = await asyncio.gather(
        manager.add_source(SOURCE, validate_url=True),
        manager.add_source(SOURCE, validate_url=True),
        return_exceptions=True,
    )

    assert [type(result) for result in results].count(ManifestOperationNotAllowed) == 1, results
    assert len(ManifestManager._settings.manifests) == 1


async def test_add_of_existing_source_is_refused(manager: ManifestManager) -> None:
    await manager.add_source(SOURCE, validate_url=False)

    with pytest.raises(ManifestOperationNotAllowed, match="already exists"):
        await manager.add_source(SOURCE, validate_url=False)


async def test_two_concurrent_adds_of_different_sources_get_different_priorities(manager: ManifestManager) -> None:
    added = await asyncio.gather(
        manager.add_source(SOURCE, validate_url=True), manager.add_source(other_source("other"), validate_url=True)
    )

    rows = {row.identifier: row.priority for row in ManifestManager._settings.manifests}
    assert sorted(rows.values()) == [0, 1], rows
    assert {manifest.identifier: manifest.priority for manifest in added} == rows


async def test_add_after_a_removal_gets_an_unused_priority(manager: ManifestManager) -> None:
    first = await manager.add_source(other_source("first"), validate_url=False)
    for name in ("second", "third"):
        await manager.add_source(other_source(name), validate_url=False)
    await manager.remove_source(first.identifier)

    await manager.add_source(other_source("fourth"), validate_url=False)

    priorities = [row.priority for row in ManifestManager._settings.manifests]
    assert sorted(priorities) == [1, 2, 3], priorities


@pytest.mark.usefixtures("manager")
async def test_default_manifests_get_unused_priorities() -> None:
    for identifier, priority in (("first", 0), ("second", 2)):
        ManifestManager._settings.manifests.append(
            ManifestSettings(
                identifier=identifier, enabled=True, priority=priority, factory=False, name=identifier, url=identifier
            )
        )

    ManifestManager._set_default_manifests()

    priorities = [row.priority for row in ManifestManager._settings.manifests]
    assert len(set(priorities)) == len(priorities), priorities
