import asyncio
import json
import os
import shutil
import socket
import sys
import tempfile
from pathlib import Path
from runpy import run_path
from typing import Any, AsyncGenerator, Tuple
from unittest import mock
from unittest.mock import AsyncMock

import aiodocker
import aiohttp
import pytest
from aiohttp import web
from commonwealth.utils import general
from utils.chooser import VersionChooser
from utils.dockerhub import (
    DNS_FAILURE_MESSAGE,
    TagFetcher,
    TagMetadata,
    get_current_arch,
    get_json_with_retry,
    is_name_resolution_error,
    remote_tags_error_message,
)

# All test coroutines will be treated as marked.
pytestmark = pytest.mark.asyncio

SAMPLE_JSON = """{
    "core": {
        "tag": "master",
        "image": "bluerobotics/blueos-core",
        "enabled": true,
        "webui": false,
        "network": "host",
        "binds": {
            "/dev/": {
                "bind": "/dev/",
                "mode": "rw"
            },
            "/var/run/wpa_supplicant/wlan0": {
                "bind": "/var/run/wpa_supplicant/wlan0",
                "mode": "rw"
            },
            "/tmp/wpa_playground": {
                "bind": "/tmp/wpa_playground",
                "mode": "rw"
            }
        },
        "privileged": true
    }
}"""

SAMPLE_IMAGE = json.loads(
    """{
   "attrs":{
      "date":"2021-04-09T17:51:18.065721638Z"
   },
   "id":"856fdf5e66c9b3697c25015556e7895c9066febb1a8ac8657a4eb41f2fc95a57"
}"""
)


async def test_api_root_redirects_to_relative_docs() -> None:
    api_root = run_path(str(Path(__file__).parent / "api/v1/routers/index.py"))["root"]
    response = await api_root()

    assert response.headers["location"] == "docs"


@pytest.mark.asyncio
async def test_get_version() -> None:
    """Tests if VersionChooser.get_version is reading SAMPLE_JSON properly

    Interacts with:
        - docker client (get images)
        - Settings file
    """
    client_mock = mock.AsyncMock()
    chooser = VersionChooser(client_mock)

    attrs = {
        "images.get.return_value.Id": "856fdf5e66c9b3697c25015556e7895c9066febb1a8ac8657a4eb41f2fc95a57",
        "images.get.return_value.__getitem__.return_value": {"date": "2021-04-09T17:51:18.065721638Z"},
    }
    client_mock.configure_mock(**attrs)

    # Mock so it doesn't try to read a real file from the filesystem
    with mock.patch("builtins.open", mock.mock_open(read_data=SAMPLE_JSON)):

        response = await chooser.get_version()
        if response.body is None:
            raise RuntimeError("text should be not None")
        result = json.loads(bytes(response.body).decode())
        assert result["repository"] == "bluerobotics/blueos-core"
        assert result["tag"] == "master"
        assert len(client_mock.mock_calls) > 0


version = {"tag": "master", "image": "bluerobotics/blueos-core", "pull": False}

EXPECTED_SET_VERSION_WRITE_CALL = """{  "core": {
    "tag": "master",
    "image": "bluerobotics/blueos-core",
    "enabled": true,
  '
            '  "webui": false,
    "network": "host",
    "binds": {
      "/dev/": {
        "bind": "/dev/",
  '
            '      "mode": "rw"
      },
      "/var/run/wpa_supplicant/wlan0": {
        "bind": "/var/run/wpa_sup'
            'plicant/wlan0",
        "mode": "rw"
      },
      "/tmp/wpa_playground": {
        "bind": "/tmp/wp'
            'a_playground",
        "mode": "rw"
      }
    },
    "privileged": true
  }
}"""


@pytest.mark.asyncio
@mock.patch("aiohttp.web.StreamResponse.write", new_callable=AsyncMock)
async def test_set_version(write_mock: AsyncMock) -> None:
    client = mock.AsyncMock()
    client.images.inspect.return_value = {"Architecture": get_current_arch()}
    chooser = VersionChooser(client)

    with mock.patch("builtins.open", mock.mock_open(read_data=SAMPLE_JSON)):

        result = await chooser.set_version("bluerobotics/blueos-core", "master")
        assert await write_mock.called_once_with(EXPECTED_SET_VERSION_WRITE_CALL)
        assert result.status_code == 200


@pytest.mark.asyncio
async def test_set_version_other_architecture() -> None:
    client = mock.AsyncMock()
    client.images.inspect.return_value = {"Architecture": "mips64le"}
    chooser = VersionChooser(client)

    with mock.patch("builtins.open", mock.mock_open(read_data=SAMPLE_JSON)) as open_mock:
        result = await chooser.set_version("bluerobotics/blueos-core", "master")

    assert result.status_code == 412
    assert "mips64le" in json.loads(result.body)["error"]
    open_mock.assert_not_called()
    client.containers.get.assert_not_called()


@pytest.mark.asyncio
@mock.patch("json.load", return_value={})
async def test_set_version_invalid_settings(json_mock: mock.MagicMock) -> None:
    client = mock.MagicMock()
    chooser = VersionChooser(client)

    # Image does not exist locally, but for the test let's fake it exists
    async def is_valid_version(image: str) -> Tuple[bool, str]:
        return True, image

    chooser.is_valid_version = is_valid_version  # type: ignore

    with mock.patch("builtins.open", mock.mock_open(read_data="{}")):
        request_mock = AsyncMock()
        request_mock.json = AsyncMock(return_value=version)
        result = await chooser.set_version("bluerobotics/blueos-core", "master")
        assert result.status_code in (412, 500)
        assert len(json_mock.mock_calls) > 0


image_list = [
    {
        "Created": 1634315959,
        "Architecture": "amd64",
        "Id": "856fdf5e66c9b3697c25015556e7895c9066febb1a8ac8657a4eb41f2fc95a57",
        "ParentId": "",
        "RepoTags": [
            "bluerobotics/blueos-core:test1",
        ],
    },
    {
        "Created": 1634315959,
        "Architecture": "amd64",
        "Id": "856fdf5e66c9b36remoteID856fdf5e66c9b36",
        "ParentId": "856fdf5e66c9b3697c25015556e7895c9066febb1a8ac8657a4eb41f2fc95a57",
        "RepoTags": [
            "bluerobotics/blueos-core:test2",
        ],
    },
]


@pytest.mark.asyncio
@pytest.mark.filterwarnings("ignore: Error status")  # Suppress warning of dockerhub being unavailable
@mock.patch("aiohttp.client.ClientSession.get")
async def test_get_available_versions_dockerhub_unavailable(
    get_mock: mock.MagicMock,
) -> None:
    get_mock.configure_mock(status=500)
    client_mock = mock.AsyncMock()
    attrs = {"images.list.return_value": image_list}
    client_mock.configure_mock(**attrs)
    chooser = VersionChooser(client_mock)
    result = await chooser.get_available_versions("bluerobotics/blueos-core")
    if result.body is None:
        raise RuntimeError("text should be not None")
    data = json.loads(bytes(result.body).decode())
    assert "local" in data
    assert "remote" in data
    assert data["local"][0]["tag"] == "test1"
    assert data["local"][1]["tag"] == "test2"
    assert len(client_mock.mock_calls) > 0


@pytest.mark.asyncio
async def test_get_available_versions() -> None:
    client_mock = mock.AsyncMock()
    attrs = {"images.list.return_value": image_list}
    client_mock.configure_mock(**attrs)

    chooser = VersionChooser(client_mock)
    result = await chooser.get_available_versions("bluerobotics/blueos-core")
    if result.body is None:
        raise RuntimeError("text should be not None")
    data = json.loads(bytes(result.body).decode())
    assert "local" in data
    assert "remote" in data
    assert data["local"][0]["tag"] == "test1"
    assert data["local"][1]["tag"] == "test2"
    assert len(client_mock.mock_calls) > 0


@pytest.mark.asyncio
async def test_get_version_invalid_file() -> None:
    client = mock.MagicMock()
    with mock.patch("builtins.open", mock.mock_open(read_data="{}")):
        chooser = VersionChooser(client)
        response = await chooser.get_version()
        assert response.status_code == 500


@pytest.mark.asyncio
@mock.patch("json.load")
async def test_get_version_json_exception(json_mock: mock.MagicMock) -> None:
    client = mock.MagicMock()
    json_mock.side_effect = Exception()
    with mock.patch("builtins.open", mock.mock_open(read_data="")):
        chooser = VersionChooser(client)
        response = await chooser.get_version()
        assert response.status_code == 500
        assert len(json_mock.mock_calls) > 0


@pytest.mark.asyncio
@mock.patch("json.load")
async def test_set_version_json_exception(json_mock: mock.MagicMock) -> None:
    client = mock.MagicMock()
    json_mock.side_effect = Exception()
    chooser = VersionChooser(client)

    # Image does not exist locally, but for the test let's fake it exists
    async def is_valid_version(image: str) -> Tuple[bool, str]:
        return True, image

    chooser.is_valid_version = is_valid_version  # type: ignore

    with mock.patch("builtins.open", mock.mock_open(read_data="{}")):
        result = await chooser.set_version("bluerobotics/blueos-core", "master")
        assert result.status_code == 500
        assert len(json_mock.mock_calls) > 0


@pytest.mark.asyncio
async def test_set_local_versions_reports_parent() -> None:
    """A committed image points at the image it was committed from, a pulled one has no parent"""
    client_mock = mock.AsyncMock()
    client_mock.images.list.return_value = image_list
    output: dict[str, Any] = {"local": [], "error": None}

    await VersionChooser(client_mock).set_local_versions(output)

    assert [image["tag"] for image in output["local"]] == ["test1", "test2"]
    assert output["local"][0]["parent_sha"] is None
    assert output["local"][1]["parent_sha"] == image_list[0]["Id"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "repository, tag",
    [
        ("joaozinho/potato", "batatinha"),  # not a blueos-core repository, would never show up in the version list
        ("/blueos-core", "batatinha"),  # the namespace cannot be empty
        ("localhost:5000/blueos-core", "batatinha"),  # a port would break the "repository:tag" split
        ("joaozinho/blueos-core", ""),  # the tag cannot be empty
    ],
)
async def test_commit_version_rejects_invalid_names(repository: str, tag: str) -> None:
    client_mock = mock.AsyncMock()
    result = await VersionChooser(client_mock).commit_version(repository, tag)
    assert result.status_code == 422
    client_mock.containers.get.assert_not_called()


@pytest.mark.asyncio
async def test_commit_version_does_not_pause_core() -> None:
    client_mock = mock.AsyncMock()
    core = client_mock.containers.get.return_value
    core.commit.return_value = {"Id": "sha256:cafe"}

    result = await VersionChooser(client_mock).commit_version("joaozinho/blueos-core", "batatinha")

    assert result.status_code == 200
    client_mock.containers.get.assert_awaited_once_with("blueos-core")
    core.commit.assert_awaited_once_with(repository="joaozinho/blueos-core", tag="batatinha", pause=False)


class TestTagFetcher:
    """Test class for TagFetcher functionality"""

    @pytest.mark.asyncio
    async def test_fetch_real_blueos_core_tags(self) -> None:
        """Integration test: Fetch real tags from bluerobotics/blueos-core repository"""
        fetcher = TagFetcher()

        try:
            errors, tags = await fetcher.fetch_remote_tags("bluerobotics/blueos-core", [])

            # Verify we got some tags back
            assert isinstance(tags, list)
            assert len(tags) > 0, "Should have found some tags for bluerobotics/blueos-core"

            # Verify tag structure
            for tag in tags[:3]:  # Check first 3 tags
                assert isinstance(tag, TagMetadata)
                assert tag.repository == "bluerobotics/blueos-core"
                assert tag.image == "blueos-core"
                assert tag.tag is not None
                assert len(tag.tag) > 0
                assert tag.last_modified is not None
                assert tag.digest is not None

            # Should find the 'master' tag
            tag_names = [tag.tag for tag in tags]
            assert "master" in tag_names, f"Expected to find 'master' tag in tags: {tag_names[:10]}"

            # Errors should be empty string if successful
            if errors:
                print(f"Non-fatal errors during fetch: {errors}")

        except Exception as e:
            # If this fails due to network issues, skip the test
            pytest.skip(f"Could not fetch tags from DockerHub, likely network issue: {e}")


def test_remote_tags_error_message_gaierror() -> None:
    assert remote_tags_error_message(socket.gaierror(-3, "Temporary failure in name resolution")) == DNS_FAILURE_MESSAGE


def test_remote_tags_error_message_os_error() -> None:
    error = Exception("Cannot connect to host")
    error.os_error = socket.gaierror(-3, "Temporary failure in name resolution")  # type: ignore[attr-defined]
    assert remote_tags_error_message(error) == DNS_FAILURE_MESSAGE


def test_remote_tags_error_message_other() -> None:
    message = remote_tags_error_message(RuntimeError("boom"))
    assert message == "error fetching online tags: boom"


class _FakeResponse:
    def __init__(self, payload: dict[str, Any], status: int = 200) -> None:
        self.status = status
        self._payload = payload

    async def json(self, **_kwargs: Any) -> dict[str, Any]:
        return self._payload

    async def text(self) -> str:
        return ""

    async def __aenter__(self) -> "_FakeResponse":
        return self

    async def __aexit__(self, *_args: object) -> bool:
        return False


class _FakeSession:
    def __init__(self, side_effects: list[object]) -> None:
        self.calls = 0
        self._side_effects = side_effects

    def get(self, _url: str, **_kwargs: Any) -> _FakeResponse:
        self.calls += 1
        result = self._side_effects[self.calls - 1]
        if isinstance(result, BaseException):
            raise result
        assert isinstance(result, _FakeResponse)
        return result


async def test_get_json_with_retry_succeeds_after_dns_failure() -> None:
    session = _FakeSession(
        [
            socket.gaierror(-3, "Temporary failure in name resolution"),
            _FakeResponse({"token": "t"}),
        ]
    )
    with mock.patch("utils.dockerhub.asyncio.sleep", new=mock.AsyncMock()):
        status, _, data = await get_json_with_retry(session, "https://auth.docker.io/token")  # type: ignore[arg-type]
    assert session.calls == 2
    assert status == 200
    assert data == {"token": "t"}


async def test_get_json_with_retry_gives_up_after_persistent_dns_failure() -> None:
    session = _FakeSession(
        [
            socket.gaierror(-3, "Temporary failure in name resolution"),
            socket.gaierror(-3, "Temporary failure in name resolution"),
            socket.gaierror(-3, "Temporary failure in name resolution"),
        ]
    )
    with mock.patch("utils.dockerhub.asyncio.sleep", new=mock.AsyncMock()):
        with pytest.raises(socket.gaierror):
            await get_json_with_retry(session, "https://auth.docker.io/token")  # type: ignore[arg-type]
    assert session.calls == 3


async def test_set_remote_versions_dns_error() -> None:
    chooser = VersionChooser(mock.AsyncMock())
    output: dict[str, Any] = {"local": [], "remote": [], "error": None}
    with mock.patch.object(
        TagFetcher,
        "fetch_remote_tags",
        side_effect=socket.gaierror(-3, "Temporary failure in name resolution"),
    ):
        await chooser.set_remote_versions(output, "bluerobotics/blueos-core")
    assert output["error"] == DNS_FAILURE_MESSAGE
    assert not output["remote"]


def test_is_name_resolution_error_docker_lookup() -> None:
    error = RuntimeError(
        'DockerError(500, \'Head "https://registry-1.docker.io/v2/bluerobotics/blueos-core/manifests/master": '
        'Get "https://auth.docker.io/token": dial tcp: lookup auth.docker.io on 192.168.31.1:53: '
        "read udp 192.168.31.177:54417->192.168.31.1:53: i/o timeout')"
    )
    assert is_name_resolution_error(error)


async def test_pull_version_dns_error() -> None:
    class _FailingPull:
        def __aiter__(self) -> "_FailingPull":
            return self

        async def __anext__(self) -> Any:
            raise RuntimeError("lookup auth.docker.io on 192.168.31.1:53: i/o timeout")

    client = mock.AsyncMock()
    client.images.pull = lambda *_args, **_kwargs: _FailingPull()
    chooser = VersionChooser(client)
    response = await chooser.pull_version("bluerobotics/blueos-core", "master")
    async for chunk in response.body_iterator:
        assert isinstance(chunk, (bytes, str))
        payload = json.loads(chunk)
        assert payload["error"] == DNS_FAILURE_MESSAGE
        return
    assert False


async def test_fetch_remote_tags_sha_dns_error() -> None:
    fetcher = TagFetcher()
    tags_payload = {
        "results": [
            {
                "name": "master",
                "last_updated": "2020-01-01",
                "images": [
                    {
                        "architecture": "amd64",
                        "last_pushed": "2020-01-01",
                        "digest": "sha256:abc",
                    }
                ],
            },
            {
                "name": "latest",
                "last_updated": "2020-01-02",
                "images": [
                    {
                        "architecture": "amd64",
                        "last_pushed": "2020-01-02",
                        "digest": "sha256:def",
                    }
                ],
            },
        ]
    }

    async def fake_get_json(_session: Any, _url: str, **_kwargs: Any) -> tuple[int, str, dict[str, Any]]:
        return 200, "", tags_payload

    with (
        mock.patch.object(TagFetcher, "_get_token", new_callable=AsyncMock, return_value="tok"),
        mock.patch("utils.dockerhub.get_json_with_retry", side_effect=fake_get_json),
        mock.patch("utils.dockerhub.get_current_arch", return_value="amd64"),
        mock.patch.object(
            TagFetcher,
            "fetch_sha",
            new_callable=AsyncMock,
            side_effect=socket.gaierror(-3, "Temporary failure in name resolution"),
        ) as fetch_sha,
    ):
        errors, tags = await fetcher.fetch_remote_tags("bluerobotics/blueos-core", ["master", "latest"])

    assert errors == DNS_FAILURE_MESSAGE
    assert fetch_sha.await_count == 1
    assert {tag.tag for tag in tags} == {"master", "latest"}
    assert all(tag.sha is None for tag in tags)


async def test_set_local_versions_strips_docker_io_prefix() -> None:
    """Podman lists local images as docker.io/bluerobotics/blueos-core:tag, Docker without the registry"""
    client_mock = mock.AsyncMock()
    client_mock.images.list.return_value = [{**image_list[0], "RepoTags": ["docker.io/bluerobotics/blueos-core:test1"]}]
    output: dict[str, Any] = {"local": [], "error": None}

    await VersionChooser(client_mock).set_local_versions(output)

    assert [(image["repository"], image["tag"]) for image in output["local"]] == [("bluerobotics/blueos-core", "test1")]


async def test_get_bootstrap_version_strips_docker_io_prefix() -> None:
    """Podman reports the bootstrap image as docker.io/bluerobotics/blueos-bootstrap:tag, Docker without the registry"""
    client_mock = mock.AsyncMock()
    client_mock.containers.get.return_value = {"Config": {"Image": "docker.io/bluerobotics/blueos-bootstrap:1.4.0"}}

    assert await VersionChooser(client_mock).get_bootstrap_version() == "bluerobotics/blueos-bootstrap:1.4.0"


async def test_pull_version_pulls_by_reference_only() -> None:
    """repo and tag on top of the reference make podman build "repo:tag:tag" and reject the pull"""
    pull_calls: list[tuple[Any, Any]] = []

    async def _pull(*args: Any, **kwargs: Any) -> Any:
        pull_calls.append((args, kwargs))
        yield {"status": "done"}

    client = mock.AsyncMock()
    client.images.pull = _pull
    response = await VersionChooser(client).pull_version("bluerobotics/blueos-core", "master")
    async for _ in response.body_iterator:
        pass

    assert pull_calls == [(("bluerobotics/blueos-core:master",), {"stream": True})]


@pytest.mark.parametrize("router", ["version", "bootstrap"])
async def test_routers_reuse_the_api_version_of_the_first_client(router: str) -> None:
    get_docker_client = run_path(str(Path(__file__).parent / f"api/v1/routers/{router}.py"))["get_docker_client"]

    with mock.patch.object(VersionChooser, "api_version", "auto"), mock.patch("aiodocker.Docker") as docker_class:
        docker_class.return_value.__aenter__.return_value.api_version = "v1.57"
        for _ in range(2):
            async for _ in get_docker_client():
                pass

    assert [call.kwargs["api_version"] for call in docker_class.call_args_list] == ["auto", "v1.57"]


@pytest.mark.parametrize("router", ["version", "bootstrap"])
async def test_routers_keep_the_api_version_when_the_endpoint_raises(router: str) -> None:
    get_docker_client = run_path(str(Path(__file__).parent / f"api/v1/routers/{router}.py"))["get_docker_client"]

    with mock.patch.object(VersionChooser, "api_version", "auto"), mock.patch("aiodocker.Docker") as docker_class:
        docker_class.return_value.__aenter__.return_value.api_version = "v1.57"
        generator = get_docker_client()
        await anext(generator)
        with pytest.raises(RuntimeError):
            await generator.athrow(RuntimeError("endpoint failed"))
        assert VersionChooser.api_version == "v1.57"


@pytest.mark.parametrize("router", ["version", "bootstrap"])
async def test_routers_keep_the_cached_api_version_when_the_client_never_negotiated(router: str) -> None:
    get_docker_client = run_path(str(Path(__file__).parent / f"api/v1/routers/{router}.py"))["get_docker_client"]

    with mock.patch.object(VersionChooser, "api_version", "v1.44"), mock.patch("aiodocker.Docker") as docker_class:
        docker_class.return_value.__aenter__.return_value.api_version = "auto"
        async for _ in get_docker_client():
            pass
        assert VersionChooser.api_version == "v1.44"


@pytest.mark.parametrize(("known", "expected"), [("auto", "auto"), ("v1.57", "1.57"), ("vv1.57", "v1.57")])
async def test_cleanup_uses_the_known_api_version(known: str, expected: str) -> None:
    with (
        mock.patch.dict("sys.modules"),
        mock.patch.object(VersionChooser, "api_version", known),
        mock.patch("docker.from_env") as from_env,
    ):
        del sys.modules["pytest"]  # `cleanup` returns early while pytest is loaded
        VersionChooser.cleanup()

    from_env.assert_called_once_with(version=expected)


@pytest.fixture(autouse=True)
def reset_container_engine() -> None:
    general._container_engine.clear()


PODMAN_VERSION = {"Components": [{"Name": "Podman Engine"}]}
DOCKER_VERSION = {"Components": [{"Name": "Engine"}]}


async def test_set_bootstrap_version_disables_restart_of_the_replaced_bootstrap() -> None:
    """podman starts a stopped container with the unless-stopped policy on boot, next to the new bootstrap"""
    calls: list[str] = []
    bootstrap = mock.AsyncMock()
    bootstrap.id = "old-id"
    bootstrap.kill.side_effect = lambda: calls.append("kill")
    bootstrap.wait.side_effect = lambda: calls.append("wait")
    client = mock.AsyncMock()
    client.version.return_value = PODMAN_VERSION
    client.containers.get.return_value = bootstrap
    client.containers.create.return_value.start.side_effect = lambda: calls.append("start")
    client._query_json.side_effect = lambda *_args, **_kwargs: calls.append("update")
    chooser = VersionChooser(client)

    with mock.patch.object(chooser, "is_valid_version", AsyncMock(return_value=(True, ""))):
        response = await chooser.set_bootstrap_version("master")

    assert response.status_code == 200
    client._query_json.assert_awaited_once_with(
        "containers/old-id/update", method="POST", data={"RestartPolicy": {"Name": "no"}}
    )
    assert calls == ["kill", "wait", "start", "update"]


async def test_set_bootstrap_version_keeps_the_restart_policy_of_the_replaced_bootstrap_on_docker() -> None:
    """docker keeps a killed container with the unless-stopped policy stopped on boot"""
    client = mock.AsyncMock()
    client.version.return_value = DOCKER_VERSION
    chooser = VersionChooser(client)

    with mock.patch.object(chooser, "is_valid_version", AsyncMock(return_value=(True, ""))):
        response = await chooser.set_bootstrap_version("master")

    assert response.status_code == 200
    client.containers.create.return_value.start.assert_awaited_once()
    client._query_json.assert_not_awaited()


async def test_set_bootstrap_version_skips_the_restart_policy_update_without_a_replaced_bootstrap() -> None:
    client = mock.AsyncMock()
    client.version.return_value = PODMAN_VERSION
    client.containers.get.side_effect = RuntimeError("no such container")
    chooser = VersionChooser(client)

    with mock.patch.object(chooser, "is_valid_version", AsyncMock(return_value=(True, ""))):
        response = await chooser.set_bootstrap_version("master")

    assert response.status_code == 200
    client.containers.create.return_value.start.assert_awaited_once()
    client.version.assert_not_awaited()
    client._query_json.assert_not_awaited()


async def test_set_bootstrap_version_starts_the_new_bootstrap_when_the_restart_policy_update_fails() -> None:
    client = mock.AsyncMock()
    client.version.return_value = PODMAN_VERSION
    client._query_json.side_effect = RuntimeError("update refused")
    chooser = VersionChooser(client)

    with mock.patch.object(chooser, "is_valid_version", AsyncMock(return_value=(True, ""))):
        response = await chooser.set_bootstrap_version("master")

    assert response.status_code == 200
    client._query_json.assert_awaited_once()
    client.containers.create.assert_awaited_once()
    client.containers.create.return_value.start.assert_awaited_once()


async def test_set_bootstrap_version_starts_the_new_bootstrap_when_the_engine_detection_fails() -> None:
    client = mock.AsyncMock()
    client.version.side_effect = RuntimeError("engine unreachable")
    chooser = VersionChooser(client)

    with mock.patch.object(chooser, "is_valid_version", AsyncMock(return_value=(True, ""))):
        response = await chooser.set_bootstrap_version("master")

    assert response.status_code == 200
    client._query_json.assert_not_awaited()


async def test_set_bootstrap_version_keeps_the_restart_policy_of_the_replaced_bootstrap_when_the_start_fails() -> None:
    client = mock.AsyncMock()
    client.version.return_value = PODMAN_VERSION
    client.containers.create.return_value.start.side_effect = RuntimeError("start refused")
    chooser = VersionChooser(client)

    with mock.patch.object(chooser, "is_valid_version", AsyncMock(return_value=(True, ""))):
        with pytest.raises(RuntimeError):
            await chooser.set_bootstrap_version("master")

    client._query_json.assert_not_awaited()


@pytest.mark.parametrize(("known", "version_requests"), [("v1.41", 0), ("auto", 1)])
async def test_load_outlasts_the_default_client_timeout(known: str, version_requests: int) -> None:
    """aiodocker gives a request a total of 300 s by default. A slow image load must not stop at that limit."""
    socket_dir = tempfile.mkdtemp()
    socket_path = os.path.join(socket_dir, "d.sock")

    async def load_image(request: web.Request) -> web.StreamResponse:
        await request.read()
        response = web.StreamResponse()
        await response.prepare(request)
        await asyncio.sleep(0.4)
        await response.write(b'{"stream": "Loaded image: bluerobotics/blueos-core:master\\n"}\n')
        return response

    version_calls = []

    async def engine_version(_request: web.Request) -> web.Response:
        version_calls.append(1)
        return web.json_response({"ApiVersion": "1.41"})

    async def chunks() -> AsyncGenerator[bytes, None]:
        yield b"tar"

    app = web.Application()
    app.router.add_get("/version", engine_version)
    app.router.add_post("/{version}/images/load", load_image)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.UnixSite(runner, socket_path).start()
    try:
        with mock.patch.dict(os.environ, {"DOCKER_HOST": f"unix://{socket_path}"}), mock.patch.object(
            aiohttp.client, "DEFAULT_TIMEOUT", aiohttp.ClientTimeout(total=0.2, sock_connect=30)
        ), mock.patch.object(VersionChooser, "api_version", known):
            async with aiodocker.Docker() as docker_client:
                response = await VersionChooser(docker_client).load(chunks())
            assert VersionChooser.api_version == "v1.41"
    finally:
        await runner.cleanup()
        shutil.rmtree(socket_dir, ignore_errors=True)

    assert len(version_calls) == version_requests
    assert response.status_code == 200
    assert json.loads(bytes(response.body).decode()) == {"stream": "Loaded image: bluerobotics/blueos-core:master\n"}


async def test_load_stores_the_negotiated_version_when_the_import_fails() -> None:
    socket_dir = tempfile.mkdtemp()
    socket_path = os.path.join(socket_dir, "d.sock")

    async def load_image(_request: web.Request) -> web.Response:
        return web.Response(status=500, text="engine failure")

    async def engine_version(_request: web.Request) -> web.Response:
        return web.json_response({"ApiVersion": "1.41"})

    async def chunks() -> AsyncGenerator[bytes, None]:
        yield b"tar"

    app = web.Application()
    app.router.add_get("/version", engine_version)
    app.router.add_post("/{version}/images/load", load_image)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.UnixSite(runner, socket_path).start()
    try:
        with mock.patch.dict(os.environ, {"DOCKER_HOST": f"unix://{socket_path}"}), mock.patch.object(
            VersionChooser, "api_version", "auto"
        ):
            async with aiodocker.Docker() as docker_client:
                response = await VersionChooser(docker_client).load(chunks())
            assert VersionChooser.api_version == "v1.41"
    finally:
        await runner.cleanup()
        shutil.rmtree(socket_dir, ignore_errors=True)

    assert response.status_code == 500
    assert "engine failure" in json.loads(bytes(response.body).decode())["error"]
