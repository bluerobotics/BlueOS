#! /usr/bin/env python3

import asyncio
import logging
import re
from typing import Any, Dict, Optional

import activation
import deployment
import generations
import release_manifest
from api_models import (
    ActivationResponse,
    DeploymentResponse,
    DownloadResponse,
    ErrorBody,
    GenerationsResponse,
    PendingActivation,
    Release,
    ReleasesResponse,
    StatusResponse,
    ToplevelRequest,
)
from commonwealth.utils.apis import (
    GenericErrorHandlingRoute,
    PrettyJSONResponse,
    use_local_docs_assets,
)
from commonwealth.utils.logs import InterceptHandler, init_logger
from commonwealth.utils.sentry_config import init_sentry_async
from fastapi import APIRouter, FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi_versioning import VersionedFastAPI, versioned_api_route
from host_commands import HostError
from loguru import logger
from uvicorn import Config, Server

SERVICE_NAME = "updates"
PORT = 9153

# The alphabet Nix uses for store path hashes. No `e`, `o`, `u` or `t`.
NIX_BASE32 = "0123456789abcdfghijklmnpqrsvwxyz"
STORE_PATH = re.compile(rf"^/nix/store/[{NIX_BASE32}]{{32}}-[^/]+$")

logging.basicConfig(handlers=[InterceptHandler()], level=logging.DEBUG)
init_logger(SERVICE_NAME)
logger.info("Starting Updates service")


class ErrorBodyRoute(GenericErrorHandlingRoute):
    """Publishes errors as `{ message }`, which is the shape the frontend reads.

    The versioned apps `VersionedFastAPI` mounts are built from scratch, so
    exception handlers registered on the app above do not reach them; the route
    is what every request actually goes through.
    """

    def get_route_handler(self) -> Any:
        original = super().get_route_handler()

        async def handler(request: Request) -> Response:
            try:
                return await original(request)
            except RequestValidationError as error:
                return JSONResponse(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    content=ErrorBody(message=_describe_validation(error)).model_dump(),
                )
            except HTTPException as error:
                return JSONResponse(
                    status_code=error.status_code,
                    content=ErrorBody(message=str(error.detail)).model_dump(),
                    headers=error.headers,
                )

        return handler


def _describe_validation(error: RequestValidationError) -> str:
    parts = []
    for failure in error.errors():
        field = ".".join(str(location) for location in failure.get("loc", ()) if location != "query")
        parts.append(f"{field}: {failure.get('msg', 'invalid')}")
    return "; ".join(parts) or "the request could not be understood"


def is_store_path(path: str) -> bool:
    """Whether `path` has the shape `/nix/store/<32 base32 chars>-<name>`.

    Checked before anything reaches nix-env, so a typo or a pasted URL cannot
    move the system profile.
    """
    return STORE_PATH.match(path.strip()) is not None


def activation_message(subject: str, reboot_required: bool) -> str:
    """What was started, naming the generation the way the request did.

    The subject is lowercase because it reads as the object of "Switching to";
    a sentence that starts with it capitalizes the first letter instead.
    """
    if reboot_required:
        return f"{subject[:1].upper()}{subject[1:]} is installed; reboot to boot into it."
    return f"Switching to {subject}."


async def snapshot() -> generations.Snapshot:
    try:
        return await generations.snapshot()
    except HostError as error:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(error)) from error


async def published_release(version: str) -> Release:
    try:
        releases = await release_manifest.published(release_manifest.manifest_url(), release_manifest.board())
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(error)) from error

    release = next((candidate for candidate in releases if candidate.version == version), None)
    if release is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"version {version} is not published for {release_manifest.board()}",
        )
    return release


async def realise(toplevel: str) -> None:
    try:
        await activation.realise(toplevel)
    except HostError as error:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(error)) from error


async def activate(
    toplevel: str,
    selection: activation.Selection,
    mode: activation.ActivationMode,
    reboot_required: bool,
    number: Optional[int] = None,
) -> activation.Activation:
    try:
        return await activation.activate(toplevel, selection, mode, reboot_required, number)
    except HostError as error:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(error)) from error


def activated(outcome: activation.Activation, label: str) -> ActivationResponse:
    return ActivationResponse(
        toplevel=outcome.toplevel,
        reboot_required=outcome.reboot_required,
        message=activation_message(label, outcome.reboot_required),
        log=outcome.log,
    )


updates_router = APIRouter(
    tags=["updates_v1"],
    route_class=versioned_api_route(1, 0, route_class=ErrorBodyRoute),
    responses={
        status.HTTP_500_INTERNAL_SERVER_ERROR: {"model": ErrorBody, "description": "The host could not be reached"}
    },
)


@updates_router.get(
    "/deployment",
    response_model=DeploymentResponse,
    summary="Whether this vehicle updates by NixOS generation, by container image, or both.",
)
async def get_deployment() -> DeploymentResponse:
    found = await deployment.detect()
    return DeploymentResponse(generations=found.generations, images=found.images)


@updates_router.get(
    "/status",
    response_model=StatusResponse,
    summary="Current generation, rollback state and whether a reboot is pending.",
)
async def get_status() -> StatusResponse:
    state = await snapshot()
    rolled_back_from = state.state.get("rolledBackFrom")
    pending = state.state.get("pending")

    return StatusResponse(
        current=state.info(state.current()),
        known_good=state.info(state.known_good) if state.known_good is not None else None,
        installed=state.installed(),
        pending=(
            PendingActivation(toplevel=pending, mode=state.state.get("mode") or activation.ActivationMode.SWITCH.value)
            if pending
            else None
        ),
        reboot_required=state.installed() is not None,
        rolled_back_from=rolled_back_from or None,
        last_switch_log=state.last_switch_log,
    )


@updates_router.get(
    "/generations",
    response_model=GenerationsResponse,
    summary="Every generation on the system profile, newest first.",
)
async def list_generations() -> GenerationsResponse:
    state = await snapshot()
    return GenerationsResponse(generations=[state.info(generation) for generation in state.generations])


@updates_router.post(
    "/generations/{generation}/activate",
    response_model=ActivationResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Activate a generation.",
    description=(
        "Switches the profile immediately and queues the activation. The switch restarts the services whose units "
        "changed, so the response is sent before it runs; follow the outcome with GET /status, whose `pending` field "
        "is cleared only once the new generation confirmed itself."
    ),
)
async def activate_generation(
    generation: int, mode: activation.ActivationMode = activation.ActivationMode.SWITCH
) -> ActivationResponse:
    state = await snapshot()
    target = state.generation(generation)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"there is no generation {generation}")

    return activated(
        await activate(
            target.toplevel,
            activation.Selection.GENERATION,
            mode,
            state.reboot_required(target),
            generation,
        ),
        f"generation {generation}",
    )


@updates_router.delete(
    "/generations/{generation}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a generation.",
)
async def delete_generation(generation: int) -> None:
    state = await snapshot()
    target = state.generation(generation)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"there is no generation {generation}")

    if target.toplevel == state.current_toplevel:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"generation {generation} is running")
    if state.known_good_generation() == generation:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=f"generation {generation} is the rollback target"
        )

    try:
        await activation.delete_generation(generation)
    except HostError as error:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(error)) from error


@updates_router.post(
    "/restart",
    response_model=ActivationResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Restart the running generation without changing it.",
)
async def restart() -> ActivationResponse:
    state = await snapshot()
    running = state.current()
    outcome = await activate(
        running.toplevel, activation.Selection.STORE, activation.ActivationMode.SWITCH, state.reboot_required(running)
    )
    return ActivationResponse(
        toplevel=outcome.toplevel,
        reboot_required=outcome.reboot_required,
        message="Restarting the BlueOS services.",
        log=outcome.log,
    )


@updates_router.get(
    "/releases",
    response_model=ReleasesResponse,
    summary="Published builds this vehicle can download.",
)
async def list_releases() -> ReleasesResponse:
    try:
        return ReleasesResponse(
            releases=await release_manifest.published(release_manifest.manifest_url(), release_manifest.board())
        )
    except ValueError as error:
        # A vehicle that cannot reach the manifest still has generations to roll
        # back to, so an unreachable publisher is reported rather than fatal.
        return ReleasesResponse(releases=[], error=str(error))


@updates_router.post(
    "/releases/{version}/activate",
    response_model=ActivationResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Install a published build and activate it.",
)
async def activate_release(
    version: str, mode: activation.ActivationMode = activation.ActivationMode.SWITCH
) -> ActivationResponse:
    target = await published_release(version)

    # Activation sets the profile to the store path directly. Realising first
    # means a closure that is not in the cache fails before the profile moves.
    await realise(target.toplevel)
    reboot_required = await generations.candidate_reboot_required(target.toplevel)
    return activated(await activate(target.toplevel, activation.Selection.STORE, mode, reboot_required), version)


@updates_router.post(
    "/releases/{version}/download",
    response_model=DownloadResponse,
    summary="Download a published build into the store.",
)
async def download_release(version: str) -> DownloadResponse:
    target = await published_release(version)
    await realise(target.toplevel)
    return DownloadResponse(toplevel=target.toplevel, message=f"Downloaded {version}.")


@updates_router.post(
    "/toplevels/activate",
    response_model=ActivationResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Install and activate a system closure by store path.",
    description=(
        "For installing a build that the manifest does not list, such as one made from a branch. The closure has to "
        "be available from a configured substituter; nothing is built. It becomes an ordinary generation, so it can "
        "be rolled back like any other."
    ),
)
async def activate_toplevel(
    request: ToplevelRequest, mode: activation.ActivationMode = activation.ActivationMode.SWITCH
) -> ActivationResponse:
    toplevel = request.toplevel.strip()

    if not is_store_path(toplevel):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"'{toplevel}' is not a /nix/store/<hash>-<name> path",
        )

    # Realising first means a closure the cache does not have fails before the
    # profile moves, which is the same order a published release uses.
    await realise(toplevel)
    if not await activation.is_system_closure(toplevel):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{toplevel} is not a NixOS system closure",
        )

    reboot_required = await generations.candidate_reboot_required(toplevel)
    return activated(await activate(toplevel, activation.Selection.STORE, mode, reboot_required), toplevel)


fast_api_app = FastAPI(
    title="BlueOS Updates API",
    description=(
        "On this system a BlueOS version is a NixOS generation. Activating one switches the system profile, and the "
        "rollback machinery protects the result."
    ),
    default_response_class=PrettyJSONResponse,
)
fast_api_app.router.route_class = GenericErrorHandlingRoute
fast_api_app.include_router(updates_router)

app = VersionedFastAPI(
    fast_api_app,
    version="1.0.0",
    prefix_format="/v{major}.{minor}",
    enable_latest=True,
)
use_local_docs_assets(app)


@app.get("/")
async def root() -> Dict[str, str]:
    return {"service": SERVICE_NAME}


async def main() -> None:
    try:
        await init_sentry_async(SERVICE_NAME)

        config = Config(app=app, host="0.0.0.0", port=PORT, log_config=None)
        server = Server(config)

        await server.serve()
    finally:
        logger.info("Updates service stopped")


if __name__ == "__main__":
    asyncio.run(main())
