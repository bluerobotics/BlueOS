from types import SimpleNamespace
from typing import Any, Optional
from unittest.mock import AsyncMock

import httpx
import pytest
from autopilot_manager import AutoPilotManager
from commonwealth.utils.Singleton import Singleton
from fastapi import APIRouter, FastAPI
from pydantic import TypeAdapter
from typedefs import FlightController, FlightControllerFlags, Platform, PlatformType

# Importing the routers instantiates the AutoPilotManager singleton, which touches the real settings and folders
_stub_manager = AutoPilotManager.__new__(AutoPilotManager)
_stub_manager._current_board = None
Singleton._instances.setdefault(AutoPilotManager, _stub_manager)

from api.v1.routers import index  # noqa: E402 pylint: disable=wrong-import-position
from api.v2.routers import (  # noqa: E402 pylint: disable=wrong-import-position
    index as index_v2,
)

pytestmark = pytest.mark.asyncio

CUBE_BL = FlightController(
    name="CubeOrange-BL",
    manufacturer="CubePilot",
    platform=Platform(name="CubeOrange", platform_type=PlatformType.Serial),
    ardupilot_board_id=140,
    path="/dev/ttyACM0",
    flags=[FlightControllerFlags.is_bootloader],
)
MATEK = FlightController(
    name="MatekH743",
    manufacturer="ArduPilot",
    platform=Platform(name="MatekH743", platform_type=PlatformType.Serial),
    ardupilot_board_id=1013,
    path="/dev/ttyACM1",
)


async def get_v1_board(monkeypatch: pytest.MonkeyPatch, board: Optional[FlightController]) -> Any:
    monkeypatch.setattr(index, "autopilot", SimpleNamespace(current_board=board))
    route = next(route for route in index.index_router_v1.routes if getattr(route, "path", None) == "/board")
    adapter: TypeAdapter[Any] = TypeAdapter(route.response_model)  # type: ignore[attr-defined]
    return adapter.dump_python(adapter.validate_python(await index.get_board()), mode="json")


async def test_v1_board_keeps_old_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    assert await get_v1_board(monkeypatch, CUBE_BL) == {
        "name": "CubeOrange-BL",
        "manufacturer": "CubePilot",
        "platform": "CubeOrange",
        "ardupilot_board_id": 140,
        "path": "/dev/ttyACM0",
        "flags": ["is_bootloader"],
    }


async def test_v1_board_without_running_board(monkeypatch: pytest.MonkeyPatch) -> None:
    assert await get_v1_board(monkeypatch, None) is None


@pytest.mark.parametrize(
    "platform, legacy_name",
    [
        (Platform(name="Navigator", platform_type=PlatformType.Linux), "navigator"),
        (Platform(name="Navigator64", platform_type=PlatformType.Linux), "navigator64"),
        (Platform(name="Argonot", platform_type=PlatformType.Linux), "argonot"),
        (Platform(name="Manual", platform_type=PlatformType.Manual), "Manual"),
        (Platform.SITL(), Platform.SITL().name),
        (Platform(name="Pixhawk1", platform_type=PlatformType.Serial), "Pixhawk1"),
        (Platform(name="Pixhawk4", platform_type=PlatformType.Serial), "Pixhawk4"),
        (Platform(name="Pixhawk6X", platform_type=PlatformType.Serial), "Pixhawk6X"),
        (Platform(name="Pixhawk6C", platform_type=PlatformType.Serial), "Pixhawk6C"),
        (Platform(name="CubeOrange", platform_type=PlatformType.Serial), "CubeOrange"),
        (Platform(name="GenericSerial", platform_type=PlatformType.Serial), "GenericSerial"),
        (Platform(name="MatekH743", platform_type=PlatformType.Serial), "GenericSerial"),
        (Platform(name="CubeOrangePlus", platform_type=PlatformType.Serial), "GenericSerial"),
    ],
)
async def test_v1_board_uses_legacy_platform_names(
    monkeypatch: pytest.MonkeyPatch, platform: Platform, legacy_name: str
) -> None:
    board = FlightController(name="Board", platform=platform)
    assert (await get_v1_board(monkeypatch, board))["platform"] == legacy_name


async def test_target_board_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    available_boards = AsyncMock(return_value=[CUBE_BL, MATEK])
    monkeypatch.setattr(index, "autopilot", SimpleNamespace(current_board=MATEK, available_boards=available_boards))

    assert await index.target_board(None) == MATEK
    available_boards.assert_not_awaited()
    assert await index.target_board(None, 140) == CUBE_BL
    assert await index.target_board("matekh743") == MATEK
    assert await index.target_board("CubeOrange-BL") == CUBE_BL
    assert await index.target_board("MatekH743", 1013) == MATEK
    with pytest.raises(ValueError):
        await index.target_board("MatekH743", 140)
    with pytest.raises(ValueError):
        await index.target_board(None, 9)


@pytest.fixture(name="fake_autopilot")
def fixture_fake_autopilot(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    fake = SimpleNamespace(current_board=MATEK, available_boards=AsyncMock(return_value=[CUBE_BL, MATEK]))
    monkeypatch.setattr(index, "autopilot", fake)
    return fake


def router_client(router: APIRouter) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(router)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.fixture(name="client")
def fixture_client() -> httpx.AsyncClient:
    return router_client(index.index_router_v1)


async def test_v1_available_boards_keep_old_shape(client: httpx.AsyncClient, fake_autopilot: SimpleNamespace) -> None:
    response = await client.get("/available_boards")
    assert response.status_code == 200
    assert response.json() == [
        {
            "name": "CubeOrange-BL",
            "manufacturer": "CubePilot",
            "platform": "CubeOrange",
            "ardupilot_board_id": 140,
            "path": "/dev/ttyACM0",
            "flags": ["is_bootloader"],
        },
        {
            "name": "MatekH743",
            "manufacturer": "ArduPilot",
            "platform": "GenericSerial",
            "ardupilot_board_id": 1013,
            "path": "/dev/ttyACM1",
            "flags": [],
        },
    ]
    fake_autopilot.available_boards.assert_awaited_once_with(True)


async def test_v2_available_boards(monkeypatch: pytest.MonkeyPatch, fake_autopilot: SimpleNamespace) -> None:
    monkeypatch.setattr(index_v2, "autopilot", fake_autopilot)
    app = FastAPI()
    app.include_router(index_v2.index_router_v2)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/available_boards")
    assert response.status_code == 200
    assert response.json() == [
        {
            "name": "CubeOrange-BL",
            "manufacturer": "CubePilot",
            "platform": {"name": "CubeOrange", "platform_type": "Serial"},
            "ardupilot_board_id": 140,
            "path": "/dev/ttyACM0",
            "flags": ["is_bootloader"],
        },
        {
            "name": "MatekH743",
            "manufacturer": "ArduPilot",
            "platform": {"name": "MatekH743", "platform_type": "Serial"},
            "ardupilot_board_id": 1013,
            "path": "/dev/ttyACM1",
            "flags": [],
        },
    ]
    fake_autopilot.available_boards.assert_awaited_once_with(True)
