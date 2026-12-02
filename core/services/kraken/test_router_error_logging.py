# isort: skip_file
import asyncio
import importlib.util
import io
import json
import sys
from pathlib import Path
from typing import Any, Dict, Iterator, List, MutableMapping, Tuple, Type
from unittest import mock

import pytest

_KRAKEN_DIR = str(Path(__file__).resolve().parent)
sys.path.insert(0, _KRAKEN_DIR)
# Root pytest also collects the other services, whose top-level `config` and
# `settings` modules would otherwise be the ones imported here. Another test of this
# folder may also have put a `fastapi_versioning` stub in place that ignores `route_class`.
_MODULE_NAMES = ("config", "settings", "utils", "fastapi_versioning")
_saved = {module_name: sys.modules.get(module_name) for module_name in _MODULE_NAMES}
for module_name in _MODULE_NAMES:
    sys.modules.pop(module_name, None)

from commonwealth.utils.apis import GenericErrorHandlingRoute  # noqa: E402
from commonwealth.utils.logs import exception_to_text  # noqa: E402
from fastapi import APIRouter, FastAPI  # noqa: E402
from fastapi.dependencies import utils as fastapi_dependencies_utils  # noqa: E402
from fastapi.routing import APIRoute  # noqa: E402
from loguru import logger  # noqa: E402
from starlette.datastructures import UploadFile  # noqa: E402

# Without the real fastapi_versioning, test_router_keeps_its_api_version checks this local stub, so it catches only a
# wrong major or minor in the router.
try:
    import fastapi_versioning  # noqa: F401  # pylint: disable=unused-import
except ImportError:  # the root test environment does not carry the kraken service dependencies

    def _versioned_api_route(major: int = 1, minor: int = 0, route_class: Type[APIRoute] = APIRoute) -> Type[APIRoute]:
        class VersionedAPIRoute(route_class):  # type: ignore[valid-type, misc]
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                super().__init__(*args, **kwargs)
                self.endpoint._api_version = (major, minor)  # type: ignore[attr-defined]

        return VersionedAPIRoute

    sys.modules["fastapi_versioning"] = mock.Mock(versioned_api_route=_versioned_api_route)


def _load_router(version: str, name: str) -> Any:
    # Loaded by path because importing the `api` package would start the whole service.
    spec = importlib.util.spec_from_file_location(
        f"kraken_{name}_router_{version}", Path(_KRAKEN_DIR) / f"api/{version}/routers/{name}.py"
    )
    router = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(router)  # type: ignore[union-attr]
    return router


# The extension router declares UploadFile parameters, and FastAPI refuses them without python-multipart.
# FastAPI 0.105 checks with check_file_field and 0.125 with ensure_multipart_is_installed: patch both to load on each.
with mock.patch.object(fastapi_dependencies_utils, "check_file_field", lambda *_: None, create=True), mock.patch.object(
    fastapi_dependencies_utils, "ensure_multipart_is_installed", lambda *_: None, create=True
):
    v2_container = _load_router("v2", "container")
    v2_extension = _load_router("v2", "extension")
    v2_index = _load_router("v2", "index")
    v2_jobs = _load_router("v2", "jobs")
    v2_manifest = _load_router("v2", "manifest")
    # The v1 routers import these two v2 modules by their package name.
    _v2_modules = {
        "api.v2.routers.container": v2_container,
        "api.v2.routers.extension": v2_extension,
        "api.v2.routers.manifest": v2_manifest,
    }
    with mock.patch.dict(sys.modules, _v2_modules):
        v1_extension = _load_router("v1", "extension")
        v1_index = _load_router("v1", "index")

for module_name, module in _saved.items():
    if module is not None:
        sys.modules[module_name] = module
    else:
        sys.modules.pop(module_name, None)

ROUTERS = {
    "v1 extension": v1_extension.extension_router_v1,
    "v1 index": v1_index.index_router_v1,
    "v2 container": v2_container.container_router_v2,
    "v2 extension": v2_extension.extension_router_v2,
    "v2 index": v2_index.index_router_v2,
    "v2 jobs": v2_jobs.jobs_router_v2,
    "v2 manifest": v2_manifest.manifest_router_v2,
}


VERSIONS = {name: (int(name[1]), 0) for name in ROUTERS}


def call(app: FastAPI, path: str) -> Tuple[int, Dict[str, Any]]:
    sent: List[MutableMapping[str, Any]] = []

    async def receive() -> Dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: MutableMapping[str, Any]) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "method": "POST",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": [],
        "server": ("test", 80),
        "client": ("test", 1),
        "scheme": "http",
        "http_version": "1.1",
        "root_path": "",
        "app": app,
    }
    asyncio.run(app(scope, receive, send))
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return sent[0]["status"], json.loads(body)


def app_with_route(router: APIRouter, path: str, endpoint: Any) -> FastAPI:
    # A new router that takes the route class of the real one: the real routers need a manager to answer.
    test_router = APIRouter(route_class=router.route_class)
    test_router.post(path)(endpoint)
    app = FastAPI()
    app.include_router(test_router)
    return app


@pytest.fixture(name="error_records")
def error_records_fixture() -> Iterator[List[Any]]:
    # init_logger sets this patcher in the service; the traceback text reaches record["message"] only with it.
    logger.configure(patcher=exception_to_text)
    records: List[Any] = []
    sink_id = logger.add(records.append, level="ERROR")
    yield records
    logger.remove(sink_id)
    logger.configure(patcher=lambda _record: None)


@pytest.mark.parametrize("router", ROUTERS.values(), ids=ROUTERS.keys())
def test_router_route_class_has_the_generic_error_route(router: APIRouter) -> None:
    assert GenericErrorHandlingRoute in router.route_class.__mro__


@pytest.mark.parametrize("name", ROUTERS.keys())
def test_router_keeps_its_api_version(name: str) -> None:
    async def route() -> None:
        return None

    test_router = APIRouter(route_class=ROUTERS[name].route_class)
    test_router.get("/version")(route)

    assert route._api_version == VERSIONS[name]  # type: ignore[attr-defined]


@pytest.mark.parametrize("router", ROUTERS.values(), ids=ROUTERS.keys())
def test_unexpected_error_in_a_route_is_logged_and_answers_500(router: APIRouter, error_records: List[Any]) -> None:
    async def failing_route() -> None:
        raise RuntimeError("boom")

    # The wrapper of the routers turns the unexpected error into an HTTPException(500).
    app = app_with_route(router, "/failing", v2_jobs.jobs_to_http_exception(failing_route))
    status_code, body = call(app, "/failing")

    assert (status_code, body) == (500, {"detail": "boom"})
    assert len(error_records) == 1
    assert "POST /failing" in error_records[0].record["message"].splitlines()[0]
    assert "RuntimeError: boom" in error_records[0].record["message"]


def test_upload_route_unexpected_error_writes_one_error_record_that_names_the_route(error_records: List[Any]) -> None:
    async def upload() -> Any:
        # The real endpoint behind the real wrapper. The multipart parsing of the request is not under test.
        file = UploadFile(file=io.BytesIO(b"TAR-CONTENT"), filename="extension.tar")
        return await v2_extension.upload_tar_file(file)

    app = app_with_route(ROUTERS["v2 extension"], "/extension/upload", upload)
    with mock.patch.object(v2_extension.Extension, "load_image_from_tar", side_effect=RuntimeError("load failed")):
        status_code, body = call(app, "/extension/upload")

    assert (status_code, body) == (500, {"detail": "load failed"})
    assert len(error_records) == 1
    message = error_records[0].record["message"]
    assert "POST /extension/upload" in message.splitlines()[0]
    assert "RuntimeError: load failed" in message
    assert "TAR-CONTENT" not in message


@pytest.mark.parametrize("router", ROUTERS.values(), ids=ROUTERS.keys())
def test_expected_error_of_a_wrapper_writes_no_error_record(router: APIRouter, error_records: List[Any]) -> None:
    async def not_found() -> None:
        raise v2_jobs.JobNotFound("job")

    app = app_with_route(router, "/missing", v2_jobs.jobs_to_http_exception(not_found))
    status_code, _ = call(app, "/missing")

    assert status_code == 404
    assert not error_records
