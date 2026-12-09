import sys
from pathlib import Path

import pytest
from pytest import MonkeyPatch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import deployment
import host_commands


def host_result(returncode: int) -> host_commands.CommandResult:
    return host_commands.CommandResult(stdout="", stderr="", returncode=returncode)


@pytest.mark.asyncio
async def test_a_native_host_offers_generations_only(monkeypatch: MonkeyPatch, tmp_path: Path) -> None:
    profile = tmp_path / "system"
    profile.write_text("")
    monkeypatch.setattr(deployment, "SYSTEM_PROFILE", str(profile))

    found = await deployment.detect()

    assert found.generations is True
    assert found.images is False


@pytest.mark.asyncio
async def test_a_guest_offers_both(monkeypatch: MonkeyPatch, tmp_path: Path) -> None:
    # A container cannot see the host's profile, so the local test is a path that
    # is not there and the host is asked instead.
    monkeypatch.setattr(deployment, "SYSTEM_PROFILE", str(tmp_path / "absent"))

    async def host_has_profile(*_args: object, **_kwargs: object) -> host_commands.CommandResult:
        return host_result(0)

    monkeypatch.setattr(host_commands, "run_script", host_has_profile)

    found = await deployment.detect()

    assert found.generations is True
    assert found.images is True


@pytest.mark.asyncio
async def test_a_raspbian_host_offers_images_only(monkeypatch: MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(deployment, "SYSTEM_PROFILE", str(tmp_path / "absent"))

    async def host_has_no_profile(*_args: object, **_kwargs: object) -> host_commands.CommandResult:
        return host_result(1)

    monkeypatch.setattr(host_commands, "run_script", host_has_no_profile)

    found = await deployment.detect()

    assert found.generations is False
    assert found.images is True


@pytest.mark.asyncio
async def test_an_unreachable_host_still_offers_images(monkeypatch: MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(deployment, "SYSTEM_PROFILE", str(tmp_path / "absent"))

    async def unreachable(*_args: object, **_kwargs: object) -> host_commands.CommandResult:
        raise host_commands.HostError("commander is unreachable")

    monkeypatch.setattr(host_commands, "run_script", unreachable)

    found = await deployment.detect()

    assert found.generations is False
    assert found.images is True
