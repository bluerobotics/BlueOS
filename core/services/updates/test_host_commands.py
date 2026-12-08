"""Commands run on the host through commander, which is the only way out of the container."""

import shlex
import sys
from pathlib import Path
from typing import Any

import aiohttp
import pytest
from pytest import MonkeyPatch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import host_commands
from host_commands import CommandResult, HostError


class FakeResponse:
    def __init__(self, status: int, body: object) -> None:
        self.status = status
        self._body = body

    async def json(self, *args: Any, **kwargs: Any) -> object:
        return self._body

    async def __aenter__(self) -> "FakeResponse":
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None


class FakeSession:
    def __init__(self, response: FakeResponse) -> None:
        self.response = response
        self.calls: list[tuple[str, dict[str, str]]] = []

    def post(self, url: str, params: dict[str, str]) -> FakeResponse:
        self.calls.append((url, params))
        return self.response

    async def __aenter__(self) -> "FakeSession":
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None


def commander_answering(monkeypatch: MonkeyPatch, status: int, body: object) -> FakeSession:
    session = FakeSession(FakeResponse(status, body))
    monkeypatch.setattr(aiohttp, "ClientSession", lambda *args, **kwargs: session)
    return session


@pytest.mark.asyncio
async def test_decodes_the_repr_commander_wraps_each_stream_in(monkeypatch: MonkeyPatch) -> None:
    commander_answering(monkeypatch, 200, {"stdout": repr("hello\n"), "stderr": repr(""), "return_code": 0})

    result = await host_commands.run("uname -a")

    assert result == CommandResult(stdout="hello\n", stderr="", returncode=0)
    assert result.ok is True


@pytest.mark.asyncio
async def test_forwards_a_non_zero_exit_status_without_raising(monkeypatch: MonkeyPatch) -> None:
    commander_answering(monkeypatch, 200, {"stdout": repr(""), "stderr": repr("boom"), "return_code": 2})

    result = await host_commands.run("false")

    assert result.ok is False
    assert result.error_detail == "boom"


@pytest.mark.asyncio
async def test_passes_the_command_through_commander(monkeypatch: MonkeyPatch) -> None:
    session = commander_answering(monkeypatch, 200, {"stdout": "''", "stderr": "''", "return_code": 0})

    await host_commands.run("nix-env --list-generations")

    url, params = session.calls[0]
    assert url.endswith("/v1.0/command/host")
    assert params["command"] == "nix-env --list-generations"
    assert params["i_know_what_i_am_doing"] == "true"


@pytest.mark.asyncio
async def test_reports_commander_refusing_with_its_detail(monkeypatch: MonkeyPatch) -> None:
    commander_answering(monkeypatch, 400, {"detail": "Developer, you don't know what you are doing"})

    with pytest.raises(HostError, match="don't know what you are doing"):
        await host_commands.run("rm -rf /")


@pytest.mark.asyncio
async def test_reports_commander_being_unreachable(monkeypatch: MonkeyPatch) -> None:
    def factory(*args: Any, **kwargs: Any) -> None:
        raise aiohttp.ClientConnectionError("refused")

    monkeypatch.setattr(aiohttp, "ClientSession", factory)

    with pytest.raises(HostError, match="commander is unreachable"):
        await host_commands.run("uname -a")


@pytest.mark.asyncio
async def test_a_command_that_outlives_its_timeout_is_reported(monkeypatch: MonkeyPatch) -> None:
    def factory(*args: Any, **kwargs: Any) -> None:
        raise TimeoutError

    monkeypatch.setattr(aiohttp, "ClientSession", factory)

    with pytest.raises(HostError, match="did not answer"):
        await host_commands.run("sleep 3600", timeout=5)


def test_a_tool_is_named_by_its_store_path() -> None:
    assert host_commands.tool("nix-env", "--list-generations") == (
        "/run/current-system/sw/bin/nix-env --list-generations"
    )


def test_a_tool_argument_that_is_a_path_survives_quoting() -> None:
    assert host_commands.tool("cat", "/nix/store/a b") == "/run/current-system/sw/bin/cat '/nix/store/a b'"


def test_a_script_gets_the_system_path_and_its_arguments_as_positionals() -> None:
    command = host_commands.script('echo "$1"', "/nix/store/x")

    parts = shlex.split(command)
    assert parts[:3] == ["/bin/sh", "-c", 'export PATH=/run/wrappers/bin:/run/current-system/sw/bin:"$PATH"\necho "$1"']
    assert parts[3:] == ["sh", "/nix/store/x"]


def test_a_script_asking_for_root_says_so() -> None:
    assert host_commands.script("echo hi", root=True).startswith("/run/wrappers/bin/sudo /bin/sh -c ")
    assert "sudo" not in host_commands.script("echo hi")


def test_an_argument_cannot_escape_the_script_it_is_given_to() -> None:
    command = host_commands.script('echo "$1"', "; rm -rf /")

    assert command.endswith("sh '; rm -rf /'")


@pytest.mark.asyncio
async def test_scripts_are_wrapped_before_they_reach_commander(monkeypatch: MonkeyPatch) -> None:
    recorded: list[str] = []

    async def fake_run(command: str, timeout: float = 0) -> CommandResult:
        recorded.append(command)
        return CommandResult("", "", 0)

    monkeypatch.setattr(host_commands, "run", fake_run)
    await host_commands.run_script("echo hi")

    assert recorded == [host_commands.script("echo hi")]


def test_decode_leaves_something_that_is_not_a_repr_alone() -> None:
    assert host_commands.decode("not a repr") == "not a repr"
    assert host_commands.decode(repr("plain")) == "plain"


@pytest.mark.asyncio
async def test_a_body_that_is_not_a_command_result_is_an_error(monkeypatch: MonkeyPatch) -> None:
    commander_answering(monkeypatch, 200, ["unexpected"])

    with pytest.raises(HostError, match="something other than a command result"):
        await host_commands.run("uname -a")
