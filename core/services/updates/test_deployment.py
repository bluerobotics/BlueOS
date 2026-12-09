import sys
from pathlib import Path
from typing import Iterator

import pytest
from pytest import MonkeyPatch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import deployment
import host_commands


def host_result(returncode: int) -> host_commands.CommandResult:
    return host_commands.CommandResult(stdout="", stderr="", returncode=returncode)


@pytest.fixture
def container(monkeypatch: MonkeyPatch) -> Iterator[None]:
    """A process that cannot see a system profile, which is any container."""
    monkeypatch.setattr(deployment, "SYSTEM_PROFILE", "/nonexistent/system")
    yield


@pytest.mark.asyncio
async def test_a_native_host_offers_generations_only(monkeypatch: MonkeyPatch, tmp_path: Path) -> None:
    profile = tmp_path / "system"
    profile.write_text("")
    monkeypatch.setattr(deployment, "SYSTEM_PROFILE", str(profile))

    found = await deployment.detect()

    assert found.generations is True
    assert found.images is False


@pytest.mark.asyncio
async def test_a_guest_offers_both(monkeypatch: MonkeyPatch, container: None) -> None:
    async def host_has_profile(body: str, *arguments: str, **kwargs: object) -> host_commands.CommandResult:
        return host_result(0)

    monkeypatch.setattr(host_commands, "run_script", host_has_profile)

    found = await deployment.detect()

    assert found.generations is True
    assert found.images is True


@pytest.mark.asyncio
async def test_a_raspbian_host_offers_images_only(monkeypatch: MonkeyPatch, container: None) -> None:
    async def host_has_no_profile(body: str, *arguments: str, **kwargs: object) -> host_commands.CommandResult:
        return host_result(1)

    monkeypatch.setattr(host_commands, "run_script", host_has_no_profile)

    found = await deployment.detect()

    assert found.generations is False
    assert found.images is True


@pytest.mark.asyncio
async def test_an_unreachable_host_still_offers_images(monkeypatch: MonkeyPatch, container: None) -> None:
    async def unreachable(body: str, *arguments: str, **kwargs: object) -> host_commands.CommandResult:
        raise host_commands.HostError("commander is unreachable")

    monkeypatch.setattr(host_commands, "run_script", unreachable)

    found = await deployment.detect()

    assert found.generations is False
    assert found.images is True
