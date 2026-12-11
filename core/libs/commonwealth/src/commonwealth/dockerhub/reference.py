from dataclasses import dataclass
from typing import Any, Mapping

from commonwealth.dockerhub.exceptions import RegistryError

_DOCKER_HUB_HOSTS = {"docker.io", "index.docker.io", "registry-1.docker.io"}
_DOCKER_HUB_REGISTRY = "https://registry-1.docker.io"
_DIGEST_ALGORITHMS = {"sha256", "sha512"}


@dataclass(frozen=True)
class ImageReference:
    registry: str
    repository: str
    reference: str


def parse_image_reference(value: str) -> ImageReference:
    """Split a Docker Hub image name into a registry URL, repository, and tag or digest.

    Forms include name, name:tag, org/name:tag, and the same names with a docker.io,
    index.docker.io, or registry-1.docker.io host. A digest is name@sha256:hex or
    name:sha256:hex. Other registries are rejected. A single official image name is
    stored under library/.
    """
    name, digest = _split_digest(value)
    _, remote = _split_host(name)
    remote, tag = _split_tag(remote, value)
    if any(part in ("", ".", "..") for part in remote.split("/")):
        raise RegistryError(f"Invalid image reference: {value}")
    if "/" not in remote:
        remote = f"library/{remote}"

    return ImageReference(registry=_DOCKER_HUB_REGISTRY, repository=remote, reference=digest or tag)


def linux_platform_name(entry: Mapping[str, Any]) -> str | None:
    """Return arch or arch/variant for a Linux manifest entry. Other platforms return None."""
    platform = entry.get("platform")
    if not isinstance(platform, dict):
        return None
    return _linux_platform_name(platform.get("os"), platform.get("architecture"), platform.get("variant"))


def _linux_platform_name(os_name: object, architecture: object, variant: object) -> str | None:
    if os_name != "linux" or not isinstance(architecture, str):
        return None
    return architecture + (f"/{variant}" if isinstance(variant, str) else "")


def _split_tag(remote: str, value: str) -> tuple[str, str]:
    if ":" not in remote:
        return remote, "latest"
    name, tag = remote.rsplit(":", 1)
    if not tag:
        raise RegistryError(f"Invalid image reference: {value}")
    if ":" not in name:
        return name, tag
    repository, algorithm = name.rsplit(":", 1)
    if algorithm in _DIGEST_ALGORITHMS:
        return repository, f"{algorithm}:{tag}"
    raise RegistryError(f"Invalid image reference: {value}")


def _split_digest(value: str) -> tuple[str, str | None]:
    if "@" not in value:
        return value, None
    name, digest = value.rsplit("@", 1)
    if ":" not in digest:
        raise RegistryError(f"Invalid image reference: {value}")
    return name, digest


def _split_host(name: str) -> tuple[str, str]:
    slash = name.find("/")
    if slash == -1:
        return "docker.io", name
    first = name[:slash]
    if "." not in first and ":" not in first and first != "localhost":
        return "docker.io", name
    if first not in _DOCKER_HUB_HOSTS:
        raise RegistryError(f"Only Docker Hub images are supported: {name}")
    return first, name[slash + 1 :]
