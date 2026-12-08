# pylint: disable=unused-argument

import sys
from pathlib import Path

import pytest
from pytest import MonkeyPatch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import activation
import generations
from host_commands import CommandResult, HostError

STORE = "/nix/store"
TOPLEVEL = f"{STORE}/{'1' * 32}-nixos-system-blueos-1.5.0"


class Recorder:
    """Stands in for the host: records what it was asked and answers with one result."""

    def __init__(self, result: CommandResult | None = None, fail_on: str = "") -> None:
        self.commands: list[tuple[str, bool]] = []
        self.result = result or CommandResult("", "", 0)
        self.fail_on = fail_on

    async def script(
        self, body: str, *arguments: str, root: bool = False, timeout: float = 0
    ) -> CommandResult:
        self.commands.append((body, root))
        return self.result if self.fail_on in body else CommandResult("", "", 0)


def recording(monkeypatch: MonkeyPatch, host: Recorder) -> Recorder:
    monkeypatch.setattr(activation, "run_script", host.script)
    return host


@pytest.mark.asyncio
async def test_selecting_a_generation_reuses_its_link(monkeypatch: MonkeyPatch) -> None:
    host = recording(monkeypatch, Recorder())

    await activation.set_profile(TOPLEVEL, activation.Selection.GENERATION, 3)

    assert host.commands == [
        (
            "/run/current-system/sw/bin/nix-env --profile /nix/var/nix/profiles/system --switch-generation 3",
            True,
        )
    ]


@pytest.mark.asyncio
async def test_a_store_path_becomes_a_new_generation(monkeypatch: MonkeyPatch) -> None:
    host = recording(monkeypatch, Recorder())

    await activation.set_profile(TOPLEVEL, activation.Selection.STORE)

    assert host.commands == [
        (f"/run/current-system/sw/bin/nix-env --profile /nix/var/nix/profiles/system --set {TOPLEVEL}", True)
    ]


@pytest.mark.asyncio
async def test_a_failed_profile_move_reports_what_nix_said(monkeypatch: MonkeyPatch) -> None:
    recording(monkeypatch, Recorder(CommandResult("", "error: path does not exist", 1)))

    with pytest.raises(HostError, match="path does not exist"):
        await activation.set_profile(TOPLEVEL, activation.Selection.STORE)


@pytest.mark.asyncio
async def test_selecting_a_generation_without_a_number_is_refused() -> None:
    with pytest.raises(HostError, match="needs its number"):
        await activation.set_profile(TOPLEVEL, activation.Selection.GENERATION)


def test_the_switch_is_queued_detached_from_the_service() -> None:
    command = activation.switch_command(TOPLEVEL, activation.ActivationMode.SWITCH, "blueos-activate-1")

    assert "--no-block" in command
    assert "--property=SuccessExitStatus=100" in command
    assert command.endswith(f"{TOPLEVEL}/bin/switch-to-configuration switch")


def test_boot_mode_is_passed_to_switch_to_configuration() -> None:
    command = activation.switch_command(TOPLEVEL, activation.ActivationMode.BOOT, "blueos-activate-1")

    assert command.endswith("/bin/switch-to-configuration boot")


def test_the_switch_log_is_where_the_status_endpoint_looks() -> None:
    command = activation.switch_command(TOPLEVEL, activation.ActivationMode.SWITCH, "blueos-activate-1")

    assert f"--property=StandardOutput=file:{generations.SWITCH_LOG}" in command
    assert f"--property=StandardError=file:{generations.SWITCH_LOG}" in command


def test_each_activation_gets_its_own_unit_name() -> None:
    first = activation.switch_command(TOPLEVEL, activation.ActivationMode.SWITCH, "blueos-activate-1")
    second = activation.switch_command(TOPLEVEL, activation.ActivationMode.SWITCH, "blueos-activate-2")

    assert "--unit=blueos-activate-1" in first
    assert "--unit=blueos-activate-2" in second


@pytest.mark.asyncio
async def test_activating_switches_the_profile_then_starts_the_switch(monkeypatch: MonkeyPatch) -> None:
    host = recording(monkeypatch, Recorder())

    outcome = await activation.activate(
        TOPLEVEL, activation.Selection.GENERATION, activation.ActivationMode.SWITCH, False, 2
    )

    assert len(host.commands) == 2
    assert "--switch-generation 2" in host.commands[0][0]
    assert "systemd-run" in host.commands[1][0]
    assert all(root for _, root in host.commands)
    assert outcome.toplevel == TOPLEVEL
    assert outcome.reboot_required is False
    assert outcome.log == generations.SWITCH_LOG


@pytest.mark.asyncio
async def test_boot_mode_always_reports_a_reboot_is_owed(monkeypatch: MonkeyPatch) -> None:
    recording(monkeypatch, Recorder())

    outcome = await activation.activate(TOPLEVEL, activation.Selection.STORE, activation.ActivationMode.BOOT, False)

    assert outcome.reboot_required is True


@pytest.mark.asyncio
async def test_a_switch_that_cannot_start_does_not_claim_to_have_started(monkeypatch: MonkeyPatch) -> None:
    recording(monkeypatch, Recorder(CommandResult("", "Failed to connect to bus", 1), fail_on="systemd-run"))

    with pytest.raises(HostError, match="Failed to connect to bus"):
        await activation.activate(TOPLEVEL, activation.Selection.STORE, activation.ActivationMode.SWITCH, False)


@pytest.mark.asyncio
async def test_realise_reports_a_closure_the_cache_does_not_have(monkeypatch: MonkeyPatch) -> None:
    recording(monkeypatch, Recorder(CommandResult("", "don't know how to build", 1)))

    with pytest.raises(HostError, match="not available from the binary cache"):
        await activation.realise(TOPLEVEL)


@pytest.mark.asyncio
async def test_a_closure_is_a_system_when_it_has_an_init_and_a_switch(monkeypatch: MonkeyPatch) -> None:
    host = recording(monkeypatch, Recorder())

    assert await activation.is_system_closure(TOPLEVEL) is True
    assert "/bin/switch-to-configuration" in host.commands[0][0]
    assert host.commands[0][1] is False


@pytest.mark.asyncio
async def test_an_arbitrary_closure_is_not_a_system(monkeypatch: MonkeyPatch) -> None:
    recording(monkeypatch, Recorder(CommandResult("", "", 1)))

    assert await activation.is_system_closure(f"{STORE}/{'0' * 32}-hello") is False


@pytest.mark.asyncio
async def test_deleting_a_generation_goes_through_nix_env(monkeypatch: MonkeyPatch) -> None:
    host = recording(monkeypatch, Recorder())

    await activation.delete_generation(4)

    assert host.commands == [
        ("/run/current-system/sw/bin/nix-env --profile /nix/var/nix/profiles/system --delete-generations 4", True)
    ]
