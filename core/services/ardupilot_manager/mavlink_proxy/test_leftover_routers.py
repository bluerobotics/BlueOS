# pylint: disable=consider-using-with
import os
import pathlib
import subprocess
import time
from typing import Callable

import psutil
import pytest
from mavlink_proxy.Manager import Manager


def wait_until(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline, "condition not reached"
        time.sleep(0.01)


def fake_process(path: pathlib.Path) -> pathlib.Path:
    # A script, not a symlink to sleep: a multi-call coreutils (uutils on Ubuntu 26.04) picks the tool from argv[0]
    path.write_text("#!/bin/sh\nwhile :; do sleep 0.1; done\n", encoding="utf-8")
    path.chmod(0o755)
    return path


class FakeRouter:
    @staticmethod
    def binary_name() -> str:
        # One name per test worker, because the function scans every process and the workers run in parallel.
        # The Linux process name is limited to 15 characters
        return f"fr{os.getpid()}"


def test_kill_leftover_routers_ignores_zombies(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("mavlink_proxy.Manager.AbstractRouter.__subclasses__", lambda: [FakeRouter])
    router = fake_process(tmp_path / FakeRouter.binary_name())
    process = subprocess.Popen([router])
    try:
        process.kill()
        # Dead but not yet waited for, so it is a zombie
        wait_until(lambda: psutil.Process(process.pid).status() == psutil.STATUS_ZOMBIE)

        killed: list[int] = []
        monkeypatch.setattr("psutil.Process.kill", lambda self: killed.append(self.pid))

        Manager.kill_leftover_routers()

        assert not killed
    finally:
        process.wait()


def test_kill_leftover_routers_kills_router_process_only(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("mavlink_proxy.Manager.AbstractRouter.__subclasses__", lambda: [FakeRouter])
    router = fake_process(tmp_path / FakeRouter.binary_name())
    other = fake_process(tmp_path / "other-tool")
    processes: list[subprocess.Popen[bytes]] = [subprocess.Popen([router]), subprocess.Popen([other])]
    try:
        wait_until(
            lambda: all(psutil.Process(p.pid).name() in (FakeRouter.binary_name(), "other-tool") for p in processes)
        )
        Manager.kill_leftover_routers()

        assert processes[0].wait(timeout=3) == -9
        assert processes[1].poll() is None
    finally:
        for process in processes:
            process.kill()
            process.wait()


def test_kill_leftover_routers_skips_other_pid_namespace(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("mavlink_proxy.Manager.AbstractRouter.__subclasses__", lambda: [FakeRouter])
    monkeypatch.setattr(
        "mavlink_proxy.Manager.os.readlink", lambda path: "pid:[1]" if path == "/proc/self/ns/pid" else "pid:[2]"
    )
    router = fake_process(tmp_path / FakeRouter.binary_name())
    process = subprocess.Popen([router])
    try:
        wait_until(lambda: psutil.Process(process.pid).name() == FakeRouter.binary_name())
        killed: list[int] = []
        monkeypatch.setattr("psutil.Process.kill", lambda self: killed.append(self.pid))

        Manager.kill_leftover_routers()

        assert not killed
    finally:
        process.kill()
        process.wait()
