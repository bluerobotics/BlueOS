import asyncio
from typing import Any

from calibration.job import calibrate
from calibration.typedefs import ConfirmPosition, StartCalibration
from clients.mavlink import open_autopilot_link, read_vehicle
from commonwealth.jobs.bus import ZenohBus
from commonwealth.jobs.job import Cancel, JobRef, Refused
from commonwealth.jobs.kernel import Kernel, UnknownJob
from config import SERVICE_NAME
from fastapi import APIRouter, HTTPException, status
from fastapi_versioning import versioned_api_route

jobs_router_v1 = APIRouter(
    tags=["jobs_v1"],
    route_class=versioned_api_route(1, 0),
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "Unknown job"},
        status.HTTP_409_CONFLICT: {"description": "Refused"},
    },
)

# Only one job writes to the vehicle at a time; every kind that writes to it shares this lock
VEHICLE_WRITE_LOCK = asyncio.Lock()
CALIBRATE = calibrate(open_autopilot_link, read_vehicle, VEHICLE_WRITE_LOCK)
bus = ZenohBus(SERVICE_NAME)
kernel = Kernel(bus, [CALIBRATE])


def signal(job: JobRef) -> JobRef:
    try:
        return kernel.signal(job)
    except UnknownJob as error:
        detail = {"code": "unknown_job", "params": {"job_id": job.job_id}}
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail) from error


@jobs_router_v1.post("/command/calibrate")
async def calibrate_command(request: StartCalibration) -> JobRef:
    try:
        return await kernel.submit(CALIBRATE, request)
    except Refused as error:
        detail = {"code": error.code, "params": error.params}
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail) from error


@jobs_router_v1.post("/command/confirm_position")
async def confirm_position(request: ConfirmPosition) -> JobRef:
    return signal(request)


@jobs_router_v1.post("/command/cancel")
async def cancel(request: Cancel) -> JobRef:
    return signal(request)


@jobs_router_v1.get("/state/{name:path}")
async def state(name: str) -> Any:
    try:
        return kernel.state(name)
    except KeyError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"no state {name}") from error
