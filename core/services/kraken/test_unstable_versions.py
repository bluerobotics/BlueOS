import sys
from pathlib import Path
from unittest import mock

import pytest

_KRAKEN_DIR = str(Path(__file__).resolve().parent)
sys.path.insert(0, _KRAKEN_DIR)
# Root pytest also collects the other services, whose top-level `config` and
# `settings` modules would otherwise be the ones imported here.
_saved = {module_name: sys.modules.get(module_name) for module_name in ("config", "settings", "utils")}
for module_name in _saved:
    sys.modules.pop(module_name, None)

from manifest.manifest import ManifestManager  # noqa: E402
from manifest.models import ExtensionVersion, RepositoryEntry  # noqa: E402

for module_name, module in _saved.items():
    if module is not None:
        sys.modules[module_name] = module
    else:
        sys.modules.pop(module_name, None)

pytestmark = pytest.mark.asyncio


def version(tag: str) -> ExtensionVersion:
    return ExtensionVersion(type="device-integration", images=[], authors=[], filter_tags=[], extra_links={}, tag=tag)


ENTRY = RepositoryEntry(
    identifier="bluerobotics.ping",
    name="Ping",
    website="",
    docker="bluerobotics/ping",
    description="",
    versions={"1.0.0": version("1.0.0")},
    unstable_versions={"mapmaker": version("mapmaker"), "1.0.0": version("shadowed")},
)


def manager() -> ManifestManager:
    instance = object.__new__(ManifestManager)
    instance.fetch_extension = mock.AsyncMock(return_value=ENTRY)  # type: ignore[method-assign]
    return instance


async def test_unstable_tag_resolves() -> None:
    found = await manager().fetch_extension_version("bluerobotics.ping", "mapmaker")
    assert found is not None and found.tag == "mapmaker"


async def test_released_tag_wins_over_unstable() -> None:
    found = await manager().fetch_extension_version("bluerobotics.ping", "1.0.0")
    assert found is not None and found.tag == "1.0.0"


async def test_latest_ignores_unstable_tags() -> None:
    assert ManifestManager.versions_from_entry(ENTRY, stable=False) == ["1.0.0"]
    found = await manager().fetch_latest_extension_version("bluerobotics.ping", stable=False)
    assert found is not None and found.tag == "1.0.0"
