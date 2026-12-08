import json
import pathlib
import re
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any, AsyncGenerator, Dict, List, Optional, Tuple, Union

import aiodocker
import aiohttp
import appdirs
import docker
from commonwealth.utils.general import ContainerEngine, get_container_engine
from fastapi import Response
from fastapi.responses import JSONResponse, StreamingResponse
from loguru import logger
from utils.dockerhub import (
    DNS_FAILURE_MESSAGE,
    TagFetcher,
    get_current_arch,
    is_name_resolution_error,
    remote_tags_error_message,
)

DOCKER_CONFIG_PATH = pathlib.Path(appdirs.user_config_dir("bootstrap"), "startup.json")


class VersionChooser:
    # The first client negotiates the API version with the daemon. Later clients reuse it, because Podman answers
    # the negotiation call slowly.
    api_version: str = "auto"

    def __init__(self, client: aiodocker.Docker):
        self.client = client
        self.cleanup()
        self.bootstrap_name = "blueos-bootstrap"

    @staticmethod
    def cleanup() -> None:
        if "pytest" in sys.modules:  # don't run this in testing environment
            return
        # TODO: migrate this to aiodocker once https://github.com/aio-libs/aiodocker/issues/696 is fixed
        client = docker.from_env(version=VersionChooser.api_version.removeprefix("v"))
        client.images.prune({"dangling": True})

    @staticmethod
    def get_current_image_and_tag() -> Optional[Tuple[str, str]]:
        with open(DOCKER_CONFIG_PATH, encoding="utf-8") as startup_file:
            try:
                core = json.load(startup_file)["core"]
                tag = core["tag"]
                image = core["image"]
                return image, tag
            except KeyError as error:
                logger.warning(f"Invalid version file: {error}")
            except Exception as e:
                logger.warning(f"Unable to load settings file: {e}")
        return None

    async def get_version(self) -> JSONResponse:
        """Fetches current version from config file

        Returns:
            Response: json with image name, tag, last modification date,
            sha and architecture of the image
        """
        version = self.get_current_image_and_tag()
        if version is None:
            return JSONResponse(
                status_code=500, content={"message": "Unable to load current version from settings. Check the log"}
            )
        image_name, tag = version
        full_name = f"{image_name}:{tag}"
        image = await self.client.images.get(full_name)
        output = {
            "repository": image_name.removeprefix("docker.io/"),
            "tag": tag,
            "last_modified": image["Created"],
            "sha": image["Id"],
            "architecture": image["Architecture"],
        }
        return JSONResponse(content=output)

    async def load(self, data: AsyncGenerator[bytes, None]) -> JSONResponse:
        """Load a docker image file.

        Args:
            data (AsyncGenerator[bytes, None]): Chunks of the tar file from `docker save` output

        Returns:
            Response:
                200 - OK
                400 - Error while processing data
                500 - Internal server error while processing docker import image
                501 - Failed to handle docker result
        """
        response = {}
        try:
            # import_image only returns a single line
            # import_image takes no timeout argument and self.client has the 300 s default, so load uses its own client
            async with aiodocker.Docker(session=True) as client:  # type: ignore[arg-type]
                client.api_version = VersionChooser.api_version
                client.session = aiohttp.ClientSession(
                    connector=client.connector, timeout=aiohttp.ClientTimeout(total=None)
                )
                try:
                    response_list = await client.images.import_image(data)
                finally:
                    if client.api_version != "auto":
                        VersionChooser.api_version = client.api_version
            response = response_list[0]
        except Exception as error:
            logger.critical(f"Error: {type(error)}: {error}")
            return JSONResponse(status_code=500, content={"error": f"Error: {type(error)}: {error}"})

        if "errorDetail" in response:
            return JSONResponse(status_code=500, content={"error": response["errorDetail"]["message"]})
        if "stream" in response:
            return JSONResponse(content=response)

        return JSONResponse(status_code=501, content={"error": f"Response: {response}"})

    async def is_valid_version(self, image: str) -> Tuple[bool, str]:
        """
        Check if the image exists locally and runs on this vehicle.

        Args:
            image (str): the repository of the image

        Returns:
            Tuple[bool, str]: (True, image) if the image is valid, (False, error_msg) otherwise
        """

        try:
            image_info = await self.client.images.inspect(image)
        except Exception:
            error_msg = (
                f"Trying to update to {image} but this image doesn't exist locally. "
                + "Please pull this image before trying to update the container image."
            )
            logger.critical(error_msg)
            return False, error_msg

        # docker load and private pulls skip the architecture filter of the remote tags
        if image_info["Architecture"] != get_current_arch():
            error_msg = f"{image} is built for {image_info['Architecture']}, this vehicle runs {get_current_arch()}."
            logger.critical(error_msg)
            return False, error_msg

        return True, image

    async def pull_version(self, repository: str, tag: str) -> StreamingResponse:
        """Applies a new version.

        Pulls the image from dockerhub, streaming the output as a StreamResponse

        Args:
            repository (str): name of the image, such as bluerobotics/blueos-core
            tag (str): image tag

        Returns:
            StreamingResponse: Streams the 'docker pull' output
        """

        async def generate() -> AsyncGenerator[bytes, None]:
            try:
                async for line in self.client.images.pull(f"{repository}:{tag}", stream=True):
                    yield json.dumps(line).encode("utf-8")
            except Exception as e:
                logger.error(f"pull of {repository}:{tag}  failed: {e}")
                error = f"error while pulling image: {e}"
                if is_name_resolution_error(e):
                    error = DNS_FAILURE_MESSAGE
                yield json.dumps({"error": error}).encode("utf-8")

        return StreamingResponse(
            generate(),
            media_type="application/x-www-form-urlencoded",
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )

    async def get_factory_version(self) -> str:
        """Get the factory version from the blueos-core:factory image

        Retrieves the GIT_DESCRIBE_TAGS environment variable from the factory
        image and extracts the version tag.

        Returns:
            str: The factory version tag, or empty string if not found
        """
        try:
            factory_details = await self.client.images.inspect("bluerobotics/blueos-core:factory")
            env_info = factory_details["Config"]["Env"]

            for info in env_info:
                if "=" not in info:
                    continue

                key, val = info.split("=", maxsplit=1)
                if key == "GIT_DESCRIBE_TAGS" and val:
                    version = str(val).rsplit("-", maxsplit=2)[0]
                    return version

            logger.info("GIT_DESCRIBE_TAGS not found in factory image environment")
            return ""

        except Exception as e:
            logger.error(f"Error getting factory version: {e}")
            return ""

    async def get_bootstrap_version(self) -> str:
        """Get the current bootstrap container image version.

        Retrieves the bootstrap container and returns the image version
        from the container configuration.

        Returns:
            str: The image version string for the bootstrap container.
        """
        try:
            bootstrap = await self.client.containers.get(self.bootstrap_name)  # type: ignore
            return str(bootstrap["Config"]["Image"]).removeprefix("docker.io/")
        except Exception as e:
            logger.critical(f"unable to read bootstrap version: {e}")
            return "Unknown"

    async def set_bootstrap_version(self, tag: str) -> JSONResponse:
        """Set the bootstrap container to a new version.

        Stops the current bootstrap container, renames it to a backup,
        creates a new bootstrap container with the provided image tag,
        starts the new container, and returns a response.

        Args:
            tag (str): The image tag for the new bootstrap container.

        Returns:
            StreamingResponse: Response indicating success.
        """

        bootstrap = None
        logger.info(f"Setting new bootstrap version: {tag}")
        try:
            bootstrap = await self.client.containers.get(self.bootstrap_name)  # type: ignore
            logger.info("Got bootstrap..")
        except Exception as error:
            logger.critical(f"Warning: {type(error)}: {error}")

        new_image_name = f"bluerobotics/blueos-bootstrap:{tag}"

        image_check = await self.is_valid_version(new_image_name)
        if not image_check[0]:
            return JSONResponse(status_code=412, content={"error": image_check[1]})

        backup_name = "bootstrap-backup"
        try:
            backup = None
            backup = await self.client.containers.get(backup_name)  # type: ignore
            logger.info(f"Got {backup_name}, going to delete and create a new one..")
            # We are going to remove backup even if it's running somehow
            await backup.delete(force=True, noprune=False)  # type: ignore
        except Exception as error:
            logger.critical(f"Warning: {type(error)}: {error}")

        if bootstrap:
            logger.info(f"Setting current {await self.get_bootstrap_version()} as {backup_name}")
            await bootstrap.rename(backup_name)
            logger.info(f"Stop {self.bootstrap_name}")
            await bootstrap.kill()
            result = await bootstrap.wait()  # type: ignore
            logger.info(f"Response after waiting for {self.bootstrap_name} to be stopped: {result}")

        HOME = "/root"
        bootstrap_config = {
            "Image": new_image_name,
            "HostConfig": {
                "RestartPolicy": {"Name": "unless-stopped"},
                "NetworkMode": "host",
                "Binds": [
                    f"{HOME}/.config/blueos/bootstrap:/root/.config/bootstrap",
                    "/var/run/docker.sock:/var/run/docker.sock",
                    "/var/logs/blueos:/var/logs/blueos",
                ],
                "LogConfig": {
                    "Type": "json-file",
                    "Config": {"max-size": "30m", "max-file": "3"},
                },
            },
            "Env": [f"BLUEOS_CONFIG_PATH={HOME}/.config/blueos"],
        }

        container = await self.client.containers.create(bootstrap_config, name=self.bootstrap_name)  # type: ignore
        await container.start()
        if bootstrap:
            # Podman only: unlike docker, it starts the stopped containers of the unless-stopped policy again on boot,
            # which would run the replaced bootstrap next to the new one. Docker keeps a killed container stopped. It
            # runs only after the new bootstrap started, so a failed create or start leaves the backup as the one that
            # comes back on boot. A failure here must not fail the update. On Podman the backup keeps the policy
            # `no`: a manual rename back to `bootstrap` must set `unless-stopped` again.
            # aiodocker 0.24.0 has no public container update API: check this call again when aiodocker changes.
            try:
                if await get_container_engine(self.client) == ContainerEngine.Podman:
                    await self.client._query_json(
                        f"containers/{bootstrap.id}/update", method="POST", data={"RestartPolicy": {"Name": "no"}}
                    )
            except Exception as error:
                logger.warning(f"Failed to disable the restart policy of {backup_name}: {error}")
        logger.info(f"Bootstrap updated to {bootstrap_config['Image']}")
        return JSONResponse(status_code=200, content={"message": f"Bootstrap update to {tag}"})

    async def set_version(self, image: str, tag: str) -> JSONResponse:
        """Sets the current version.

        Sets the version in startup.json()

        Args:
            image (str): the repository of the image
            tag (str): the desired tag

        Returns:
            Response:
                200 - OK
                400 - Invalid image/tag
                500 - Invalid settings file/Other internal error
        """

        image_check = await self.is_valid_version(f"{image}:{tag}")
        if not image_check[0]:
            return JSONResponse(status_code=412, content={"error": image_check[1]})

        with open(DOCKER_CONFIG_PATH, "r+", encoding="utf-8") as startup_file:
            try:
                data = json.load(startup_file)
                data["core"]["image"] = image
                data["core"]["tag"] = tag

                # overwrite file contents
                startup_file.seek(0)
                startup_file.write(json.dumps(data, indent=2))
                startup_file.truncate()

                logger.info("Stopping core...")
                core = await self.client.containers.get("blueos-core")  # type: ignore
                if core:
                    await core.kill()
                    result = await core.wait()  # type: ignore
                    logger.info(f"Response after waiting for core to be killed: {result}")
                return JSONResponse(
                    status_code=200, content={"message": f"Changed to version {image}:{tag}, restarting..."}
                )

            except KeyError:
                return JSONResponse(status_code=500, content={"error": "Invalid version file"})

            except Exception as error:
                logger.critical(f"Error: {type(error)}: {error}")
                return JSONResponse(status_code=500, content={"error": f"Error: {type(error)}: {error}"})

    async def commit_version(self, repository: str, tag: str) -> JSONResponse:
        """Commits the running core container as a new image, layered on top of the image it runs from.

        Only the container filesystem is captured: bind mounts, and therefore every BlueOS setting under
        /root/.config, the extensions and the user data, are left out.

        Args:
            repository (str): the repository for the new image, such as joaozinho/blueos-core
            tag (str): the desired tag

        Returns:
            Response:
                200 - OK
                422 - Invalid repository/tag
                500 - Docker refused to commit the container
        """
        # Commits are restricted to `<namespace>/blueos-core` names, since we filters the list based on that.
        if not re.fullmatch(r"[^:]+/blueos-core", repository):
            return JSONResponse(
                status_code=422,
                content={"error": f"Invalid repository '{repository}', it should look like 'username/blueos-core'"},
            )
        if not tag:
            return JSONResponse(status_code=422, content={"error": "Invalid tag"})

        logger.info(f"Committing running core as {repository}:{tag}...")
        try:
            core = await self.client.containers.get("blueos-core")
            # Pausing would freeze this very service, and bootstrap resets to factory if it stops answering
            result = await core.commit(repository=repository, tag=tag, pause=False)
        except Exception as error:
            logger.critical(f"Error: {type(error)}: {error}")
            return JSONResponse(status_code=500, content={"error": f"Unable to commit image: {error}"})

        logger.info(f"Committed {repository}:{tag} as {result['Id']}")
        return JSONResponse(content={"message": f"Committed running BlueOS as {repository}:{tag}", "sha": result["Id"]})

    async def delete_version(self, image: str, tag: str) -> Response:
        """Deletes the selected version.

        Args:
            image (str): the repository of the image
            tag (str): the desired tag

        Returns:
            Response:
                200 - OK
                400 - Invalid image/tag
                403 - image cannot be deleted
                500 - Internal error (unable to read config file/docker refused to delete image)
        """
        full_name = f"{image}:{tag}"
        # refuse if it is the current image
        if (image, tag) == self.get_current_image_and_tag():
            return JSONResponse(
                status_code=500, content={"error": f"Image {full_name} is in use and cannot be deleted."}
            )
        # check if image exists
        try:
            await self.client.images.get(full_name)
        except Exception as error:
            logger.warning(f"Image not found: {full_name} ({error})")
            return JSONResponse(status_code=404, content={"error": f"image '{full_name}' not found ({error})"})

        # actually attempt to delete it
        logger.info(f"Deleting image {image}:{tag}...")
        try:
            await self.client.images.delete(full_name, force=True, noprune=False)
            logger.info("Image deleted successfully")
            return Response(status_code=200)
        except Exception as e:
            logger.warning(f"Error deleting image: {e}")
            return JSONResponse(status_code=500, content={"error": f"Unable do delete image: {e}"})

    async def set_local_versions(self, output: Dict[str, Optional[Union[str, List[Dict[str, Any]]]]]) -> None:
        for image in await self.client.images.list():
            if not image["RepoTags"]:
                continue
            if not any("/blueos-core:" in tag for tag in image["RepoTags"]):
                continue
            # Podman reports Go's zero time, year 1, for images without a creation date
            created = datetime.fromtimestamp(max(image["Created"], 0), tz=timezone.utc)
            for image_tag in image["RepoTags"]:
                image_repository, tag = image_tag.removeprefix("docker.io/").split(":")
                assert isinstance(output["local"], list)
                output["local"].append(
                    {
                        "repository": image_repository,
                        "tag": tag,
                        "last_modified": created.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
                        "sha": image["Id"],
                        # Parent is the base docker image from the committed image
                        "parent_sha": image["ParentId"] or None,
                    }
                )

    async def set_remote_versions(
        self, output: Dict[str, Optional[Union[str, List[Dict[str, Any]]]]], repository: str
    ) -> None:
        try:
            assert isinstance(output["local"], list)
            output["error"], online_tags = await TagFetcher().fetch_remote_tags(
                repository, [image["tag"] for image in output["local"]]
            )
        except (TimeoutError, aiohttp.ClientConnectionError, OSError) as error:
            logger.warning(f"Skipping remote tags, DockerHub unreachable: {error or type(error).__name__}")
            online_tags = []
            output["error"] = (
                DNS_FAILURE_MESSAGE
                if is_name_resolution_error(error)
                else "Unable to reach DockerHub, can't fetch remote images"
            )
        except Exception as error:
            logger.critical(f"error fetching online tags: {error}")
            online_tags = []
            output["error"] = remote_tags_error_message(error)
        assert isinstance(output["remote"], list)
        output["remote"].extend([asdict(tag) for tag in online_tags])

    async def get_available_local_versions(self) -> JSONResponse:
        output: Dict[str, Optional[Union[str, List[Dict[str, Any]]]]] = {"local": [], "error": None}
        await self.set_local_versions(output)
        return JSONResponse(content=output)

    async def get_available_versions(self, repository: str) -> JSONResponse:
        """Returns versions available locally and in the remote

        Args:
            repository (str): repository name (such as bluerobotics/blueos-core)
            tag (str): tag (such as "master" or "latest")

        Returns:
            Response: json described in the openapi file
        """
        output: Dict[str, Optional[Union[str, List[Dict[str, Any]]]]] = {"local": [], "remote": [], "error": None}
        await self.set_local_versions(output)
        await self.set_remote_versions(output, repository)
        return JSONResponse(content=output)

    async def restart(self) -> JSONResponse:
        """Returns versions available locally and in the remote
        Returns:
            Response: always 200
        """
        logger.info("Stopping core...")
        core = await self.client.containers.get("blueos-core")  # type: ignore
        await core.kill()
        return JSONResponse(status_code=200, content={"message": "Restarting..."})
