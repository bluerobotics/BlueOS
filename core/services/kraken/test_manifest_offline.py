# isort: skip_file
import importlib.util
import sys
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional
from unittest import mock

import aiohttp
import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute
from loguru import logger

_KRAKEN_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(_KRAKEN_DIR))
# Root pytest also collects the other services, whose top-level `config` and
# `settings` modules would otherwise be the ones imported here.
_saved = {module_name: sys.modules.get(module_name) for module_name in ("config", "settings", "utils")}
for module_name in _saved:
    sys.modules.pop(module_name, None)

from commonwealth.settings.manager import Manager  # noqa: E402
from config import SERVICE_NAME  # noqa: E402
from kraken import Kraken  # noqa: E402
from manifest import ManifestManager  # noqa: E402
from manifest.exceptions import ManifestBackendOffline  # noqa: E402
from manifest.models import RepositoryEntry  # noqa: E402
from settings import ExtensionSettings, ManifestSettings, SettingsV2  # noqa: E402

importlib.import_module("extension.extension")

for module_name, module in _saved.items():
    if module is not None:
        sys.modules[module_name] = module
    else:
        sys.modules.pop(module_name, None)

pytestmark = pytest.mark.asyncio

REAL_FETCH_MANIFEST_DATA = ManifestManager._fetch_manifest_data

GOOD_URL = "https://good.example/manifest.json"
BAD_URL = "https://bad.example/manifest.json"


def make_entry(identifier: str) -> RepositoryEntry:
    return RepositoryEntry(
        identifier=identifier,
        name=identifier,
        website="https://example.com",
        docker=f"example/{identifier}",
        description="",
    )


async def fetch_manifest_data(_self: Any, url: str) -> List[RepositoryEntry]:
    if url == GOOD_URL:
        return [make_entry("good")]
    raise ManifestBackendOffline("Unable to fetch manifest, backend is offline") from aiohttp.ClientConnectionError()


@pytest.fixture(name="manager")
def manager_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ManifestManager:
    settings_manager = Manager(SERVICE_NAME, SettingsV2, config_folder=tmp_path)
    monkeypatch.setattr(ManifestManager, "_manager", settings_manager)
    monkeypatch.setattr(ManifestManager, "_settings", settings_manager.settings)
    monkeypatch.setattr(ManifestManager, "_instance", None)
    monkeypatch.setattr(ManifestManager, "_fetch_manifest_data", fetch_manifest_data)
    return ManifestManager.instance()


def set_sources(*urls: str) -> None:
    ManifestManager._settings.manifests = [
        ManifestSettings(
            identifier=f"source-{index}", enabled=True, priority=index, factory=False, name=f"source-{index}", url=url
        )
        for index, url in enumerate(urls)
    ]


async def test_fetch_consolidated_raises_when_every_source_fails(manager: ManifestManager) -> None:
    set_sources(BAD_URL, BAD_URL + "?2")

    with pytest.raises(ManifestBackendOffline):
        await manager.fetch_consolidated()


async def test_fetch_consolidated_keeps_good_source_when_another_fails(manager: ManifestManager) -> None:
    set_sources(BAD_URL, GOOD_URL)

    entries = await manager.fetch_consolidated()

    assert [entry.identifier for entry in entries] == ["good"]


async def test_fetch_consolidated_without_sources_is_empty(manager: ManifestManager) -> None:
    set_sources()

    assert await manager.fetch_consolidated() == []


class FakeDownload:
    def __init__(self, online: bool) -> None:
        self.online = online
        self.status = 200

    async def __aenter__(self) -> "FakeDownload":
        if not self.online:
            raise aiohttp.ClientConnectionError()
        return self

    async def __aexit__(self, *_: Any) -> None:
        return None

    async def json(self, **_: Any) -> List[Dict[str, str]]:
        return [make_entry("good").dict()]


class FakeSession:
    online = False

    def __init__(self, *_: Any, **__: Any) -> None:
        pass

    async def __aenter__(self) -> "FakeSession":
        return self

    async def __aexit__(self, *_: Any) -> None:
        return None

    def get(self, *_: Any, **__: Any) -> FakeDownload:
        return FakeDownload(FakeSession.online)


async def test_catalog_is_served_when_the_source_comes_back(
    manager: ManifestManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The real download and cache code runs here, with the network replaced.
    monkeypatch.setattr(ManifestManager, "_fetch_manifest_data", REAL_FETCH_MANIFEST_DATA)
    monkeypatch.setattr(aiohttp, "ClientSession", FakeSession)
    monkeypatch.setattr(FakeSession, "online", False)
    set_sources("https://recover.example/manifest.json")

    with pytest.raises(ManifestBackendOffline):
        await manager.fetch_consolidated()
    monkeypatch.setattr(FakeSession, "online", True)

    assert [entry.identifier for entry in await manager.fetch_consolidated()] == ["good"]


async def test_fetch_without_data_does_not_raise(manager: ManifestManager) -> None:
    set_sources(BAD_URL)

    manifests = await manager.fetch(fetch_data=False)

    assert [manifest.url for manifest in manifests] == [BAD_URL]


def load_router(relative_path: str, extra_modules: Optional[Dict[str, Any]] = None) -> Any:
    # Loading by path skips the `api` package, whose import starts the whole service.
    name = "kraken_router_" + relative_path.replace("/", "_").removesuffix(".py")
    spec = importlib.util.spec_from_file_location(name, _KRAKEN_DIR / relative_path)
    assert spec is not None and spec.loader is not None
    router = importlib.util.module_from_spec(spec)
    # The root test environment installs neither fastapi_versioning nor python-multipart.
    versioning = mock.Mock(versioned_api_route=lambda *_: APIRoute)
    modules = {name: router, "fastapi_versioning": versioning, **(extra_modules or {})}
    with mock.patch.dict(sys.modules, modules), mock.patch("fastapi.dependencies.utils.check_file_field"):
        spec.loader.exec_module(router)
    return router


CATALOG_ROUTES = [
    ("v2", "fetch_consolidated"),
    ("v2", "fetch"),
    ("v1", "fetch_manifest"),
]


@pytest.mark.usefixtures("manager")
@pytest.mark.parametrize("api_version, route", CATALOG_ROUTES)
async def test_catalog_routes_answer_502_when_every_source_fails(api_version: str, route: str) -> None:
    set_sources(BAD_URL)
    v2_router = load_router("api/v2/routers/manifest.py")
    router = v2_router
    if api_version == "v1":
        stubs = {name: mock.Mock() for name in ("api", "api.v2", "api.v2.routers")}
        container = mock.Mock(container_to_http_exception=lambda endpoint: endpoint)
        router = load_router(
            "api/v1/routers/index.py",
            {**stubs, "api.v2.routers.manifest": v2_router, "api.v2.routers.container": container},
        )

    with pytest.raises(HTTPException) as error:
        await getattr(router, route)()

    assert error.value.status_code == 502


EXTENSION_ROUTES = [
    ("v2", "install_by_identifier", {"identifier": "org.ext"}),
    ("v2", "install_by_identifier_and_tag", {"identifier": "org.ext", "tag": "1.0"}),
    ("v2", "update_to_latest", {"identifier": "org.ext"}),
    ("v2", "update_to_tag", {"identifier": "org.ext", "tag": "1.0"}),
    ("v1", "update_extension", {"extension_identifier": "org.ext", "new_version": "1.0"}),
]


@pytest.mark.usefixtures("manager")
@pytest.mark.parametrize("api_version, route, arguments", EXTENSION_ROUTES)
async def test_extension_routes_answer_502_when_every_source_fails(
    api_version: str, route: str, arguments: Dict[str, str]
) -> None:
    set_sources(BAD_URL)
    v2_router = load_router("api/v2/routers/extension.py")
    router = v2_router
    if api_version == "v1":
        stubs = {name: mock.Mock() for name in ("api", "api.v2", "api.v2.routers")}
        router = load_router("api/v1/routers/extension.py", {**stubs, "api.v2.routers.extension": v2_router})

    with pytest.raises(HTTPException) as error:
        await getattr(router, route)(**arguments)

    assert error.value.status_code == 502


@pytest.fixture(name="warning_log")
def warning_log_fixture() -> Generator[List[str], None, None]:
    messages: List[str] = []
    handler_id = logger.add(lambda message: messages.append(str(message)), level="WARNING")
    yield messages
    logger.remove(handler_id)


async def test_dead_extension_still_starts_when_every_source_fails(
    manager: ManifestManager, warning_log: List[str]
) -> None:
    set_sources(BAD_URL)
    settings = ExtensionSettings(
        identifier="org.ext", name="Ext", docker="example/ext", tag="1.0.0", permissions="{}", enabled=True,
        user_permissions="",
    )  # fmt: skip
    kraken = mock.Mock()
    kraken._extension_start_try_valid.return_value = True
    kraken.manifest = manager
    extension_class = mock.Mock()
    extension_class._fetch_settings.return_value = [settings]
    extension_class.return_value.start = mock.AsyncMock()
    with (
        mock.patch("kraken.ContainerManager.get_running_containers", mock.AsyncMock(return_value=[])),
        mock.patch("kraken.Extension", extension_class),
    ):
        await Kraken.init_dead_extensions(kraken)

    assert any("Could not fetch manifest since the backend is offline" in message for message in warning_log)
    extension_class.return_value.start.assert_awaited_once()
    # the extension starts from the tag in its settings, with no digest from the catalog
    assert extension_class.call_args.args[1] is None
