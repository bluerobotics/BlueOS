#! /usr/bin/env python3

import argparse
import asyncio
import logging
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, List, Optional

from commonwealth.utils.apis import (
    GenericErrorHandlingRoute,
    PrettyJSONResponse,
    StackedHTTPException,
    use_local_docs_assets,
)
from commonwealth.utils.logs import InterceptHandler, init_logger
from commonwealth.utils.sentry_config import init_sentry_async
from exceptions import BusyError, HotspotNotSupported, InterfaceNotFound
from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.staticfiles import StaticFiles
from fastapi_versioning import VersionedFastAPI, version
from loguru import logger
from tabulate import tabulate  # type: ignore
from typedefs import (
    HotspotInterface,
    HotspotStatus,
    SavedWifiNetwork,
    ScannedWifiNetwork,
    WifiCredentials,
)
from uvicorn import Config, Server
from wifi_handlers.AbstractWifiHandler import AbstractWifiManager
from wifi_handlers.networkmanager.networkmanager import NetworkManagerWifi
from wifi_handlers.wpa_supplicant.WifiManager import WifiManager

FRONTEND_FOLDER = Path.joinpath(Path(__file__).parent.absolute(), "frontend")
SERVICE_NAME = "wifi-manager"

logging.basicConfig(handlers=[InterceptHandler()], level=0)
init_logger(SERVICE_NAME)

logger.info("Starting Wifi Manager.")
wpa_manager = WifiManager()
network_manager = NetworkManagerWifi()
wifi_manager: Optional[AbstractWifiManager] = None


app = FastAPI(
    title="WiFi Manager API",
    description="WiFi Manager is responsible for managing WiFi connections on BlueOS.",
    default_response_class=PrettyJSONResponse,
)
app.router.route_class = GenericErrorHandlingRoute


@contextmanager
def interface_not_found_as_404() -> Iterator[None]:
    # Cards can be unplugged at any time, including in the middle of a request
    try:
        yield
    except InterfaceNotFound as error:
        raise StackedHTTPException(status_code=status.HTTP_404_NOT_FOUND, error=error) from error


def require_wifi_manager() -> AbstractWifiManager:
    # The server still starts when no implementation can work on this host
    if wifi_manager is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="No wifi manager is available.")
    return wifi_manager


async def wifi_interface(
    interface: Optional[str] = None, manager: AbstractWifiManager = Depends(require_wifi_manager)
) -> Optional[str]:
    """Wifi interface to operate on, the default one when not provided."""
    with interface_not_found_as_404():
        await manager.validate_interface(interface)
    return interface


@app.get("/interfaces", response_model=List[str], summary="Retrieve available wifi interfaces.")
@version(1, 0)
async def interfaces(manager: AbstractWifiManager = Depends(require_wifi_manager)) -> Any:
    return await manager.get_interfaces()


@app.get("/status", summary="Retrieve status of wifi manager.")
@version(1, 0)
async def network_status(
    interface: Optional[str] = Depends(wifi_interface), manager: AbstractWifiManager = Depends(require_wifi_manager)
) -> Any:
    with interface_not_found_as_404():
        wifi_status = await manager.status(interface)
    for line in tabulate(list(vars(wifi_status).items())).splitlines():
        logger.info(line)
    return wifi_status


@app.get("/scan", response_model=List[ScannedWifiNetwork], summary="Retrieve available wifi networks.")
@version(1, 0)
async def scan(
    interface: Optional[str] = Depends(wifi_interface), manager: AbstractWifiManager = Depends(require_wifi_manager)
) -> Any:
    try:
        with interface_not_found_as_404():
            available_networks = await manager.get_wifi_available(interface)
        return available_networks
    except BusyError as error:
        raise StackedHTTPException(status_code=status.HTTP_425_TOO_EARLY, error=error) from error


@app.get("/saved", response_model=List[SavedWifiNetwork], summary="Retrieve saved wifi networks.")
@version(1, 0)
async def saved(manager: AbstractWifiManager = Depends(require_wifi_manager)) -> Any:
    return await manager.get_saved_wifi_network()


@app.post("/connect", summary="Connect to wifi network.")
@version(1, 0)
async def connect(
    credentials: WifiCredentials,
    hidden: bool = False,
    interface: Optional[str] = Depends(wifi_interface),
    manager: AbstractWifiManager = Depends(require_wifi_manager),
) -> Any:
    with interface_not_found_as_404():
        await manager.try_connect_to_network(credentials, hidden, interface)


@app.post("/remove", summary="Remove saved wifi network.")
@version(1, 0)
async def remove(ssid: str, manager: AbstractWifiManager = Depends(require_wifi_manager)) -> Any:
    logger.info(f"Processing remove request for SSID: {ssid}")
    saved_networks = await manager.get_saved_wifi_network()
    if not any(network.ssid == ssid for network in saved_networks):
        logger.info(f"Network '{ssid}' is unknown.")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Network '{ssid}' not saved.")
    await manager.remove_network(ssid)
    logger.info(f"Successfully removed '{ssid}'.")


@app.get("/disconnect", summary="Disconnect from wifi network.")
@version(1, 0)
async def disconnect(
    interface: Optional[str] = Depends(wifi_interface), manager: AbstractWifiManager = Depends(require_wifi_manager)
) -> Any:
    with interface_not_found_as_404():
        await manager.disconnect(interface)
    logger.info("Successfully disconnected from network.")


@app.get("/hotspot", summary="Get hotspot state.")
@version(1, 0)
async def hotspot_state(manager: AbstractWifiManager = Depends(require_wifi_manager)) -> Any:
    return await manager.hotspot_is_running()


@app.get("/hotspot_extended_status", summary="Get extended hotspot status.")
@version(1, 0)
async def hotspot_extended_state(manager: AbstractWifiManager = Depends(require_wifi_manager)) -> HotspotStatus:
    return HotspotStatus(supported=await manager.supports_hotspot(), enabled=await manager.hotspot_is_running())


@app.post("/hotspot", summary="Enable/disable hotspot.")
@version(1, 0)
async def toggle_hotspot(enable: bool, manager: AbstractWifiManager = Depends(require_wifi_manager)) -> Any:
    if enable:
        return await manager.enable_hotspot()
    return await manager.disable_hotspot()


@app.post("/smart_hotspot", summary="Enable/disable smart-hotspot.")
@version(1, 0)
def toggle_smart_hotspot(enable: bool, manager: AbstractWifiManager = Depends(require_wifi_manager)) -> Any:
    if enable:
        manager.enable_smart_hotspot()
        return
    manager.disable_smart_hotspot()


@app.get("/smart_hotspot", summary="Check if smart-hotspot is enabled.")
@version(1, 0)
def check_smart_hotspot(manager: AbstractWifiManager = Depends(require_wifi_manager)) -> Any:
    return manager.is_smart_hotspot_enabled()


@app.get("/hotspot_interface", response_model=Optional[str], summary="Get the wifi interface hosting the hotspot.")
@version(1, 0)
async def get_hotspot_interface(manager: AbstractWifiManager = Depends(require_wifi_manager)) -> Any:
    return await manager.hotspot_interface()


@app.get(
    "/hotspot_interfaces",
    response_model=List[HotspotInterface],
    summary="Retrieve wifi interfaces that can host the hotspot.",
)
@version(1, 0)
async def get_hotspot_interfaces(manager: AbstractWifiManager = Depends(require_wifi_manager)) -> Any:
    return await manager.hotspot_interfaces()


@app.post("/hotspot_interface", summary="Set the wifi interface hosting the hotspot.")
@version(1, 0)
async def set_hotspot_interface(interface: str, manager: AbstractWifiManager = Depends(require_wifi_manager)) -> Any:
    try:
        # The handler checks the card itself, since a dedicated hotspot card is not listed as a client interface
        with interface_not_found_as_404():
            await manager.set_hotspot_interface(interface)
    except HotspotNotSupported as error:
        raise StackedHTTPException(status_code=status.HTTP_400_BAD_REQUEST, error=error) from error


@app.post("/hotspot_credentials", summary="Update hotspot credentials.")
@version(1, 0)
async def set_hotspot_credentials(
    credentials: WifiCredentials, manager: AbstractWifiManager = Depends(require_wifi_manager)
) -> Any:
    await manager.set_hotspot_credentials(credentials)


@app.get("/hotspot_credentials", summary="Get hotspot credentials.")
@version(1, 0)
def get_hotspot_credentials(manager: AbstractWifiManager = Depends(require_wifi_manager)) -> Any:
    return manager.hotspot_credentials()


app = VersionedFastAPI(app, version="1.0.0", prefix_format="/v{major}.{minor}", enable_latest=True)
use_local_docs_assets(app)
app.mount("/", StaticFiles(directory=str(FRONTEND_FOLDER), html=True))


async def main() -> None:
    await init_sentry_async(SERVICE_NAME)

    parser = argparse.ArgumentParser(description="Abstraction CLI for WifiManager configuration.")
    candidates = [wpa_manager, network_manager]

    for implementation in candidates:
        implementation.add_arguments(parser)

    # we need to configure all arguments before parsing them, hence two loops
    for implementation in candidates:
        implementation.configure(parser.parse_args())

    # Running uvicorn with log disabled so loguru can handle it
    config = Config(app=app, host="0.0.0.0", port=9000, log_config=None)
    server = Server(config)

    # pylint: disable=global-statement
    global wifi_manager
    for implementation in candidates:
        can_work = await implementation.can_work()
        logger.info(f"{implementation} can work: {can_work}")
        if can_work:
            logger.info(f"Using {implementation} as wifi manager.")
            await implementation.start()
            wifi_manager = implementation
            break

    await server.serve()


if __name__ == "__main__":
    asyncio.run(main())
