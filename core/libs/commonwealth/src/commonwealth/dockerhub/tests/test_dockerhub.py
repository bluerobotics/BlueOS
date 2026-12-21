import asyncio
import socket
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from commonwealth.dockerhub.client import DockerHubRegistryClient
from commonwealth.dockerhub.exceptions import ManifestNotFound, RegistryError
from commonwealth.dockerhub.http import is_name_resolution_error
from commonwealth.dockerhub.reference import (
    ImageReference,
    linux_platform_name,
    parse_image_reference,
)

_MANIFEST = {
    "schemaVersion": 2,
    "mediaType": "application/vnd.docker.distribution.manifest.v2+json",
}
_Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


def test_parse_docker_hub_repository() -> None:
    parsed = parse_image_reference("bluerobotics/blueos-ping-viewer-next:1.0.0-beta.26")

    assert parsed.registry == "https://registry-1.docker.io"
    assert parsed.repository == "bluerobotics/blueos-ping-viewer-next"
    assert parsed.reference == "1.0.0-beta.26"


def test_parse_official_image_uses_library_namespace() -> None:
    parsed = parse_image_reference("ubuntu:22.04")

    assert parsed.repository == "library/ubuntu"
    assert parsed.reference == "22.04"


def test_parse_docker_hub_host_prefixes() -> None:
    names = (
        "docker.io/bluerobotics/blueos-core:master",
        "index.docker.io/bluerobotics/blueos-core:master",
        "registry-1.docker.io/bluerobotics/blueos-core:master",
    )

    for name in names:
        parsed = parse_image_reference(name)
        assert parsed.registry == "https://registry-1.docker.io"
        assert parsed.repository == "bluerobotics/blueos-core"
        assert parsed.reference == "master"


def test_parse_rejects_other_registries() -> None:
    with pytest.raises(RegistryError):
        parse_image_reference("ghcr.io/org/image:tag")
    with pytest.raises(RegistryError):
        parse_image_reference("localhost:5000/foo/bar:latest")


def test_parse_digest_reference() -> None:
    parsed = parse_image_reference("ubuntu:22.04@sha256:abc")

    assert parsed.repository == "library/ubuntu"
    assert parsed.reference == "sha256:abc"


def test_parse_digest_joined_with_a_colon() -> None:
    parsed = parse_image_reference("bluerobotics/blueos-core:sha256:abc")

    assert parsed.registry == "https://registry-1.docker.io"
    assert parsed.repository == "bluerobotics/blueos-core"
    assert parsed.reference == "sha256:abc"


def test_parse_rejects_a_tag_that_contains_a_colon() -> None:
    with pytest.raises(RegistryError):
        parse_image_reference("org/app:notadigest:abc")


def test_parse_rejects_empty_repository() -> None:
    with pytest.raises(RegistryError):
        parse_image_reference("docker.io/:tag")


@asynccontextmanager
async def _patched_registry(monkeypatch: pytest.MonkeyPatch, handler: _Handler) -> AsyncIterator[str]:
    app = web.Application()
    app.router.add_route("GET", "/{tail:.*}", handler)
    async with TestServer(app) as server:
        base = str(server.make_url("/")).rstrip("/")

        def parse(value: str) -> ImageReference:
            parsed = parse_image_reference(value)
            return ImageReference(registry=base, repository=parsed.repository, reference=parsed.reference)

        monkeypatch.setattr("commonwealth.dockerhub.client.parse_image_reference", parse)
        yield base


@pytest.mark.asyncio
async def test_linux_manifests_follows_bearer_auth_and_same_origin_redirect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, str | None]] = []
    challenge = {"header": ""}

    async def handle(request: web.Request) -> web.Response:
        calls.append((request.path, request.headers.get("Authorization")))
        if request.path == "/token":
            return web.json_response({"token": "secret-token"})
        if request.headers.get("Authorization") != "Bearer secret-token":
            return web.Response(status=401, headers={"WWW-Authenticate": challenge["header"]})
        if request.path.endswith("/manifests/1.0"):
            return web.Response(status=302, headers={"Location": "/v2/org/app/manifests/sha256:abc"})
        return web.json_response(_MANIFEST)

    async with _patched_registry(monkeypatch, handle) as base:
        challenge["header"] = f'Bearer realm="{base}/token",service="registry.test",scope="repository:org/app:pull"'
        async with DockerHubRegistryClient() as client:
            resolved = await client.linux_manifests("org/app:1.0")

    assert resolved == [(None, _MANIFEST)]
    assert calls == [
        ("/v2/org/app/manifests/1.0", None),
        ("/token", None),
        ("/v2/org/app/manifests/1.0", "Bearer secret-token"),
        ("/v2/org/app/manifests/sha256:abc", "Bearer secret-token"),
    ]


@pytest.mark.asyncio
async def test_missing_manifest_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    async def handle(_request: web.Request) -> web.Response:
        return web.Response(status=404)

    async with _patched_registry(monkeypatch, handle):
        async with DockerHubRegistryClient() as client:
            with pytest.raises(ManifestNotFound):
                await client.linux_manifests("org/app:missing")


@pytest.mark.asyncio
async def test_linux_manifests_walks_index_and_skips_other_platforms(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    arm = {"schemaVersion": 2, "config": {"digest": "sha256:arm-config"}}
    arm64 = {"schemaVersion": 2, "config": {"digest": "sha256:arm64-config"}}
    amd64 = {"schemaVersion": 2, "config": {"digest": "sha256:amd64-config"}}
    children = {"sha256:arm": arm, "sha256:arm64": arm64, "sha256:amd64": amd64}
    index = {
        "schemaVersion": 2,
        "mediaType": "application/vnd.oci.image.index.v1+json",
        "manifests": [
            {
                "mediaType": "application/vnd.oci.image.manifest.v1+json",
                "digest": "sha256:arm",
                "platform": {"architecture": "arm", "os": "linux", "variant": "v7"},
            },
            {
                "mediaType": "application/vnd.oci.image.manifest.v1+json",
                "digest": "sha256:arm64",
                "platform": {"architecture": "arm64", "os": "linux"},
            },
            {
                "mediaType": "application/vnd.oci.image.manifest.v1+json",
                "digest": "sha256:amd64",
                "platform": {"architecture": "amd64", "os": "linux"},
            },
            {
                "mediaType": "application/vnd.oci.image.manifest.v1+json",
                "digest": "sha256:attestation",
                "platform": {"architecture": "unknown", "os": "unknown"},
                "annotations": {
                    "vnd.docker.reference.digest": "sha256:arm",
                    "vnd.docker.reference.type": "attestation-manifest",
                },
            },
            {
                "mediaType": "application/vnd.oci.image.manifest.v1+json",
                "digest": "sha256:windows",
                "platform": {"architecture": "amd64", "os": "windows"},
            },
            {"platform": {"architecture": "amd64", "os": "linux"}},
            "not-a-descriptor",
        ],
    }
    calls: list[str] = []

    async def handle(request: web.Request) -> web.Response:
        calls.append(request.path)
        if request.path.endswith("/manifests/master"):
            return web.json_response(index)
        digest = request.path.rsplit("/", 1)[-1]
        return web.json_response(children[digest])

    async with _patched_registry(monkeypatch, handle):
        async with DockerHubRegistryClient() as client:
            resolved = await client.linux_manifests("bluerobotics/blueos-core:master")

    assert resolved == [("arm/v7", arm), ("arm64", arm64), ("amd64", amd64)]
    assert calls[0] == "/v2/bluerobotics/blueos-core/manifests/master"
    assert sorted(calls[1:]) == [
        "/v2/bluerobotics/blueos-core/manifests/sha256:amd64",
        "/v2/bluerobotics/blueos-core/manifests/sha256:arm",
        "/v2/bluerobotics/blueos-core/manifests/sha256:arm64",
    ]


@pytest.mark.asyncio
async def test_linux_manifests_returns_empty_when_index_has_no_linux_images(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    async def handle(request: web.Request) -> web.Response:
        calls.append(request.path)
        return web.json_response(
            {
                "schemaVersion": 2,
                "mediaType": "application/vnd.oci.image.index.v1+json",
                "manifests": [
                    {
                        "digest": "sha256:attestation",
                        "platform": {"architecture": "unknown", "os": "unknown"},
                        "annotations": {"vnd.docker.reference.type": "attestation-manifest"},
                    }
                ],
            }
        )

    async with _patched_registry(monkeypatch, handle):
        async with DockerHubRegistryClient() as client:
            resolved = await client.linux_manifests("org/app:1.0")

    assert resolved == []
    assert calls == ["/v2/org/app/manifests/1.0"]


@pytest.mark.asyncio
@pytest.mark.parametrize("image", ["org/app@sha256:abc", "org/app:sha256:abc"])
async def test_linux_manifests_requests_a_digest_unchanged(monkeypatch: pytest.MonkeyPatch, image: str) -> None:
    calls: list[str] = []

    async def handle(request: web.Request) -> web.Response:
        calls.append(request.path)
        return web.json_response(_MANIFEST)

    async with _patched_registry(monkeypatch, handle):
        async with DockerHubRegistryClient() as client:
            resolved = await client.linux_manifests(image)

    assert resolved == [(None, _MANIFEST)]
    assert calls == ["/v2/org/app/manifests/sha256:abc"]


@pytest.mark.asyncio
async def test_linux_manifests_fetches_platforms_concurrently(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release = asyncio.Event()
    started = 0
    children = {
        "sha256:arm": {"schemaVersion": 2, "config": {"digest": "sha256:arm-config"}},
        "sha256:arm64": {
            "schemaVersion": 2,
            "config": {"digest": "sha256:arm64-config"},
        },
        "sha256:amd64": {
            "schemaVersion": 2,
            "config": {"digest": "sha256:amd64-config"},
        },
    }
    index = {
        "schemaVersion": 2,
        "manifests": [
            {
                "digest": "sha256:arm",
                "platform": {"architecture": "arm", "os": "linux", "variant": "v7"},
            },
            {
                "digest": "sha256:arm64",
                "platform": {"architecture": "arm64", "os": "linux"},
            },
            {
                "digest": "sha256:amd64",
                "platform": {"architecture": "amd64", "os": "linux"},
            },
        ],
    }

    async def handle(request: web.Request) -> web.Response:
        nonlocal started
        if request.path.endswith("/manifests/1.0"):
            return web.json_response(index)
        started += 1
        if started == len(children):
            release.set()
        await release.wait()
        return web.json_response(children[request.path.rsplit("/", 1)[-1]])

    async with _patched_registry(monkeypatch, handle):
        async with DockerHubRegistryClient() as client:
            resolved = await asyncio.wait_for(client.linux_manifests("org/app:1.0"), timeout=2)

    assert started == len(children)
    assert [name for name, _manifest in resolved] == ["arm/v7", "arm64", "amd64"]


def test_name_resolution_error_follows_registry_cause() -> None:
    try:
        raise RegistryError("Registry request failed") from socket.gaierror(-3, "Temporary failure in name resolution")
    except RegistryError as error:
        assert is_name_resolution_error(error)


@pytest.mark.asyncio
async def test_redirect_does_not_send_token_to_a_later_cdn_hop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry_calls: list[str | None] = []
    cdn_calls: list[tuple[str, str | None]] = []
    challenge = {"header": ""}

    async def registry_handle(request: web.Request) -> web.Response:
        registry_calls.append(request.headers.get("Authorization"))
        if request.path == "/token":
            return web.json_response({"token": "secret-token"})
        if request.headers.get("Authorization") != "Bearer secret-token":
            return web.Response(status=401, headers={"WWW-Authenticate": challenge["header"]})
        return web.Response(status=302, headers={"Location": cdn["base"] + "/layer"})

    async def cdn_handle(request: web.Request) -> web.Response:
        cdn_calls.append((request.path, request.headers.get("Authorization")))
        if request.path == "/layer":
            return web.Response(status=302, headers={"Location": "/layer/2"})
        return web.json_response(_MANIFEST)

    cdn_app = web.Application()
    cdn_app.router.add_route("GET", "/{tail:.*}", cdn_handle)
    cdn = {"base": ""}
    async with TestServer(cdn_app) as cdn_server:
        cdn["base"] = str(cdn_server.make_url("/")).rstrip("/")
        async with _patched_registry(monkeypatch, registry_handle) as base:
            challenge["header"] = f'Bearer realm="{base}/token",service="registry.test"'
            async with DockerHubRegistryClient() as client:
                resolved = await client.linux_manifests("org/app:1.0")

    assert resolved == [(None, _MANIFEST)]
    assert registry_calls == [None, None, "Bearer secret-token"]
    assert cdn_calls == [("/layer", None), ("/layer/2", None)]


def test_linux_platform_name_includes_variant_and_skips_attestations() -> None:
    assert linux_platform_name({"platform": {"os": "linux", "architecture": "amd64"}}) == "amd64"
    assert linux_platform_name({"platform": {"os": "linux", "architecture": "arm", "variant": "v7"}}) == "arm/v7"
    assert linux_platform_name({"platform": {"os": "unknown", "architecture": "unknown"}}) is None
    assert linux_platform_name({}) is None


@pytest.mark.asyncio
async def test_image_config_rejects_a_manifest_without_a_config_digest() -> None:
    client = DockerHubRegistryClient()
    with pytest.raises(RegistryError, match="no config blob"):
        await client.image_config("org/app:1.0", {"schemaVersion": 2})


@pytest.mark.asyncio
async def test_image_config_returns_labels_from_the_inner_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manifest = {"schemaVersion": 2, "config": {"digest": "sha256:cfg"}}
    labels = {
        "permissions": '{"camera": true}',
        "org.opencontainers.image.title": "app",
    }
    blob = {
        "os": "linux",
        "architecture": "amd64",
        "config": {"Labels": labels, "Env": ["PATH=/usr/bin"]},
    }

    async def handle(request: web.Request) -> web.Response:
        if "/blobs/" in request.path:
            return web.json_response(blob)
        return web.json_response(manifest)

    async with _patched_registry(monkeypatch, handle):
        async with DockerHubRegistryClient() as client:
            config = await client.image_config("org/app:1.0", manifest)

    assert config["config"]["Labels"] == labels
    assert "Labels" not in config


@pytest.mark.asyncio
async def test_image_config_does_not_send_the_token_to_the_blob_cdn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manifest = {"schemaVersion": 2, "config": {"digest": "sha256:cfg"}}
    blob = {"os": "linux", "architecture": "amd64"}
    registry_calls: list[str | None] = []
    cdn_calls: list[tuple[str, str | None]] = []
    challenge = {"header": ""}

    async def registry_handle(request: web.Request) -> web.Response:
        registry_calls.append(request.headers.get("Authorization"))
        if request.path == "/token":
            return web.json_response({"token": "secret-token"})
        if request.headers.get("Authorization") != "Bearer secret-token":
            return web.Response(status=401, headers={"WWW-Authenticate": challenge["header"]})
        return web.Response(status=302, headers={"Location": cdn["base"] + "/blob"})

    async def cdn_handle(request: web.Request) -> web.Response:
        cdn_calls.append((request.path, request.headers.get("Authorization")))
        return web.json_response(blob)

    cdn_app = web.Application()
    cdn_app.router.add_route("GET", "/{tail:.*}", cdn_handle)
    cdn = {"base": ""}
    async with TestServer(cdn_app) as cdn_server:
        cdn["base"] = str(cdn_server.make_url("/")).rstrip("/")
        async with _patched_registry(monkeypatch, registry_handle) as base:
            challenge["header"] = f'Bearer realm="{base}/token",service="registry.test"'
            async with DockerHubRegistryClient() as client:
                config = await client.image_config("org/app:1.0", manifest)

    assert config == blob
    assert registry_calls == [None, None, "Bearer secret-token"]
    assert cdn_calls == [("/blob", None)]
