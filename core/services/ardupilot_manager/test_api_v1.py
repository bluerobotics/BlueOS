import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List, Optional
from unittest.mock import AsyncMock, MagicMock

import flight_controller_detector.Detector as detector_module
import httpx
import pytest
from autopilot_manager import AutoPilotManager
from commonwealth.utils.Singleton import Singleton
from conftest import FakePort, FakeProbes
from exceptions import InvalidFirmwareFile
from fastapi import APIRouter, FastAPI
from firmware.FirmwareManagement import FirmwareManager
from firmware.install_job import FirmwareInstallJobManager, OutputCallback
from pydantic import TypeAdapter
from typedefs import (
    Firmware,
    FlightController,
    FlightControllerFlags,
    Platform,
    PlatformType,
    Vehicle,
)

# Importing the routers instantiates the AutoPilotManager singleton, which touches the real settings and folders
_stub_manager = AutoPilotManager.__new__(AutoPilotManager)
_stub_manager._current_board = None
Singleton._instances.setdefault(AutoPilotManager, _stub_manager)

from api import firmware_install  # noqa: E402 pylint: disable=wrong-import-position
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


def use_autopilot(monkeypatch: pytest.MonkeyPatch, autopilot: Any) -> None:
    for module in (index, index_v2, firmware_install):
        monkeypatch.setattr(module, "autopilot", autopilot)


async def test_target_board_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    available_boards = AsyncMock(return_value=[CUBE_BL, MATEK])
    use_autopilot(monkeypatch, SimpleNamespace(current_board=MATEK, available_boards=available_boards))

    assert await firmware_install.target_board(None) == MATEK
    available_boards.assert_not_awaited()
    assert await firmware_install.target_board(None, 140) == CUBE_BL
    available_boards.assert_awaited_with(True, keep_bootloaders=True)
    assert await firmware_install.target_board("matekh743") == MATEK
    assert await firmware_install.target_board("CubeOrange-BL") == CUBE_BL
    assert await firmware_install.target_board("MatekH743", 1013) == MATEK
    with pytest.raises(ValueError):
        await firmware_install.target_board("MatekH743", 140)
    with pytest.raises(ValueError):
        await firmware_install.target_board(None, 9)


@pytest.fixture(name="fake_autopilot")
def fixture_fake_autopilot(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> SimpleNamespace:
    fake = SimpleNamespace(
        current_board=MATEK,
        settings=SimpleNamespace(firmware_folder=tmp_path),
        available_boards=AsyncMock(return_value=[CUBE_BL, MATEK]),
        firmware_manager=MagicMock(),
        install_firmware_from_url=AsyncMock(),
        install_firmware_from_file=AsyncMock(),
        restore_default_firmware=AsyncMock(),
        change_board=AsyncMock(),
    )
    use_autopilot(monkeypatch, fake)
    monkeypatch.setattr(firmware_install, "install_jobs", FirmwareInstallJobManager())
    return fake


def router_client(router: APIRouter) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(router)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.fixture(name="client")
def fixture_client() -> httpx.AsyncClient:
    return router_client(index.index_router_v1)


@pytest.fixture(name="client_v2")
def fixture_client_v2() -> httpx.AsyncClient:
    return router_client(index_v2.index_router_v2)


@pytest.fixture(name="install_client", params=["v1", "v2"])
def fixture_install_client(request: pytest.FixtureRequest) -> httpx.AsyncClient:
    """Install requests are validated the same way by the blocking v1 routes and the streaming v2 ones."""
    return router_client(index.index_router_v1 if request.param == "v1" else index_v2.index_router_v2)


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
    fake_autopilot.available_boards.assert_awaited_once_with(True, keep_bootloaders=True)


async def test_v2_available_boards(fake_autopilot: SimpleNamespace) -> None:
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
    fake_autopilot.available_boards.assert_awaited_once_with(True, keep_bootloaders=True)


MATEK_FIRMWARES = [
    Firmware(board_id=1013, platform="MatekH743", name="OFFICIAL", url="https://fw/MatekH743/official.apj"),
    Firmware(board_id=1013, platform="MatekH743", name="BETA", url="https://fw/MatekH743/beta.apj"),
    Firmware(
        board_id=1013, platform="MatekH743-bdshot", name="OFFICIAL", url="https://fw/MatekH743-bdshot/official.apj"
    ),
]


@pytest.mark.parametrize(
    "version, expected",
    [("v1", MATEK_FIRMWARES[:2]), ("v2", MATEK_FIRMWARES)],
)
async def test_available_firmwares(fake_autopilot: SimpleNamespace, version: str, expected: List[Firmware]) -> None:
    fake_autopilot.get_available_firmwares = AsyncMock(return_value=MATEK_FIRMWARES)
    client = router_client(index.index_router_v1 if version == "v1" else index_v2.index_router_v2)
    response = await client.get("/available_firmwares", params={"vehicle": "Sub", "board_id": 1013})
    assert response.status_code == 200, response.text
    assert [Firmware.model_validate(firmware) for firmware in response.json()] == expected
    fake_autopilot.get_available_firmwares.assert_awaited_once_with(Vehicle.Sub, MATEK)


@pytest.mark.parametrize("version", ["v1", "v2"])
async def test_manual_board_has_no_firmwares(fake_autopilot: SimpleNamespace, tmp_path: Path, version: str) -> None:
    fake_autopilot.available_boards.return_value = [MATEK, detector_module.Detector.detect_manual()]
    fake_autopilot.get_available_firmwares = FirmwareManager(tmp_path, tmp_path, tmp_path).get_available_firmwares
    client = router_client(index.index_router_v1 if version == "v1" else index_v2.index_router_v2)
    response = await client.get("/available_firmwares", params={"vehicle": "Sub", "board_name": "Manual"})
    assert response.status_code == 200, response.text
    assert response.json() == []


def stream_lines(response: httpx.Response) -> List[List[str]]:
    return [[entry["stream"], entry["data"]] for entry in map(json.loads, response.text.splitlines())]


def stub_manager() -> AutoPilotManager:
    manager = AutoPilotManager.__new__(AutoPilotManager)
    manager._lifecycle_lock = asyncio.Lock()
    manager._current_board = None
    manager.should_be_running = False
    manager._settings_manager = MagicMock(settings=SimpleNamespace(preferred_board=None))
    return manager


@pytest.mark.usefixtures("fake_autopilot")
async def test_v1_board_round_trip_for_boards_without_legacy_platform(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    matek = (await client.get("/available_boards")).json()[1]
    assert matek["platform"] == "GenericSerial"

    manager = stub_manager()
    monkeypatch.setattr(manager, "available_boards", AsyncMock(return_value=[MATEK]))
    monkeypatch.setattr(manager, "_kill_ardupilot_locked", AsyncMock())
    monkeypatch.setattr(manager, "_start_ardupilot_locked", AsyncMock())
    use_autopilot(monkeypatch, manager)

    response = await client.post("/board", json=matek)
    assert response.status_code == 200, response.text
    assert manager.settings.preferred_board == FlightController.model_validate(matek)


def usb_port(device: str, product: str) -> FakePort:
    return FakePort(device, product=product, manufacturer="ArduPilot", pid=0x5740, serial_number="0123456789")


@pytest.mark.parametrize("new_path", ["/dev/ttyACM1", "/dev/ttyACM2"])
async def test_flashing_another_build_of_the_running_board(
    client_v2: httpx.AsyncClient, probes: FakeProbes, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, new_path: str
) -> None:
    probes.ports = [usb_port("/dev/ttyACM1", "MatekH743")]
    probes.mavlink = {"/dev/ttyACM1": 1013, "/dev/ttyACM2": 1013}
    firmware = tmp_path / "firmware.apj"

    async def flash(*_args: Any) -> Path:
        probes.ports = [usb_port(new_path, "MatekH743-bdshot")]
        return firmware

    async def kill() -> None:
        manager.should_be_running = False

    monkeypatch.setattr(detector_module, "is_running_as_root", lambda: False)
    manager = stub_manager()
    manager.firmware_manager = MagicMock(install_firmware_from_url=AsyncMock(side_effect=flash))
    monkeypatch.setattr(manager, "setup", AsyncMock())
    monkeypatch.setattr(manager, "start_mavlink_manager", AsyncMock())
    monkeypatch.setattr(manager, "_kill_ardupilot_locked", kill)
    use_autopilot(monkeypatch, manager)
    monkeypatch.setattr(firmware_install, "install_jobs", FirmwareInstallJobManager())

    await manager.change_board(MATEK)
    assert manager.current_board is not None and manager.current_board.name == "MatekH743"

    response = await client_v2.post("/install_firmware_from_url", params={"url": "https://fw", "make_default": True})
    assert response.status_code == 200
    lines = stream_lines(response)
    assert lines[-1] == ["control", "done"], lines
    assert not [line for line in lines if line[0] == "stderr"]

    bdshot = manager.current_board
    assert bdshot is not None
    assert (bdshot.name, bdshot.platform.name, bdshot.path) == ("MatekH743-bdshot", "MatekH743-bdshot", new_path)
    assert manager.settings.preferred_board == bdshot
    manager.firmware_manager.save_default_firmware.assert_called_once_with(firmware, bdshot.platform)


async def test_install_leaves_a_bootloader_in_its_bootloader(
    install_client: httpx.AsyncClient, probes: FakeProbes, monkeypatch: pytest.MonkeyPatch
) -> None:
    probes.ports = [usb_port("/dev/ttyACM0", "CubeOrange-BL")]
    probes.bootloader = {"/dev/ttyACM0": 140}
    monkeypatch.setattr(detector_module, "is_running_as_root", lambda: False)
    manager = stub_manager()
    install = AsyncMock()
    monkeypatch.setattr(manager, "install_firmware_from_url", install)
    use_autopilot(monkeypatch, manager)
    monkeypatch.setattr(firmware_install, "install_jobs", FirmwareInstallJobManager())

    response = await install_client.post(
        "/install_firmware_from_url", params={"url": "https://fw", "board_name": "CubeOrange-BL"}
    )
    assert response.status_code == 200, response.text
    (install_call,) = install.await_args_list
    flashed = install_call.args[1]
    assert (flashed.path, flashed.ardupilot_board_id) == ("/dev/ttyACM0", 140)
    assert probes.probed == ["/dev/ttyACM0"]
    assert not probes.booted, "the bootloader must still be there for the uploader"


@pytest.mark.parametrize("version", ["v1", "v2"])
async def test_board_list_leaves_a_bootloader_in_its_bootloader(
    probes: FakeProbes, monkeypatch: pytest.MonkeyPatch, version: str
) -> None:
    probes.ports = [usb_port("/dev/ttyACM0", "CubeOrange-BL")]
    probes.bootloader = {"/dev/ttyACM0": 140}
    monkeypatch.setattr(detector_module, "is_running_as_root", lambda: False)
    use_autopilot(monkeypatch, stub_manager())
    client = router_client(index.index_router_v1 if version == "v1" else index_v2.index_router_v2)

    response = await client.get("/available_boards")
    assert response.status_code == 200, response.text
    bootloader = response.json()[0]
    assert (bootloader["path"], bootloader["ardupilot_board_id"], bootloader["flags"]) == (
        "/dev/ttyACM0",
        140,
        ["is_bootloader"],
    )
    assert probes.probed == ["/dev/ttyACM0"]
    assert not probes.booted, "a board the user put in its bootloader may be about to be flashed"


async def test_switching_to_a_renamed_board_after_flashing(
    client: httpx.AsyncClient, fake_autopilot: SimpleNamespace
) -> None:
    bdshot = MATEK.model_copy(
        update={
            "name": "MatekH743-bdshot",
            "platform": Platform(name="MatekH743-bdshot", platform_type=PlatformType.Serial),
        }
    )
    fake_autopilot.current_board = FlightController(name="SITL", platform=Platform.SITL())
    fake_autopilot.available_boards = AsyncMock(return_value=[MATEK])

    async def flash(*_args: Any, **_kwargs: Any) -> None:
        fake_autopilot.available_boards.return_value = [bdshot]

    fake_autopilot.install_firmware_from_url.side_effect = flash

    response = await client.post("/install_firmware_from_url", params={"url": "https://fw", "board_name": "MatekH743"})
    assert response.status_code == 200, response.text
    assert response.json() is None
    fake_autopilot.change_board.assert_awaited_once_with(bdshot)


async def test_install_from_url_unknown_board(
    install_client: httpx.AsyncClient, fake_autopilot: SimpleNamespace
) -> None:
    response = await install_client.post(
        "/install_firmware_from_url", params={"url": "https://fw", "board_name": "Nope"}
    )
    assert response.status_code == 404
    fake_autopilot.install_firmware_from_url.assert_not_awaited()


async def test_install_from_file_invalid_firmware(
    install_client: httpx.AsyncClient, fake_autopilot: SimpleNamespace
) -> None:
    fake_autopilot.firmware_manager.validate_firmware.side_effect = InvalidFirmwareFile("Expected board_id 1013")
    response = await install_client.post(
        "/install_firmware_from_file", params={"board_name": "MatekH743"}, files={"binary": ("fw.apj", b"{}")}
    )
    assert response.status_code == 415
    assert not (fake_autopilot.settings.firmware_folder / "custom_firmware").exists()
    fake_autopilot.install_firmware_from_file.assert_not_awaited()


async def test_restore_without_default_firmware(
    install_client: httpx.AsyncClient, fake_autopilot: SimpleNamespace
) -> None:
    fake_autopilot.firmware_manager.is_default_firmware_available.return_value = False
    response = await install_client.post("/restore_default_firmware", params={"board_name": "MatekH743"})
    assert response.status_code == 404
    fake_autopilot.restore_default_firmware.assert_not_awaited()


async def test_install_routes_are_locked_while_busy(
    install_client: httpx.AsyncClient, fake_autopilot: SimpleNamespace
) -> None:
    with firmware_install.install_jobs.reserve():
        responses = [
            await install_client.post("/install_firmware_from_url", params={"url": "https://fw"}),
            await install_client.post("/install_firmware_from_file", files={"binary": ("fw.apj", b"{}")}),
            await install_client.post("/restore_default_firmware"),
        ]
    assert [response.status_code for response in responses] == [423, 423, 423]
    assert not (fake_autopilot.settings.firmware_folder / "custom_firmware").exists()


async def test_progress_without_running_install(client_v2: httpx.AsyncClient, fake_autopilot: SimpleNamespace) -> None:
    assert (await client_v2.get("/install_firmware_progress")).status_code == 404
    fake_autopilot.restore_default_firmware.assert_not_awaited()


async def test_install_from_file_streams_job(client_v2: httpx.AsyncClient, fake_autopilot: SimpleNamespace) -> None:
    custom_firmware = fake_autopilot.settings.firmware_folder / "custom_firmware"

    async def install(firmware: Path, *_args: Any, output_callback: OutputCallback) -> None:
        assert firmware.read_bytes() == b"{}"
        await output_callback("stdout", "flashing")

    fake_autopilot.install_firmware_from_file.side_effect = install
    response = await client_v2.post(
        "/install_firmware_from_file", params={"board_name": "MatekH743"}, files={"binary": ("fw.apj", b"{}")}
    )
    assert response.status_code == 200
    assert stream_lines(response) == [
        ["stdout", "Stopping autopilot"],
        ["stdout", "flashing"],
        ["stdout", "Autopilot restarted"],
        ["stdout", "Cleaned up temporary firmware file"],
        ["control", "done"],
    ]
    assert not custom_firmware.exists()


async def test_progress_replays_running_install(client_v2: httpx.AsyncClient, fake_autopilot: SimpleNamespace) -> None:
    release = asyncio.Event()

    async def restore(*_args: Any, output_callback: OutputCallback) -> None:
        await output_callback("stdout", "flashing")
        await release.wait()

    fake_autopilot.restore_default_firmware.side_effect = restore
    install = asyncio.create_task(client_v2.post("/restore_default_firmware", params={"board_name": "MatekH743"}))
    while firmware_install.install_jobs.running_job is None:
        await asyncio.sleep(0.01)
    progress = asyncio.create_task(client_v2.get("/install_firmware_progress"))
    await asyncio.sleep(0.05)
    release.set()

    install_response, progress_response = await install, await progress
    assert progress_response.status_code == 200
    assert stream_lines(progress_response) == stream_lines(install_response)
    assert stream_lines(progress_response)[:2] == [["stdout", "Stopping autopilot"], ["stdout", "flashing"]]
    assert stream_lines(progress_response)[-1] == ["control", "done"]
    assert (await client_v2.get("/install_firmware_progress")).status_code == 404


async def test_v1_install_from_file_waits_for_the_job(
    client: httpx.AsyncClient, fake_autopilot: SimpleNamespace
) -> None:
    custom_firmware = fake_autopilot.settings.firmware_folder / "custom_firmware"
    response = await client.post(
        "/install_firmware_from_file", params={"board_name": "MatekH743"}, files={"binary": ("fw.apj", b"{}")}
    )
    assert response.status_code == 200, response.text
    assert response.json() is None
    fake_autopilot.install_firmware_from_file.assert_awaited_once()
    assert not custom_firmware.exists()
    assert firmware_install.install_jobs.running_job is None


async def test_v1_install_failure_is_an_http_error(client: httpx.AsyncClient, fake_autopilot: SimpleNamespace) -> None:
    fake_autopilot.restore_default_firmware.side_effect = RuntimeError("Program CRC failed")
    response = await client.post("/restore_default_firmware", params={"board_name": "MatekH743"})
    assert response.status_code == 500
    assert response.json()["detail"] == "Error: Program CRC failed"
    assert firmware_install.install_jobs.running_job is None
