from unittest import mock

import pytest
from harbor.contexts import DockerCtx

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("timeout", [None, 30])
async def test_docker_context_reuses_the_api_version_of_the_first_client(timeout: int | None) -> None:
    with (
        mock.patch.object(DockerCtx, "api_version", "auto"),
        mock.patch("harbor.contexts.Docker") as docker_class,
        mock.patch("aiohttp.ClientSession"),
    ):
        docker_class.return_value.api_version = "v1.57"
        docker_class.return_value.close = mock.AsyncMock()
        for _ in range(2):
            async with DockerCtx(timeout):
                pass

    assert [call.kwargs["api_version"] for call in docker_class.call_args_list] == ["auto", "v1.57"]


async def test_docker_context_keeps_the_cached_api_version_when_the_client_never_negotiated() -> None:
    with mock.patch.object(DockerCtx, "api_version", "v1.44"), mock.patch("harbor.contexts.Docker") as docker_class:
        docker_class.return_value.api_version = "auto"
        docker_class.return_value.close = mock.AsyncMock()
        async with DockerCtx():
            pass

        assert DockerCtx.api_version == "v1.44"
