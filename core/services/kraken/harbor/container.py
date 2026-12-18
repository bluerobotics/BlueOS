import asyncio
from typing import AsyncGenerator, Dict, List, cast

import psutil
from aiodocker import Docker
from aiodocker.containers import DockerContainer
from aiodocker.exceptions import DockerError
from commonwealth.utils.apis import StackedHTTPException
from fastapi import status
from loguru import logger

from harbor.contexts import DockerCtx
from harbor.exceptions import ContainerNotFound
from harbor.models import ContainerModel, ContainerUsageModel
from harbor.uptime import (
    compute_uptime_seconds,
    host_uptime_seconds,
    now_utc,
    parse_docker_time,
)


class ContainerManager:
    @staticmethod
    async def get_raw_container_by_name(client: Docker, container_name: str) -> DockerContainer:
        containers = await client.containers.list(filters={"name": {container_name: True}})  # type: ignore
        if not containers:
            raise ContainerNotFound(f"Container {container_name} not found in running containers")

        return cast(DockerContainer, containers[0])

    @staticmethod
    async def stop_all_by_name(client: Docker, container_name: str) -> None:
        logger.info(f"Stopping container {container_name}")
        containers = await client.containers.list(filters={"name": {container_name: True}})  # type: ignore
        # Graceful termination with 10 seconds timeout before the containers are killed
        await asyncio.gather(*(container.stop(t=10) for container in containers))
        await asyncio.gather(*(container.wait() for container in containers))

    @staticmethod
    # pylint: disable=too-many-locals
    async def _get_stats_from_containers(containers: List[DockerContainer]) -> Dict[str, ContainerUsageModel]:
        result: Dict[str, ContainerUsageModel] = {}

        # Create separate lists of coroutine objects for stats and show
        stats_coroutines = [container.stats(stream=False) for container in containers]  # type: ignore
        show_coroutines = [container.show(size=1) for container in containers]  # type: ignore

        # Run all stats and show coroutine objects concurrently
        stats_results, show_results = await asyncio.gather(
            asyncio.gather(*stats_coroutines), asyncio.gather(*show_coroutines)
        )

        # Extract the relevant data from the results
        container_stats = [result[0] for result in stats_results if result]
        container_shows = list(show_results)

        total_disk_size = psutil.disk_usage("/").total
        for stats, show in zip(container_stats, container_shows):
            # Based over: https://github.com/docker/cli/blob/v20.10.20/cli/command/container/stats_helpers.go
            cpu_percent = 0

            previous_cpu = stats.get("precpu_stats", {}).get("cpu_usage", {}).get("total_usage", 0)
            previous_system_cpu = stats.get("precpu_stats", {}).get("system_cpu_usage", 0)

            cpu_total = stats.get("cpu_stats", {}).get("cpu_usage", {}).get("total_usage", 0)
            cpu_delta = cpu_total - previous_cpu

            cpu_system = stats.get("cpu_stats", {}).get("system_cpu_usage", 0)
            system_delta = cpu_system - previous_system_cpu

            if system_delta > 0.0 and cpu_delta > 0.0:
                cpu_percent = (cpu_delta / system_delta) * 100.0

            try:
                memory_usage = 100 * stats["memory_stats"]["usage"] / stats["memory_stats"]["limit"]
            except KeyError:
                memory_usage = "N/A"

            try:
                disk_usage = 100 * show["SizeRootFs"] / total_disk_size
            except KeyError:
                disk_usage = "N/A"

            name = stats.get("name", "unknown").replace("/", "")

            result[name] = ContainerUsageModel(
                cpu=cpu_percent,
                memory=memory_usage,
                disk=disk_usage,
            )

        return result

    @staticmethod
    async def _to_model(container: DockerContainer) -> ContainerModel:
        name, image, image_id, status_text = (container[key] for key in ("Names", "Image", "ImageID", "Status"))
        # show() replaces the list fields of the container with the inspect data, so read them first
        started_at = parse_docker_time((await container.show())["State"]["StartedAt"])  # type: ignore
        return ContainerModel(
            name=name[0],
            image=image,
            image_id=image_id,
            status=status_text,
            started_at=started_at,
            uptime_seconds=compute_uptime_seconds(started_at, now_utc(), host_uptime_seconds()),
        )

    @staticmethod
    async def get_running_containers() -> List[ContainerModel]:
        async with DockerCtx() as client:
            containers = await client.containers.list(filters={"status": ["running"]})  # type: ignore

            models: List[ContainerModel] = []
            for container in containers:
                try:
                    models.append(await ContainerManager._to_model(container))
                except DockerError as error:
                    if error.status != status.HTTP_404_NOT_FOUND:
                        raise
                    logger.warning(f"Skipping container {container['Names']}: removed before inspect ({error})")
            return models

    @staticmethod
    async def get_running_container_names() -> List[str]:
        async with DockerCtx() as client:
            containers = await client.containers.list(filters={"status": ["running"]})  # type: ignore

            return [container["Names"][0][1:] for container in containers]

    @classmethod
    async def get_running_container_by_name(cls, container_name: str) -> ContainerModel:
        async with DockerCtx() as client:
            container = await cls.get_raw_container_by_name(client, container_name)

            return await cls._to_model(container)

    @classmethod
    async def get_container_log_by_name(cls, container_name: str) -> AsyncGenerator[str, None]:
        async with DockerCtx(timeout=0) as client:
            try:
                container = await cls.get_raw_container_by_name(client, container_name)
            except ContainerNotFound as error:
                raise StackedHTTPException(status_code=status.HTTP_404_NOT_FOUND, error=error) from error

            async for log_line in container.log(stdout=True, stderr=True, follow=True, stream=True):  # type: ignore
                yield log_line
            logger.info(f"Finished streaming logs for {container_name}")

    @classmethod
    async def get_containers_stats(cls) -> Dict[str, ContainerUsageModel]:
        async with DockerCtx() as client:
            containers = await client.containers.list()  # type: ignore

            return await cls._get_stats_from_containers(containers)

    @classmethod
    async def get_container_stats_by_name(cls, container_name: str) -> ContainerUsageModel:
        async with DockerCtx() as client:
            container = await cls.get_raw_container_by_name(client, container_name)

            result = await cls._get_stats_from_containers([container])

            return next(iter(result.values()))
