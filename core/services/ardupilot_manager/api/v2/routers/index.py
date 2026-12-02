from typing import Any, List, Optional

from api import firmware_install
from api.firmware_install import (
    start_install_from_file,
    start_install_from_url,
    start_restore_default_firmware,
    stream_install_job,
    target_board,
)
from api.http_errors import index_to_http_exception
from autopilot_manager import AutoPilotManager
from fastapi import APIRouter, File, HTTPException, UploadFile, status
from fastapi.responses import HTMLResponse
from fastapi_versioning import versioned_api_route
from typedefs import Firmware, FlightController, Parameters, Vehicle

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
    """Return the running board.

    `platform.name` is the ArduPilot manifest platform name and `platform.platform_type` is serialized with
    capitalized values ("Serial", "Linux", "SITL", "Unknown", "Manual").
    """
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


@index_router_v2.get(
    "/available_firmwares",
    response_model=List[Firmware],
    summary="Retrieve dictionary of available firmwares versions with their respective URL.",
)
@index_to_http_exception
async def get_available_firmwares(
    vehicle: Vehicle,
    board_name: Optional[str] = None,
    board_id: Optional[int] = None,
) -> Any:
    """List the firmwares available for the board.

    The platform of the first firmware is the backend's preferred platform for the board, the one it would install
    by itself. Other platforms built for the same board id (variants like "-bdshot") follow it.
    """
    return await autopilot.get_available_firmwares(vehicle, await target_board(board_name, board_id))


@index_router_v2.post("/install_firmware_from_url", summary="Install firmware for given URL.")
@index_to_http_exception
async def install_firmware_from_url(
    url: str,
    board_name: Optional[str] = None,
    make_default: bool = False,
    parameters: Optional[Parameters] = None,
    auto_switch_board: bool = True,
) -> Any:
    """Stream the install log as NDJSON {"stream", "data"} lines, ending with a "control" line: "done" or "error"."""
    job = await start_install_from_url(url, board_name, make_default, parameters, auto_switch_board)
    return stream_install_job(job)


@index_router_v2.post("/install_firmware_from_file", summary="Install firmware from user file.")
@index_to_http_exception
async def install_firmware_from_file(
    binary: UploadFile = File(...),
    board_name: Optional[str] = None,
    parameters: Optional[Parameters] = None,
) -> Any:
    """Stream the install log as NDJSON {"stream", "data"} lines, ending with a "control" line: "done" or "error"."""
    return stream_install_job(await start_install_from_file(binary, board_name, parameters))


@index_router_v2.post("/restore_default_firmware", summary="Restore default firmware.")
@index_to_http_exception
async def restore_default_firmware(board_name: Optional[str] = None) -> Any:
    """Stream the install log as NDJSON {"stream", "data"} lines, ending with a "control" line: "done" or "error"."""
    return stream_install_job(await start_restore_default_firmware(board_name))


@index_router_v2.get("/install_firmware_progress", summary="Follow the firmware install currently running.")
@index_to_http_exception
async def install_firmware_progress() -> Any:
    """Stream the log of the running firmware install from its start, ending with its final control line.

    Finished installs are not replayed, so a client never mistakes an old result for a live install.
    """
    job = firmware_install.install_jobs.running_job
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No firmware install running.")
    return stream_install_job(job)
