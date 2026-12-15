#! /usr/bin/env python3

import argparse
import asyncio
import logging
from pathlib import Path
from typing import Any, List, Optional

import radio
from commonwealth.utils.apis import (
    GenericErrorHandlingRoute,
    PrettyJSONResponse,
    StackedHTTPException,
    use_local_docs_assets,
)
from commonwealth.utils.logs import InterceptHandler, init_logger
from commonwealth.utils.sentry_config import init_sentry_async
from exceptions import BusyError, CountryLinkError
from fastapi import FastAPI, HTTPException, Query, status
from fastapi.staticfiles import StaticFiles
from fastapi_versioning import VersionedFastAPI, version
from loguru import logger
from tabulate import tabulate  # type: ignore
from typedefs import (
    Country,
    HotspotStatus,
    RegulatoryCountry,
    RfkillStatus,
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


@app.get("/status", summary="Retrieve status of wifi manager.")
@version(1, 0)
async def network_status() -> Any:
    assert wifi_manager is not None
    wifi_status = await wifi_manager.status()
    for line in tabulate(list(vars(wifi_status).items())).splitlines():
        logger.info(line)
    return wifi_status


@app.get("/scan", response_model=List[ScannedWifiNetwork], summary="Retrieve available wifi networks.")
@version(1, 0)
async def scan() -> Any:
    assert wifi_manager is not None
    try:
        available_networks = await wifi_manager.get_wifi_available()
        return available_networks
    except BusyError as error:
        raise StackedHTTPException(status_code=status.HTTP_425_TOO_EARLY, error=error) from error


@app.get("/saved", response_model=List[SavedWifiNetwork], summary="Retrieve saved wifi networks.")
@version(1, 0)
async def saved() -> Any:
    assert wifi_manager is not None
    saved_networks = await wifi_manager.get_saved_wifi_network()
    return saved_networks


@app.post("/connect", summary="Connect to wifi network.")
@version(1, 0)
async def connect(credentials: WifiCredentials, hidden: bool = False) -> Any:
    assert wifi_manager is not None
    await wifi_manager.try_connect_to_network(credentials, hidden)


@app.post("/remove", summary="Remove saved wifi network.")
@version(1, 0)
async def remove(ssid: str) -> Any:
    assert wifi_manager is not None
    logger.info(f"Processing remove request for SSID: {ssid}")
    saved_networks = await wifi_manager.get_saved_wifi_network()
    if not any(network.ssid == ssid for network in saved_networks):
        logger.info(f"Network '{ssid}' is unknown.")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Network '{ssid}' not saved.")
    await wifi_manager.remove_network(ssid)
    logger.info(f"Successfully removed '{ssid}'.")


@app.get("/disconnect", summary="Disconnect from wifi network.")
@version(1, 0)
async def disconnect() -> Any:
    assert wifi_manager is not None
    await wifi_manager.disconnect()
    logger.info("Successfully disconnected from network.")


@app.get("/hotspot", summary="Get hotspot state.")
@version(1, 0)
async def hotspot_state() -> Any:
    assert wifi_manager is not None
    return await wifi_manager.hotspot_is_running()


@app.get("/hotspot_extended_status", summary="Get extended hotspot status.")
@version(1, 0)
async def hotspot_extended_state() -> HotspotStatus:
    assert wifi_manager is not None
    return HotspotStatus(
        supported=await wifi_manager.supports_hotspot(), enabled=await wifi_manager.hotspot_is_running()
    )


@app.post("/hotspot", summary="Enable/disable hotspot.")
@version(1, 0)
async def toggle_hotspot(enable: bool) -> Any:
    assert wifi_manager is not None
    if enable:
        return await wifi_manager.enable_hotspot()
    return await wifi_manager.disable_hotspot()


@app.post("/smart_hotspot", summary="Enable/disable smart-hotspot.")
@version(1, 0)
def toggle_smart_hotspot(enable: bool) -> Any:
    assert wifi_manager is not None
    if enable:
        wifi_manager.enable_smart_hotspot()
        return
    wifi_manager.disable_smart_hotspot()


@app.get("/smart_hotspot", summary="Check if smart-hotspot is enabled.")
@version(1, 0)
def check_smart_hotspot() -> Any:
    assert wifi_manager is not None
    return wifi_manager.is_smart_hotspot_enabled()


@app.post("/hotspot_credentials", summary="Update hotspot credentials.")
@version(1, 0)
async def set_hotspot_credentials(credentials: WifiCredentials) -> Any:
    assert wifi_manager is not None
    await wifi_manager.set_hotspot_credentials(credentials)


@app.get("/hotspot_credentials", summary="Get hotspot credentials.")
@version(1, 0)
def get_hotspot_credentials() -> Any:
    assert wifi_manager is not None
    return wifi_manager.hotspot_credentials()


@app.get("/rfkill", response_model=RfkillStatus, summary="Get the rfkill state of the wifi radio.")
@version(1, 0)
async def get_rfkill() -> Any:
    if wifi_manager is None:
        return await radio.rfkill_status()
    return await wifi_manager.rfkill_status()


@app.post("/rfkill/unblock", response_model=RfkillStatus, summary="Unblock the wifi radio.")
@version(1, 0)
async def unblock_rfkill() -> Any:
    if wifi_manager is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="No wifi manager available.")
    await wifi_manager.rfkill_unblock()
    rfkill = await wifi_manager.rfkill_status()
    # The button is hidden when the radio is blocked by hardware, so this is only reachable through the API
    if rfkill.hard_blocked:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Wifi radio is blocked by hardware.")
    return rfkill


@app.get("/countries", response_model=List[Country], summary="Get the regulatory countries supported by the system.")
@version(1, 0)
async def get_countries() -> Any:
    return await radio.supported_countries()


@app.get("/country", response_model=RegulatoryCountry, summary="Get the regulatory country.")
@version(1, 0)
async def get_country() -> Any:
    code = await radio.current_country()
    if code is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Could not read the country.")
    return RegulatoryCountry(code=code)


@app.post("/country", response_model=RegulatoryCountry, summary="Set the regulatory country.")
@version(1, 0)
async def set_country(code: str = Query(..., pattern=f"^{radio.COUNTRY_CODE_PATTERN}$")) -> Any:
    if wifi_manager is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="No wifi manager available.")
    try:
        await radio.check_supported(code)
    except radio.CountryDatabaseError as error:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error)) from error
    try:
        await wifi_manager.set_country(code)
    except CountryLinkError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    return RegulatoryCountry(code=code)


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
            # Installs that shipped with the radio soft-blocked would otherwise never scan nor host a hotspot. Only
            # done here, and not when the hotspot starts, so the watchdog never overrides a deliberate block
            try:
                await wifi_manager.unblock_while_country_is_unset()
            except Exception:
                logger.exception("Could not unblock the wifi radio.")
            try:
                await wifi_manager.apply_saved_country()
            except Exception:
                # The service has to come up even if the host can't apply it, or the UI can't change it
                logger.exception("Could not apply the saved regulatory country.")
            break

    await server.serve()


if __name__ == "__main__":
    asyncio.run(main())
