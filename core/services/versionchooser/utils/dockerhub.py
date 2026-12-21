#! /usr/bin/env python3
"""
Responsible for interacting with dockerhub
adapted from https://github.com/al4/docker-registry-list
"""

import platform
from dataclasses import dataclass
from typing import List, Optional, Tuple
from warnings import warn

from commonwealth.dockerhub import DockerHubRegistryClient
from commonwealth.dockerhub.http import (
    get_json_with_retry,
    is_name_resolution_error,
    open_session,
)
from loguru import logger

__all__ = [
    "DNS_FAILURE_MESSAGE",
    "TagFetcher",
    "TagMetadata",
    "get_current_arch",
    "remote_tags_error_message",
]

DNS_FAILURE_MESSAGE = (
    "Cannot resolve Docker Hub. The vehicle can still reach the internet by IP. "
    "Check DNS nameservers under Network, or use Manual Upload."
)


def get_current_arch() -> str:
    """Maps platform.machine() outputs to docker architectures"""
    machine = platform.machine()

    match machine:
        case "armv7l":
            return "arm"
        case "x86_64" | "amd64":
            return "amd64"
        case "aarch64" | "arm64":
            # catch the case of 64 bit kernel with 32bit userland on Pi 5
            if platform.architecture()[0] == "32bit":
                return "arm"
            return "arm64"
        case _:
            raise RuntimeError(f"Unknown architecture! {machine}")


def remote_tags_error_message(error: BaseException) -> str:
    if is_name_resolution_error(error):
        return DNS_FAILURE_MESSAGE
    return f"error fetching online tags: {error}"


@dataclass
class TagMetadata:
    """Class for keeping track of an item in inventory."""

    repository: str
    image: str
    tag: str
    last_modified: str
    sha: Optional[str]
    digest: str


class TagFetcher:
    """Fetches remote tags for a given image"""

    docker_url: str = "https://hub.docker.com/"

    @staticmethod
    async def fetch_sha(metadata: TagMetadata, client: DockerHubRegistryClient) -> str:
        """Return the image id displayed by 'docker image ls'."""
        # images[].digest is that architecture's manifest, not the tag index.
        # Its config descriptor is the image id, so the config blob is not fetched.
        resolved = await client.linux_manifests(f"{metadata.repository}@{metadata.digest}")
        manifest = resolved[0][1] if resolved else None
        descriptor = manifest.get("config") if isinstance(manifest, dict) else None
        digest = descriptor.get("digest") if isinstance(descriptor, dict) else None
        if not isinstance(digest, str) or not digest:
            raise RuntimeError(f"Manifest {metadata.digest} for {metadata.repository} has no image config")
        return digest

    async def _assign_sha(self, tag: TagMetadata, client: DockerHubRegistryClient, errors: List[str]) -> bool:
        """Store the image id on tag. Return True when name resolution failed."""
        try:
            tag.sha = await self.fetch_sha(tag, client)
        except Exception as new_error:
            if is_name_resolution_error(new_error):
                errors.append(DNS_FAILURE_MESSAGE)
                return True
            errors.append(f"Error fetching sha for {tag.tag}: {new_error}")
        return False

    async def fetch_remote_tags(self, repository: str, local_images: List[str]) -> Tuple[str, List[TagMetadata]]:
        """Fetches the tags available for an image in DockerHub"""
        logger.info("fetching", repository)
        errors: List[str] = []
        dns_failed = False
        async with DockerHubRegistryClient() as client, open_session() as session:
            status, text, data = await get_json_with_retry(
                session,
                f"{self.docker_url}/v2/repositories/{repository}/tags/?page_size=200&page=1&ordering=last_updated",
            )
            if status != 200 or data is None:
                warn(f"Error status {status}")
                raise RuntimeError(f"Failed getting tags from DockerHub! {status} {text}")
            tags = data["results"]

            my_architecture = get_current_arch()
            valid_images = []
            for tag in tags:
                if not tag["images"]:
                    # this is a hack to deal with https://github.com/docker/hub-feedback/issues/2484
                    # we lost the ability to properly identify the images as we dont have the digest,
                    # and also the ability to filter for compatible architectures.
                    # so we just add the tag and hope for the best.
                    tag = TagMetadata(
                        repository=repository,
                        image=repository.split("/")[-1],
                        tag=tag["name"],
                        last_modified=tag["last_updated"],
                        sha=None,
                        digest="------",
                    )
                    valid_images.append(tag)
                    continue
                for image in tag["images"]:
                    if image["architecture"] == my_architecture:
                        tag = TagMetadata(
                            repository=repository,
                            image=repository.split("/")[-1],
                            tag=tag["name"],
                            last_modified=image["last_pushed"],
                            sha=None,
                            digest=image["digest"],
                        )
                        if tag.tag in local_images and not dns_failed:
                            dns_failed = await self._assign_sha(tag, client, errors)
                        valid_images.append(tag)
            return "\n".join(errors), valid_images
