from typing import Any, AsyncGenerator

import aiodocker
from fastapi import APIRouter, Depends, File, UploadFile, status
from fastapi_versioning import versioned_api_route
from pydantic import BaseModel
from utils.chooser import VersionChooser

version_router_v1 = APIRouter(
    prefix="/version",
    tags=["version_v1"],
    route_class=versioned_api_route(1, 0),
    responses={status.HTTP_404_NOT_FOUND: {"description": "Not found"}},
)


class DockerImageIdentifier(BaseModel):
    repository: str
    tag: str


async def get_docker_client() -> AsyncGenerator[VersionChooser, None]:
    async with aiodocker.Docker(api_version=VersionChooser.api_version) as docker_client:
        try:
            yield VersionChooser(docker_client)
        finally:
            if docker_client.api_version != "auto":
                VersionChooser.api_version = docker_client.api_version


@version_router_v1.get(
    "/current", summary="Return the current running version of BlueOS", status_code=status.HTTP_200_OK
)
async def get_version(version_chooser: VersionChooser = Depends(get_docker_client)) -> Any:
    return await version_chooser.get_version()


@version_router_v1.post("/current", summary="Sets the current version of BlueOS to a new tag")
async def set_version(
    request: DockerImageIdentifier, version_chooser: VersionChooser = Depends(get_docker_client)
) -> Any:
    return await version_chooser.set_version(request.repository, request.tag)


@version_router_v1.post("/pull", summary="Pulls a version from dockerhub")
async def pull_version(
    request: DockerImageIdentifier, version_chooser: VersionChooser = Depends(get_docker_client)
) -> Any:
    return await version_chooser.pull_version(request.repository, request.tag)


@version_router_v1.post("/commit", summary="Commit the running BlueOS container as a new local version")
async def commit_version(
    request: DockerImageIdentifier, version_chooser: VersionChooser = Depends(get_docker_client)
) -> Any:
    return await version_chooser.commit_version(request.repository, request.tag)


@version_router_v1.delete("/delete", summary="Delete the selected version of BlueOS")
async def delete_version(
    request: DockerImageIdentifier, version_chooser: VersionChooser = Depends(get_docker_client)
) -> Any:
    return await version_chooser.delete_version(request.repository, request.tag)


@version_router_v1.get("/available/local", summary="Returns available local versions")
async def get_available_local_versions(version_chooser: VersionChooser = Depends(get_docker_client)) -> Any:
    return await version_chooser.get_available_local_versions()


@version_router_v1.get(
    "/available/{repository}/{image}", summary="Returns available versions, both locally and in dockerhub"
)
async def get_available_versions(
    repository: str, image: str, version_chooser: VersionChooser = Depends(get_docker_client)
) -> Any:
    return await version_chooser.get_available_versions(f"{repository}/{image}")


@version_router_v1.post("/load", summary="Load a docker tar file")
async def load(file: UploadFile = File(...), version_chooser: VersionChooser = Depends(get_docker_client)) -> Any:
    async def read_chunks() -> AsyncGenerator[bytes, None]:
        while chunk := await file.read(1024 * 1024):
            yield chunk

    return await version_chooser.load(read_chunks())


@version_router_v1.post("/restart", summary="Restart the currently running docker container")
async def restart(version_chooser: VersionChooser = Depends(get_docker_client)) -> Any:
    return await version_chooser.restart()


@version_router_v1.get("/factory", summary="Get factory version information")
async def factory(version_chooser: VersionChooser = Depends(get_docker_client)) -> Any:
    return await version_chooser.get_factory_version()
