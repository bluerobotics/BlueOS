import asyncio
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, List

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parent))
_saved = sys.modules.pop("main", None)

import main as commander

if _saved is not None:
    sys.modules["main"] = _saved
else:
    sys.modules.pop("main", None)

from clock_sync import ClockSource


@pytest.fixture(name="commands")
def fixture_commands(monkeypatch: pytest.MonkeyPatch) -> List[str]:
    commands: List[str] = []

    def run_command(command: str, *_args: Any) -> "subprocess.CompletedProcess[str]":
        commands.append(command)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(commander, "run_command", run_command)
    return commands


def set_source(monkeypatch: pytest.MonkeyPatch, source: ClockSource) -> None:
    synchronized = source in (ClockSource.NTP, ClockSource.AUTOPILOT)
    status = commander.clock_sync.status().model_copy(update={"source": source, "synchronized": synchronized})
    monkeypatch.setattr(commander.clock_sync, "status", lambda: status)


@pytest.mark.parametrize("source", [ClockSource.UNKNOWN, ClockSource.MANUAL])
def test_sets_an_unsynchronized_clock(
    monkeypatch: pytest.MonkeyPatch, commands: List[str], source: ClockSource
) -> None:
    set_source(monkeypatch, source)
    asyncio.run(commander.set_time(1700000000, True))
    assert len(commands) == 1
    assert "date -s '@1700000000'" in commands[0]


@pytest.mark.parametrize("source", [ClockSource.NTP, ClockSource.AUTOPILOT])
def test_keeps_a_synchronized_clock(monkeypatch: pytest.MonkeyPatch, commands: List[str], source: ClockSource) -> None:
    set_source(monkeypatch, source)
    response = asyncio.run(commander.set_time(1700000000, True))
    assert source.value in response["message"]
    assert not commands


def test_ignores_small_differences(monkeypatch: pytest.MonkeyPatch, commands: List[str]) -> None:
    set_source(monkeypatch, ClockSource.UNKNOWN)
    asyncio.run(commander.set_time(int(time.time()) + 60, True))
    assert not commands


def test_requires_confirmation(monkeypatch: pytest.MonkeyPatch, commands: List[str]) -> None:
    set_source(monkeypatch, ClockSource.UNKNOWN)
    with pytest.raises(HTTPException):
        asyncio.run(commander.set_time(1700000000, False))
    assert not commands
