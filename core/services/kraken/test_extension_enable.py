# isort: skip_file
import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

_KRAKEN_DIR = str(Path(__file__).resolve().parent)
sys.path.insert(0, _KRAKEN_DIR)
# Root pytest also collects the other services, whose top-level `config` and
# `settings` modules would otherwise be the ones imported here.
_saved = {module_name: sys.modules.get(module_name) for module_name in ("config", "settings", "utils")}
for module_name in _saved:
    sys.modules.pop(module_name, None)

from extension.extension import Extension  # noqa: E402
from extension.models import ExtensionSource  # noqa: E402
from harbor.exceptions import ContainerNotFound  # noqa: E402
from settings import ExtensionSettings  # noqa: E402

for module_name, module in _saved.items():
    if module is not None:
        sys.modules[module_name] = module
    else:
        sys.modules.pop(module_name, None)


pytestmark = pytest.mark.asyncio


def make_settings(tag: str, enabled: bool, identifier: str = "bluerobotics.example") -> ExtensionSettings:
    return ExtensionSettings(
        identifier=identifier,
        name="Example",
        docker="bluerobotics/example",
        tag=tag,
        permissions="{}",
        enabled=enabled,
        user_permissions="",
    )


def make_extension(tag: str) -> Extension:
    return Extension(
        ExtensionSource(
            identifier="bluerobotics.example",
            tag=tag,
            name="Example",
            docker="bluerobotics/example",
            enabled=False,
            permissions="{}",
        )
    )


async def test_enable_disables_other_tags_and_stops_their_containers() -> None:
    entries = [
        make_settings("1.0.0", enabled=True),
        make_settings("2.0.0", enabled=False),
        make_settings("1.0.0", enabled=True, identifier="bluerobotics.other"),
    ]
    other_identifier_entry = entries[2]
    with mock.patch.object(Extension, "_settings", SimpleNamespace(extensions=entries)), mock.patch.object(
        Extension, "_manager"
    ), mock.patch.object(Extension, "remove", new_callable=mock.AsyncMock) as remove:
        await make_extension("2.0.0").enable()

    enabled = {(ext.identifier, ext.tag): ext.enabled for ext in entries}
    assert enabled == {
        ("bluerobotics.example", "1.0.0"): False,
        ("bluerobotics.example", "2.0.0"): True,
        ("bluerobotics.other", "1.0.0"): True,
    }
    assert other_identifier_entry.enabled
    remove.assert_awaited_once_with(make_settings("1.0.0", False).container_name(), False)


async def test_overlapping_enables_leave_one_enabled_tag() -> None:
    entries = [make_settings("1.0.0", enabled=True), make_settings("2.0.0", enabled=False)]
    entries.append(make_settings("3.0.0", enabled=False))

    async def slow_remove(*_args: object) -> None:
        await asyncio.sleep(0)
        await asyncio.sleep(0)

    with mock.patch.object(Extension, "_settings", SimpleNamespace(extensions=entries)), mock.patch.object(
        Extension, "_manager"
    ), mock.patch.object(Extension, "remove", side_effect=slow_remove):
        await asyncio.gather(make_extension("2.0.0").enable(), make_extension("3.0.0").enable())

    assert sorted(ext.tag for ext in entries if ext.enabled) in (["2.0.0"], ["3.0.0"])


async def test_target_is_enabled_only_after_the_sibling_container_is_gone() -> None:
    entries = [make_settings("1.0.0", enabled=True), make_settings("2.0.0", enabled=False)]
    seen: list[bool] = []

    async def remove(*_args: object) -> None:
        seen.append(entries[1].enabled)

    with mock.patch.object(Extension, "_settings", SimpleNamespace(extensions=entries)), mock.patch.object(
        Extension, "_manager"
    ), mock.patch.object(Extension, "remove", side_effect=remove):
        await make_extension("2.0.0").enable()

    assert seen == [False]
    assert entries[1].enabled


async def test_failed_sibling_stop_raises_and_leaves_the_target_disabled() -> None:
    entries = [make_settings("1.0.0", enabled=True), make_settings("2.0.0", enabled=True)]
    entries.append(make_settings("3.0.0", enabled=False))

    with mock.patch.object(Extension, "_settings", SimpleNamespace(extensions=entries)), mock.patch.object(
        Extension, "_manager"
    ), mock.patch.object(Extension, "remove", side_effect=[None, RuntimeError("docker down")]):
        with pytest.raises(RuntimeError, match="docker down"):
            await make_extension("3.0.0").enable()

    assert {ext.tag: ext.enabled for ext in entries} == {"1.0.0": False, "2.0.0": True, "3.0.0": False}


async def test_enabling_the_enabled_tag_keeps_its_container() -> None:
    entries = [make_settings("1.0.0", enabled=True), make_settings("2.0.0", enabled=False)]

    with mock.patch.object(Extension, "_settings", SimpleNamespace(extensions=entries)), mock.patch.object(
        Extension, "_manager"
    ), mock.patch.object(Extension, "remove", new_callable=mock.AsyncMock) as remove:
        await make_extension("1.0.0").enable()

    remove.assert_not_awaited()
    assert {ext.tag: ext.enabled for ext in entries} == {"1.0.0": True, "2.0.0": False}


async def test_enable_succeeds_when_a_sibling_has_no_container() -> None:
    entries = [make_settings("1.0.0", enabled=True), make_settings("2.0.0", enabled=False)]

    with mock.patch.object(Extension, "_settings", SimpleNamespace(extensions=entries)), mock.patch.object(
        Extension, "_manager"
    ), mock.patch.object(Extension, "remove", side_effect=ContainerNotFound("gone")):
        await make_extension("2.0.0").enable()

    assert {ext.tag: ext.enabled for ext in entries} == {"1.0.0": False, "2.0.0": True}
