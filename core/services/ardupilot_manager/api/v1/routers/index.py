from typing import Any, List, Optional

from api.firmware_install import (
    start_install_from_file,
    start_install_from_url,
    start_restore_default_firmware,
    target_board,
    wait_install_job,
)
from api.http_errors import index_to_http_exception
from autopilot_manager import AutoPilotManager
from commonwealth.mavlink_comm.exceptions import (
    FetchUpdatedMessageFail,
    MavlinkMessageReceiveFail,
    MavlinkMessageSendFail,
)
from commonwealth.mavlink_comm.typedefs import FirmwareInfo, MavlinkVehicleType
from fastapi import APIRouter, Body, File, Query, UploadFile, status
from fastapi.responses import PlainTextResponse
from fastapi_versioning import versioned_api_route
from loguru import logger
from typedefs import (
    Firmware,
    FlightController,
    FlightControllerV1,
    Parameters,
    Serial,
    SITLFrame,
    TLogMode,
    Vehicle,
)

index_router_v1 = APIRouter(
    tags=["index_v1"],
    route_class=versioned_api_route(1, 0),
    responses={status.HTTP_404_NOT_FOUND: {"description": "Not found"}},
)

autopilot = AutoPilotManager()


# By default, all REST resources should have its own router, but as some of them does not implement
# all the CRUD operations, we gonna keep ones that have less than 2 endpoints in the index router.


@index_router_v1.put("/serials", status_code=status.HTTP_200_OK)
@index_to_http_exception
def update_serials(serials: List[Serial] = Body(...)) -> Any:
    autopilot.update_serials(serials)


@index_router_v1.get("/serials", response_model=List[Serial])
@index_to_http_exception
def get_serials() -> Any:
    return autopilot.get_serials()


@index_router_v1.get("/firmware_info", response_model=FirmwareInfo, summary="Get version and type of current firmware.")
@index_to_http_exception
async def get_firmware_info() -> Any:
    if not autopilot.current_board:
        message = "No board running, firmware information is unavailable"
        logger.warning(message)
        return PlainTextResponse(message, status_code=503)
    try:
        return await autopilot.vehicle_manager.get_firmware_info()
    except ValueError:
        return PlainTextResponse("Failed to get autopilot version", status_code=500)
    except MavlinkMessageSendFail:
        return PlainTextResponse("Timed out requesting Firmware Info message", status_code=500)


@index_router_v1.get("/vehicle_type", response_model=MavlinkVehicleType, summary="Get mavlink vehicle type.")
@index_to_http_exception
async def get_vehicle_type() -> Any:
    if not autopilot.current_board:
        message = "No board running, vehicle type is unavailable"
        logger.warning(message)
        return PlainTextResponse(message, status_code=503)
    try:
        return await autopilot.vehicle_manager.get_vehicle_type()
    except FetchUpdatedMessageFail as error:
        return PlainTextResponse(f"Timed out fetching message: {error}", status_code=500)
    except MavlinkMessageReceiveFail as error:
        return PlainTextResponse(f"Failed to get vehicle type: {error}", status_code=500)


@index_router_v1.post("/sitl_frame", summary="Set SITL Frame type.")
@index_to_http_exception
async def set_sitl_frame(frame: SITLFrame) -> Any:
    return autopilot.set_sitl_frame(frame)


@index_router_v1.get("/sitl_frame", response_model=SITLFrame, summary="Get current SITL Frame type.")
@index_to_http_exception
async def get_sitl_frame() -> Any:
    return autopilot.current_sitl_frame


@index_router_v1.get("/firmware_vehicle_type", response_model=str, summary="Get firmware vehicle type.")
@index_to_http_exception
async def get_firmware_vehicle_type() -> Any:
    if not autopilot.current_board:
        raise RuntimeError("Cannot fetch vehicle type info as there's no board running.")
    return await autopilot.vehicle_manager.get_firmware_vehicle_type()


@index_router_v1.get(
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
    """List the firmwares of the backend's preferred platform for the board, the one it would install by itself.

    Use the v2 route to also get the other platforms built for the same board id (variants like "-bdshot").
    """
    firmwares = await autopilot.get_available_firmwares(vehicle, await target_board(board_name, board_id))
    return [firmware for firmware in firmwares if firmware.platform == firmwares[0].platform]


@index_router_v1.post("/install_firmware_from_url", summary="Install firmware for given URL.")
@index_to_http_exception
async def install_firmware_from_url(
    url: str,
    board_name: Optional[str] = None,
    make_default: bool = False,
    parameters: Optional[Parameters] = None,
    auto_switch_board: bool = True,
) -> Any:
    await wait_install_job(await start_install_from_url(url, board_name, make_default, parameters, auto_switch_board))


@index_router_v1.post("/install_firmware_from_file", summary="Install firmware from user file.")
@index_to_http_exception
async def install_firmware_from_file(
    binary: UploadFile = File(...),
    board_name: Optional[str] = None,
    parameters: Optional[Parameters] = None,
) -> Any:
    await wait_install_job(await start_install_from_file(binary, board_name, parameters))


@index_router_v1.get(
    "/board", response_model=Optional[FlightControllerV1], summary="Check what is the current running board."
)
@index_to_http_exception
def get_board() -> Any:
    if autopilot.current_board is None:
        return None
    return FlightControllerV1.from_flight_controller(autopilot.current_board)


@index_router_v1.post("/board", summary="Set board to be used.")
@index_to_http_exception
async def set_board(board: FlightController, sitl_frame: SITLFrame = SITLFrame.VECTORED) -> Any:
    autopilot.current_sitl_frame = sitl_frame
    await autopilot.change_board(board)


@index_router_v1.post("/restart", summary="Restart the autopilot with current set options.")
@index_to_http_exception
async def restart() -> Any:
    logger.debug("Restarting ardupilot...")
    await autopilot.restart_ardupilot()
    logger.debug("Ardupilot successfully restarted.")


@index_router_v1.post("/start", summary="Start the autopilot.")
@index_to_http_exception
async def start() -> Any:
    logger.debug("Starting ardupilot...")
    autopilot.set_start_on_boot(True)
    await autopilot.start_ardupilot()
    logger.debug("Ardupilot successfully started.")


@index_router_v1.post("/preferred_router", summary="Set the preferred MAVLink router.")
@index_to_http_exception
async def set_preferred_router(router: str, tlog_mode: Optional[TLogMode] = None) -> Any:
    logger.debug("Setting preferred Router")
    await autopilot.set_preferred_router(router, tlog_mode)
    logger.debug(f"Preferred Router successfully set to {router}")


@index_router_v1.get("/preferred_router", summary="Retrieve preferred router")
@index_to_http_exception
def preferred_router() -> Any:
    return autopilot.load_preferred_router()


@index_router_v1.get("/tlog_mode", response_model=Optional[TLogMode], summary="Retrieve tlog mode")
@index_to_http_exception
def get_tlog_mode() -> Any:
    if not autopilot.mavlink_manager.supports_tlog():
        return None
    return autopilot.load_tlog_mode()


@index_router_v1.get("/available_routers", summary="Retrieve preferred router")
@index_to_http_exception
def available_routers() -> Any:
    return autopilot.get_available_routers()


@index_router_v1.post("/stop", summary="Stop the autopilot.")
@index_to_http_exception
async def stop() -> Any:
    logger.debug("Stopping ardupilot...")
    autopilot.set_start_on_boot(False)
    await autopilot.kill_ardupilot()
    logger.debug("Ardupilot successfully stopped.")


@index_router_v1.post("/restore_default_firmware", summary="Restore default firmware.")
@index_to_http_exception
async def restore_default_firmware(board_name: Optional[str] = None) -> Any:
    await wait_install_job(await start_restore_default_firmware(board_name))


@index_router_v1.get(
    "/available_boards", response_model=List[FlightControllerV1], summary="Retrieve list of connected boards."
)
@index_to_http_exception
async def available_boards() -> Any:
    return [
        FlightControllerV1.from_flight_controller(board)
        for board in await autopilot.available_boards(True, keep_bootloaders=True)
    ]


@index_router_v1.post("/system_id", summary="Set the vehicle's system id.")
@index_to_http_exception
async def set_system_id(value: int = Query(ge=1, le=255)) -> Any:
    if not autopilot.current_board:
        message = "No board running, system ID is unavailable"
        logger.warning(message)
        return PlainTextResponse(message, status_code=503)

    await autopilot.vehicle_manager.set_system_id(value)
