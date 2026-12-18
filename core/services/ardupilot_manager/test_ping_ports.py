import asyncio
import sys
from pathlib import Path
from typing import Any, List

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

_SERVICE_DIR = str(Path(__file__).resolve().parent)
sys.path.insert(0, _SERVICE_DIR)
for _name in ("settings", "config", "typedefs", "exceptions"):
    _mod = sys.modules.get(_name)
    if _mod is not None and not str(getattr(_mod, "__file__", "")).startswith(_SERVICE_DIR):
        del sys.modules[_name]

import ping_ports
from config import SERVICE_NAME
from ping_ports import (
    BOOTLOADER_PORTS,
    autopilot_ports,
    by_id_path,
    sync_ping_ignored_ports,
)
from typedefs import FlightController, Platform


async def _fake_ping(monkeypatch: pytest.MonkeyPatch, saved: List[dict[str, Any]], posts: List[Any]) -> TestServer:
    async def get(_: web.Request) -> web.Response:
        return web.json_response(saved)

    async def post(request: web.Request) -> web.Response:
        saved[:] = await request.json()
        posts.append(list(saved))
        return web.Response()

    app = web.Application()
    app.router.add_get("/ignored_ports", get)
    app.router.add_post("/ignored_ports", post)
    server = TestServer(app)
    await server.start_server()
    monkeypatch.setattr(ping_ports, "PING_IGNORED_PORTS_URL", str(server.make_url("/ignored_ports")))
    return server


@pytest.mark.asyncio
async def test_sync_adds_own_ports_removes_stale_own_ports_and_keeps_the_others(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    saved: List[dict[str, Any]] = [
        {"path": "/dev/ttyUSB0", "owner": None},
        {"path": "/dev/other", "owner": "someone"},
        {"path": "/dev/stale", "owner": SERVICE_NAME},
        {"path": "/dev/mine", "owner": None},
    ]
    server = await _fake_ping(monkeypatch, saved, [])

    await sync_ping_ignored_ports(["/dev/new", "/dev/mine"])
    await server.close()

    assert sorted((entry["path"], entry["owner"]) for entry in saved) == [
        ("/dev/mine", None),
        ("/dev/new", SERVICE_NAME),
        ("/dev/other", "someone"),
        ("/dev/ttyUSB0", None),
    ]


@pytest.mark.asyncio
async def test_sync_removes_the_uart_entry_that_an_older_version_saved(monkeypatch: pytest.MonkeyPatch) -> None:
    saved: List[dict[str, Any]] = [
        {"path": "/dev/ttyAMA0", "owner": SERVICE_NAME},
        {"path": "/dev/ttyS0", "owner": None},
        {"path": BOOTLOADER_PORTS[0], "owner": SERVICE_NAME},
    ]
    server = await _fake_ping(monkeypatch, saved, [])

    await sync_ping_ignored_ports(autopilot_ports(None))
    await server.close()

    assert sorted((entry["path"], entry["owner"]) for entry in saved) == sorted(
        [("/dev/ttyS0", None), *((path, SERVICE_NAME) for path in BOOTLOADER_PORTS)]
    )


@pytest.mark.asyncio
async def test_sync_does_not_post_when_nothing_changed(monkeypatch: pytest.MonkeyPatch) -> None:
    saved: List[dict[str, Any]] = [{"path": "/dev/a", "owner": SERVICE_NAME}]
    posts: List[Any] = []
    server = await _fake_ping(monkeypatch, saved, posts)

    await sync_ping_ignored_ports(["/dev/a"])
    await server.close()

    assert not posts


@pytest.mark.asyncio
async def test_sync_survives_an_answer_in_another_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    saved: List[Any] = ["/dev/ttyUSB0"]
    server = await _fake_ping(monkeypatch, saved, [])

    await sync_ping_ignored_ports(["/dev/a"])
    await server.close()

    assert saved == ["/dev/ttyUSB0"]


@pytest.mark.asyncio
async def test_sync_does_not_wait_long_for_a_ping_service_that_hangs(monkeypatch: pytest.MonkeyPatch) -> None:
    async def hang(_: web.Request) -> web.Response:
        await asyncio.sleep(10)
        return web.Response()

    app = web.Application()
    app.router.add_get("/ignored_ports", hang)
    server = TestServer(app)
    await server.start_server()
    monkeypatch.setattr(ping_ports, "PING_IGNORED_PORTS_URL", str(server.make_url("/ignored_ports")))

    # The autopilot start waits for this with the lifecycle lock held
    await asyncio.wait_for(sync_ping_ignored_ports(["/dev/a"]), timeout=3)
    await server.close()


@pytest.mark.asyncio
async def test_sync_waits_at_most_2_s_for_the_get_and_the_post_together(monkeypatch: pytest.MonkeyPatch) -> None:
    async def slow_get(_: web.Request) -> web.Response:
        await asyncio.sleep(1.5)
        return web.json_response([])

    async def slow_post(_: web.Request) -> web.Response:
        await asyncio.sleep(1.5)
        return web.Response()

    app = web.Application()
    app.router.add_get("/ignored_ports", slow_get)
    app.router.add_post("/ignored_ports", slow_post)
    server = TestServer(app)
    await server.start_server()
    monkeypatch.setattr(ping_ports, "PING_IGNORED_PORTS_URL", str(server.make_url("/ignored_ports")))

    started = asyncio.get_running_loop().time()
    await sync_ping_ignored_ports(["/dev/a"])
    elapsed = asyncio.get_running_loop().time() - started
    await server.close()

    assert elapsed < 2.5


@pytest.mark.asyncio
async def test_sync_survives_an_unreachable_ping_service(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ping_ports, "PING_IGNORED_PORTS_URL", "http://127.0.0.1:1/ignored_ports")

    await sync_ping_ignored_ports(["/dev/a"])


def test_autopilot_ports_has_the_bootloaders_and_the_board_by_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    device = tmp_path / "ttyACM1"
    device.touch()
    by_id = tmp_path / "by-id"
    by_id.mkdir()
    (by_id / "usb-ArduPilot_Pixhawk1_123-if00").symlink_to(device)
    monkeypatch.setattr(ping_ports, "Path", lambda _: by_id)
    board = FlightController(name="Pixhawk1", platform=Platform.Pixhawk1, path=str(device))

    assert by_id_path(str(device)) == str(by_id / "usb-ArduPilot_Pixhawk1_123-if00")
    assert autopilot_ports(board) == [
        *BOOTLOADER_PORTS,
        str(by_id / "usb-ArduPilot_Pixhawk1_123-if00"),
    ]
    assert autopilot_ports(None) == BOOTLOADER_PORTS
