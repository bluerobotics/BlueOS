import asyncio
import os
import shutil
from pathlib import Path
from typing import Any, List, Optional, Tuple

from api.v1.routers import index as index_v1
from api.v1.routers.index import index_to_http_exception
from autopilot_manager import AutoPilotManager
from commonwealth.utils.decorators import single_threaded
from fastapi import APIRouter, File, UploadFile, status
from fastapi.responses import HTMLResponse
from fastapi_versioning import versioned_api_route
from typedefs import FlightController, FlightControllerFlags, Parameters

index_router_v2 = APIRouter(
    tags=["index_v2"],
    route_class=versioned_api_route(2, 0),
    responses={status.HTTP_404_NOT_FOUND: {"description": "Not found"}},
)

autopilot = AutoPilotManager()


@index_router_v2.get("/", status_code=status.HTTP_200_OK)
async def root_v2() -> HTMLResponse:
    html_content = """
    <html>
        <head>
            <title>AutoPilot Manager</title>
        </head>
    </html>
    """
    return HTMLResponse(content=html_content, status_code=200)


@index_router_v2.get(
    "/board", response_model=Optional[FlightController], summary="Check what is the current running board."
)
@index_to_http_exception
def get_board() -> Any:
    return autopilot.current_board


@index_router_v2.get(
    "/available_boards", response_model=List[FlightController], summary="Retrieve list of connected boards."
)
@index_to_http_exception
async def available_boards() -> Any:
    """List the connected boards, bootloaders included.

    `platform.name` is the ArduPilot manifest platform name and `platform.platform_type` is serialized with
    capitalized values ("Serial", "Linux", "SITL", "Unknown", "Manual").
    """
    return await autopilot.available_boards(True)


@index_router_v2.post("/install_firmware_from_url", summary="Install firmware for given URL.")
@index_to_http_exception
@single_threaded(callback=index_v1.raise_lock)
async def install_firmware_from_url(
    url: str,
    board_name: Optional[str] = None,
    make_default: bool = False,
    parameters: Optional[Parameters] = None,
    auto_switch_board: bool = True,
) -> Any:
    board = await index_v1.target_board(board_name)

    async def post_install_callback(output_queue: asyncio.Queue[Tuple[str, str]]) -> None:
        # In some cases user might install a firmware that implies in a board change but this is not reflected,
        # so if the board is different from the current one, we change it.
        if (
            auto_switch_board
            and board
            and autopilot.current_board
            and autopilot.current_board.name != board.name
            and FlightControllerFlags.is_bootloader not in board.flags
        ):
            await autopilot.change_board(board)
            await output_queue.put(("stdout", f"Switched to board {board.name}"))

    return await index_v1.streaming_firmware_operation(
        autopilot.install_firmware_from_url,
        url,
        board,
        make_default,
        parameters,
        post_install_callback=post_install_callback,
    )


@index_router_v2.post("/install_firmware_from_file", summary="Install firmware from user file.")
@index_to_http_exception
@single_threaded(callback=index_v1.raise_lock)
async def install_firmware_from_file(
    binary: UploadFile = File(...),
    board_name: Optional[str] = None,
    parameters: Optional[Parameters] = None,
) -> Any:
    try:
        custom_firmware = Path.joinpath(autopilot.settings.firmware_folder, "custom_firmware")
        with open(custom_firmware, "wb") as buffer:
            shutil.copyfileobj(binary.file, buffer)
    finally:
        binary.file.close()

    board = await index_v1.target_board(board_name)

    async def pre_install_callback(output_queue: asyncio.Queue[Tuple[str, str]]) -> None:
        await output_queue.put(("stdout", "Firmware file uploaded"))

    async def post_install_callback(output_queue: asyncio.Queue[Tuple[str, str]]) -> None:
        if custom_firmware and os.path.exists(custom_firmware):
            os.remove(custom_firmware)
            await output_queue.put(("stdout", "Cleaned up temporary firmware file"))

    return await index_v1.streaming_firmware_operation(
        autopilot.install_firmware_from_file,
        custom_firmware,
        board,
        parameters,
        pre_install_callback=pre_install_callback,
        post_install_callback=post_install_callback,
    )


@index_router_v2.post("/restore_default_firmware", summary="Restore default firmware.")
@index_to_http_exception
async def restore_default_firmware(board_name: Optional[str] = None) -> Any:
    board = await index_v1.target_board(board_name)
    return await index_v1.streaming_firmware_operation(
        autopilot.restore_default_firmware,
        board,
    )
