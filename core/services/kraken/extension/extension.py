import asyncio
import base64
import contextlib
import copy
import hashlib
import json
import os
import time
import uuid
from typing import (
    Any,
    AsyncGenerator,
    Dict,
    List,
    Literal,
    Mapping,
    Optional,
    Set,
    Tuple,
    cast,
)

from aiodocker.exceptions import DockerError
from commonwealth.settings.manager import PydanticManager
from config import DEFAULT_INJECTED_ENV_VARIABLES, SERVICE_NAME
from docker_registry import RegistryClient
from extension.exceptions import (
    ExtensionInsufficientStorage,
    ExtensionNotFound,
    ExtensionNotRunning,
    ExtensionPullFailed,
    IncompatibleExtension,
)
from extension.models import ExtensionSource
from harbor import ContainerManager, DockerCtx
from harbor.exceptions import ContainerNotFound
from loguru import logger
from manifest import ManifestManager
from manifest.models import DockerPlatforms, ExtensionVersion
from settings import ExtensionSettings, SettingsV2
from utils import has_enough_disk_space

TEMP_EXTENSION_KEEPALIVE_TTL_SECONDS = 10 * 60
TEMP_EXTENSION_TAG_PREFIX = "temp-"
CONFIG_FINGERPRINT_LABEL = "blueos.config-fingerprint"


class Extension:
    """
    Extension class to manage extensions.
    """

    # If an extension is being installed the key will be the extension identifier if is being removed the key is the
    # container name.
    locked_entries: Dict[str, Literal[True]] = {}
    start_attempts: Dict[str, Tuple[int, int]] = {}
    temp_extension_activity: Dict[str, Tuple[int, int]] = {}

    _manager: PydanticManager[SettingsV2] = PydanticManager(SERVICE_NAME, SettingsV2)
    _settings = _manager.settings

    def __init__(self, source: ExtensionSource, digest: Optional[str] = None) -> None:
        self.source = source
        self.digest = digest

    @property
    def identifier(self) -> str:
        return self.source.identifier

    @property
    def tag(self) -> str:
        return self.source.tag

    @property
    def unique_entry(self) -> str:
        return f"{self.identifier}{self.tag}"

    @property
    def settings(self) -> ExtensionSettings:
        return self._fetch_settings(self.identifier, self.tag)

    @classmethod
    def lock(cls, key: str) -> None:
        cls.locked_entries[key] = True

    @classmethod
    def unlock(cls, key: str) -> None:
        cls.locked_entries.pop(key, None)

    @classmethod
    def mark_start_attempt(cls, key: str) -> None:
        if key not in cls.start_attempts:
            cls.start_attempts[key] = (0, 0)

        attempts, _ = cls.start_attempts[key]
        cls.start_attempts[key] = (attempts + 1, int(time.monotonic()))

    @classmethod
    def reset_start_attempt(cls, key: str) -> None:
        cls.start_attempts.pop(key, None)

    @classmethod
    def _list_settings(cls, identifier: Optional[str] = None, tag: Optional[str] = None) -> List[ExtensionSettings]:
        return [
            ext
            for ext in cls._settings.extensions
            if (identifier is None or ext.identifier == identifier) and (tag is None or ext.tag == tag)
        ]

    @classmethod
    def _fetch_settings(cls, identifier: str, tag: str) -> ExtensionSettings:
        extensions = cls._list_settings(identifier, tag)
        if not extensions:
            raise ExtensionNotFound(f"Extension {identifier}:{tag} not found")
        return extensions[0]

    def _save_settings(self, extension: Optional[ExtensionSettings] = None) -> None:
        self._settings.extensions = [
            other
            for other in self._settings.extensions
            if not (other.identifier == self.identifier and other.tag == self.tag)
        ]
        if extension:
            self._settings.extensions.append(extension)
        self._manager.save()

    def _set_container_config_default_env_variables(self, config: Dict[str, Any]) -> None:
        if "Env" not in config:
            config["Env"] = []

        existing_env_var_names = {entry.split("=", 1)[0] if "=" in entry else entry for entry in config["Env"]}

        for variable in DEFAULT_INJECTED_ENV_VARIABLES:
            env_val = os.getenv(variable)
            if variable not in existing_env_var_names and env_val:
                config["Env"].append(f"{variable}={env_val}")

    def _set_container_config_host_config(self, config: Dict[str, Any]) -> None:
        if "HostConfig" not in config:
            config["HostConfig"] = {}
        if "LogConfig" not in config["HostConfig"]:
            config["HostConfig"]["LogConfig"] = {}
        config["HostConfig"]["LogConfig"] = {
            "Type": "json-file",
            "Config": {"max-size": "20m", "max-file": "3"},
        }

    @staticmethod
    def _config_fingerprint(config: Dict[str, Any], image_id: str) -> str:
        """Identify the requested configuration, so a restart can reuse the container.

        Neither engine echoes the create request faithfully enough to compare it
        field by field: they rewrite binds (`:rw` becomes `:rw,rprivate,rbind`
        on Podman), fill in defaults, and report `LogConfig.Config` as null. A
        digest of what was requested is the only thing that can be compared.

        The fingerprint's own label is excluded, so recomputing it from an
        already-labelled config is idempotent. The image id is included
        because a tag can be re-pulled onto a new digest.
        """
        comparable = {key: value for key, value in config.items() if key != "Labels"}
        labels = {key: value for key, value in (config.get("Labels") or {}).items() if key != CONFIG_FINGERPRINT_LABEL}
        if labels:
            comparable["Labels"] = labels

        payload = json.dumps({"config": comparable, "image": image_id}, sort_keys=True)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @staticmethod
    async def _start_or_create(client: Any, name: str, config: Dict[str, Any], image_id: str) -> Any:
        """Reuse the existing container when its configuration is unchanged.

        aiodocker's `create_or_replace` compares the create request against the
        full inspect body, which carries keys the request never sends (`Id`,
        `Created`, `State`, ...), so it never matches: every restart discards
        the container along with its logs and writable layer.
        """
        fingerprint = Extension._config_fingerprint(config, image_id)
        config.setdefault("Labels", {})[CONFIG_FINGERPRINT_LABEL] = fingerprint

        try:
            container = await client.containers.get(name)
        except DockerError as error:
            if error.status != 404:
                raise
            return await client.containers.create(config, name=name)

        current_labels = (container["Config"] or {}).get("Labels") or {}
        if current_labels.get(CONFIG_FINGERPRINT_LABEL) == fingerprint:
            return container

        if (container["State"] or {}).get("Running", False):
            await container.stop()
        await container.delete()
        return await client.containers.create(config, name=name)

    @classmethod
    async def remove(cls, container_name: str, delete_image: bool = True) -> None:
        try:
            logger.info(
                f"Removing extension {container_name} container" + ("and pruning image" if delete_image else "")
            )
            cls.lock(container_name)

            async with DockerCtx() as client:
                container = await ContainerManager.get_raw_container_by_name(client, container_name)

                image = container["Image"]

                await ContainerManager.stop_all_by_name(client, container_name)
                await container.delete()  # type: ignore
                logger.info(f"Extension {container_name} removed")

                if delete_image:
                    logger.info(f"Pruning image {image}")
                    await client.images.delete(image, force=True, noprune=False)
        finally:
            cls.unlock(container_name)

    async def _disable_running_extension(self) -> Optional["Extension"]:
        """Disable any currently running extension with the same identifier."""
        try:
            running_ext = await self.from_running(self.identifier)
            if running_ext:
                await running_ext.disable()
            return running_ext
        except (ExtensionNotRunning, ExtensionNotFound):
            return None

    async def _load_image_permissions(self) -> None:
        if self.source.permissions not in ("", "{}"):
            self._clear_duplicate_user_permissions()
            return

        try:
            permissions = await Extension.fetch_extension_permissions(self.source.docker, self.tag)
        except Exception as error:
            logger.warning(f"Failed to read permissions from {self.source.docker}:{self.tag}: {error}")
            return

        self.source.permissions = json.dumps(permissions)
        self._clear_duplicate_user_permissions()

    def _clear_duplicate_user_permissions(self) -> None:
        """Drop user overrides that are the same JSON as the image or manifest defaults."""
        raw_value = self.source.user_permissions
        if not raw_value:
            return
        try:
            if json.loads(raw_value) == json.loads(self.source.permissions or "{}"):
                self.source.user_permissions = ""
        except json.JSONDecodeError:
            return

    def _create_extension_settings(self) -> ExtensionSettings:
        """Create and save extension settings."""
        new_extension = ExtensionSettings(
            identifier=self.identifier,
            name=self.source.name,
            docker=self.source.docker,
            tag=self.tag,
            permissions=self.source.permissions,
            enabled=True,
            user_permissions=self.source.user_permissions,
        )
        # Saved before pulling so the watchdog can pick it up; a failed install rolls it back
        self._save_settings(new_extension)
        return new_extension

    def _prepare_docker_auth(self) -> Optional[str]:
        """Prepare Docker authentication string from source auth credentials."""
        if self.source.auth is None:
            return None
        docker_auth = f"{self.source.auth.username}:{self.source.auth.password}"
        return base64.b64encode(docker_auth.encode("utf-8")).decode("utf-8")

    @staticmethod
    async def _inspect_or_none(client: Any, ref: str) -> Optional[Any]:
        try:
            return await client.images.inspect(ref)
        except DockerError as error:
            if error.status == 404:
                return None
            raise

    async def _local_image_id(self, client: Any, exact: bool = False) -> Optional[str]:
        """Id of the local `repo:tag`, restored from the catalog digest when only `repo@digest` exists.

        With `exact` and a digest, a bare `repo:tag` is not accepted since it may be an older image.
        """
        tag_ref = f"{self.source.docker}:{self.tag}"
        image = None if exact and self.digest else await self._inspect_or_none(client, tag_ref)
        if image is None and self.digest:
            digest_ref = f"{self.source.docker}@{self.digest}"
            if await self._inspect_or_none(client, digest_ref) is None:
                return None
            await client.images.tag(digest_ref, self.source.docker, tag=self.tag)
            image = await self._inspect_or_none(client, tag_ref)
        return image["Id"] if image else None

    async def _sibling_image_id(self, running_ext: Optional["Extension"]) -> Optional[str]:
        """Image Id of the other tag that was running before this install, None if there is none or unknown."""
        if not running_ext or running_ext.unique_entry == self.unique_entry:
            return None
        try:
            async with DockerCtx() as client:
                image = await self._inspect_or_none(client, f"{running_ext.source.docker}:{running_ext.tag}")
        except Exception as error:
            logger.warning(f"Could not inspect running image of {running_ext.identifier}: {error}")
            return None
        return image["Id"] if image else None

    async def _can_use_local_image(self, running_ext: Optional["Extension"], sibling_image_id: Optional[str]) -> bool:
        try:
            async with DockerCtx() as client:
                local_id = await self._local_image_id(client, exact=True)
        except Exception as error:
            logger.warning(f"Could not verify image of {self.identifier}:{self.tag}: {error}")
            return False
        if local_id is None:
            return False
        # A digest match is content-addressed, while a bare tag may just be an alias of the running sibling
        needs_sibling_check = not self.digest and running_ext and running_ext.unique_entry != self.unique_entry
        return not needs_sibling_check or (sibling_image_id is not None and local_id != sibling_image_id)

    async def _rollback_failed_install(
        self, running_ext: Optional["Extension"], prior_settings: Optional[ExtensionSettings]
    ) -> None:
        try:
            self._save_settings(prior_settings)
            logger.info(
                f"Rolled back {self.identifier}:{self.tag}"
                + (f", re-enabling {running_ext.tag}" if running_ext else "")
            )
        except Exception as rollback_error:
            logger.warning(f"Failed to roll back {self.identifier}:{self.tag} after pull failure: {rollback_error}")
        if not running_ext:
            return
        try:
            self.reset_start_attempt(running_ext.unique_entry)
            await running_ext.enable()
        except Exception as enable_error:
            logger.warning(
                f"Failed to re-enable {running_ext.identifier}:{running_ext.tag} after pull failure: {enable_error}"
            )

    async def _pull_docker_image(
        self, docker_auth: Optional[str], docker: Optional[Any] = None
    ) -> AsyncGenerator[bytes, None]:
        """Pull Docker image and yield progress updates, reusing `docker` when the caller already has a client."""
        # Podman concatenates `tag` onto `fromImage`, so sending a tagged reference
        # plus a tag asks it for `repo:tag:tag`. One reference parses the same in both.
        reference = f"{self.source.docker}:{self.tag}" + (f"@{self.digest}" if self.digest else "")
        docker_ctx: Any = contextlib.nullcontext(docker) if docker else DockerCtx()
        async with docker_ctx as client:
            async for line in client.images.pull(reference, auth=docker_auth, stream=True):
                yield json.dumps(line).encode("utf-8")
                # Docker reports pull errors in-band and still ends the stream normally
                if error := line.get("error") or (line.get("errorDetail", {}) or {}).get("message"):
                    raise RuntimeError(str(error))
            # Podman sends no final status line, so check the result. This also retags a digest pull
            if await self._local_image_id(client, exact=True) is None:
                raise RuntimeError("image missing after pull")

    async def _clear_remaining_tags(self) -> None:
        """Uninstall all other tags for this extension."""
        logger.info(f"Clearing remaining tags for extension {self.identifier}")
        to_clear: List[Extension] = cast(List[Extension], await self.from_settings(self.identifier))
        to_clear = [version for version in to_clear if version.source.tag != self.tag]
        await asyncio.gather(*(version.uninstall() for version in to_clear))

    async def install(self, clear_remaining_tags: bool = True, pull: bool = True) -> AsyncGenerator[bytes, None]:
        logger.info(f"Installing extension {self.identifier}:{self.tag}")

        if not pull:
            async with DockerCtx() as client:
                if await self._local_image_id(client, exact=True) is None:
                    raise ExtensionPullFailed(f"Image {self.source.docker}:{self.tag} is not available locally")

        try:
            prior_settings: Optional[ExtensionSettings] = copy.deepcopy(self.settings)
        except ExtensionNotFound:
            prior_settings = None

        # First we should make sure no other tag is running
        running_ext = await self._disable_running_extension()
        sibling_image_id = await self._sibling_image_id(running_ext)

        # The image label is only a fallback when the manifest has no permissions
        await self._load_image_permissions()

        self._create_extension_settings()
        try:
            self.lock(self.unique_entry)

            async with DockerCtx() as client:
                # A local digest image is the exact content, so only a tag-only install needs the registry
                is_local = not pull or bool(self.digest) and await self._local_image_id(client, exact=True) is not None
            if not is_local:
                async for line in self._pull_docker_image(self._prepare_docker_auth()):
                    yield line
        except Exception as error:
            # In case of some external installs kraken shouldn't try to install it again so we remove from settings
            if await self._can_use_local_image(running_ext, sibling_image_id):
                logger.warning(
                    f"Pull failed but image {self.identifier}:{self.tag} is available locally, "
                    f"keeping other tags: {error}"
                )
                return
            await self._rollback_failed_install(running_ext, prior_settings)
            raise ExtensionPullFailed(f"Failed to pull extension {self.identifier}:{self.tag}: {error}") from error
        finally:
            self.unlock(self.unique_entry)
            self.reset_start_attempt(self.unique_entry)

        logger.info(f"Extension {self.identifier}:{self.tag} installed")
        # Uninstall all other tags in case user wants to clear them
        if clear_remaining_tags:
            await self._clear_remaining_tags()

    async def update(self, clear_remaining_tags: bool) -> AsyncGenerator[bytes, None]:
        async for data in self.install(clear_remaining_tags):
            yield data

    async def uninstall(self) -> None:
        old_settings = self.settings
        self._save_settings()

        try:
            await self.remove(old_settings.container_name())
        except ContainerNotFound:
            # If container was not found we must try to remove the image since it will be lost
            try:
                async with DockerCtx() as client:
                    await client.images.delete(old_settings.fullname(), force=True, noprune=False)
            except Exception:
                pass
        except Exception:
            # If its other exception we should just ignore since the main loop will take care
            pass
        finally:
            if self.tag.startswith(TEMP_EXTENSION_TAG_PREFIX):
                self.temp_extension_activity.pop(self.tag, None)

    async def start(self) -> None:
        logger.info(f"Starting extension {self.identifier}:{self.tag}")
        # Since some exts may keep restarting, we should keep track of attempts to start and avoid flooding
        # kraken main loop with start attempts
        self.mark_start_attempt(self.unique_entry)

        ext = self.settings
        config = ext.settings()

        img_name = ext.fullname()
        config["Image"] = img_name

        self._set_container_config_host_config(config)
        self._set_container_config_default_env_variables(config)

        try:
            async with DockerCtx() as client:
                # Checks if image exists locally, if not tries to pull it
                image_id = await self._local_image_id(client)
                if image_id is None:
                    logger.info(f"Image not found locally, going to pull extension {self.identifier}:{self.tag}")
                    self.lock(self.unique_entry)
                    async for _ in self._pull_docker_image(self._prepare_docker_auth(), client):
                        pass
                    image_id = await self._local_image_id(client)
                    if image_id is None:
                        raise ExtensionPullFailed(f"Image {self.identifier}:{self.tag} missing after pull")

                container = await Extension._start_or_create(client, ext.container_name(), config, image_id)
                # If the container is already running, this returns 304 Not Modified
                await container.start()
                logger.info(f"Extension {self.identifier}:{self.tag} started")
                self.reset_start_attempt(self.unique_entry)
        except Exception as error:
            logger.warning(f"Failed to start extension {self.identifier}:{self.tag}: {error}")
            raise ExtensionPullFailed(f"Failed to start extension {self.identifier}:{self.tag}: {error}") from error
        finally:
            self.unlock(self.unique_entry)

    async def restart(self) -> None:
        # Just kill the container and let the orchestrator restart it
        await self.remove(self.settings.container_name(), False)
        self.reset_start_attempt(self.unique_entry)

    async def set_enabled(self, enabled: bool) -> None:
        ext = self.settings
        ext.enabled = enabled
        self._save_settings(ext)

    async def enable(self) -> None:
        await self.set_enabled(True)

    async def disable(self) -> None:
        try:
            await self.remove(self.settings.container_name(), False)
        except ContainerNotFound:
            pass
        await self.set_enabled(False)

    @classmethod
    async def from_settings(
        cls, identifier: Optional[str] = None, tag: Optional[str] = None
    ) -> List["Extension"] | "Extension":
        if identifier is not None and tag is not None:
            return Extension(ExtensionSource.from_settings(cls._fetch_settings(identifier, tag)))

        return sorted(
            [Extension(ExtensionSource.from_settings(ext)) for ext in cls._list_settings(identifier, tag)],
            key=lambda ext: ext.source.name,
        )

    @staticmethod
    async def from_manifest(identifier: str, tag: Optional[str] = None) -> List["Extension"] | "Extension":
        manifest = ManifestManager.instance()

        entry = await manifest.fetch_extension(identifier)
        if not entry:
            raise ExtensionNotFound(f"Extension {identifier} not found")

        if tag is None:
            return [
                Extension(
                    ExtensionSource.from_repository_version(entry, v),
                    Extension.get_compatible_digest(v, identifier),
                )
                for _, v in entry.versions.items()
            ]

        version = await manifest.fetch_extension_version(identifier, tag)
        if not version:
            raise ExtensionNotFound(f"Extension {identifier}:{tag} not found")

        return Extension(
            ExtensionSource.from_repository_version(entry, version),
            Extension.get_compatible_digest(version, identifier),
        )

    @classmethod
    async def from_running(cls, identifier: str) -> "Extension":
        installed: List[Extension] = cast(List[Extension], await cls.from_settings(identifier))
        if not installed:
            raise ExtensionNotFound(f"Extension {identifier} not found")

        enabled = [ext for ext in installed if ext.source.enabled]
        if not enabled:
            raise ExtensionNotRunning(f"Extension {identifier} have no running versions")

        return enabled[0]

    @staticmethod
    async def from_latest(identifier: str, stable: bool = True) -> "Extension":
        manifest = ManifestManager.instance()

        entry = await manifest.fetch_extension(identifier)
        if not entry:
            raise ExtensionNotFound(f"Extension {identifier} not found")

        version = await manifest.fetch_latest_extension_version(identifier, stable)
        if not version:
            raise ExtensionNotFound(f"Extension {identifier} has no " + ("stable " if stable else "") + "versions")

        return Extension(
            ExtensionSource.from_repository_version(entry, version),
            Extension.get_compatible_digest(version, identifier),
        )

    @staticmethod
    def get_compatible_digest(version: ExtensionVersion, identifier: str, validate_size: bool = True) -> str:
        compatible_images = [image for image in version.images if image.compatible]

        if not compatible_images or compatible_images[0].digest is None:
            raise IncompatibleExtension(f"Extension {identifier}:{version.tag} has no compatible images")

        required_size = compatible_images[0].expanded_size
        if validate_size and not has_enough_disk_space(required_bytes=required_size):
            raise ExtensionInsufficientStorage(
                f"Extension {identifier}:{version.tag} requires at least {required_size / 2**20} MB free in storage."
            )

        return compatible_images[0].digest

    @staticmethod
    async def load_image_from_tar(tar_content: bytes) -> str:
        """
        Load a Docker image from tar file content and return the image name.

        Args:
            tar_content: The binary content of the tar file
        """
        async with DockerCtx() as client:
            response = client.images.import_image(tar_content, stream=True)
            async for line in response:
                if isinstance(line, dict) and "stream" in line:
                    stream = line["stream"]
                    if isinstance(stream, str) and ("Loaded image:" in stream or "Loaded image ID:" in stream):
                        parts: List[str] = stream.strip().split()
                        if len(parts) >= 3:
                            return parts[-1]
                elif isinstance(line, dict) and "aux" in line:
                    aux = line["aux"]
                    if isinstance(aux, dict):
                        tag = aux.get("Tag")
                        if isinstance(tag, str):
                            return tag

            images = await client.images.list()
            if images:
                latest = images[-1]
                repo_tags = latest.get("RepoTags")
                if isinstance(repo_tags, list) and repo_tags:
                    repo_tag = repo_tags[0]
                    if isinstance(repo_tag, str):
                        return repo_tag

                image_id = latest.get("Id")
                if isinstance(image_id, str):
                    return image_id

            raise ExtensionPullFailed("Failed to load image from tar file")

    @staticmethod
    async def inspect_image_labels(image_name: str) -> Dict[str, Any]:
        """
        Inspect a Docker image and extract metadata from LABELs.
        Returns a dictionary with extracted metadata.
        """
        async with DockerCtx() as client:
            try:
                image_info: Dict[str, Any] = await client.images.inspect(image_name)
                labels = Extension._labels_from_config(image_info.get("Config"))

                metadata = Extension._metadata_from_labels(labels)
                metadata.update(Extension._docker_metadata(image_info))
                metadata["platform"] = Extension._get_docker_platform_from_image_info(image_info)
                Extension._ensure_extension_name(metadata)

                return metadata
            except Exception as error:
                raise ExtensionPullFailed(f"Failed to inspect image {image_name}") from error

    @staticmethod
    async def fetch_extension_permissions(image: str, tag: str) -> dict[str, Any]:
        """Get permissions from the labels in a Docker image, preferring a local copy over the registry."""
        try:
            async with DockerCtx() as client:
                image_info: Dict[str, Any] = await client.images.inspect(f"{image}:{tag}")
            return Extension._permissions_from_labels(Extension._labels_from_config(image_info.get("Config")))
        except DockerError:
            pass

        platform = DockerPlatforms.from_machine()
        if platform is None:
            raise IncompatibleExtension("Unable to detect the docker platform of this device")

        async with RegistryClient() as registry:
            resolved = await registry.linux_manifests(image, tag)
            selected = next(
                (manifest for name, manifest in resolved if name in (None, str(platform))),
                None,
            )
            if selected is None:
                raise IncompatibleExtension(f"No linux/{platform} image found for {image}:{tag}")
            config = await registry.image_config(image, tag, selected)

        return Extension._permissions_from_labels(Extension._labels_from_config(config.get("config")))

    @staticmethod
    def _labels_from_config(config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        return cast(Dict[str, Any], (config or {}).get("Labels") or {})

    @staticmethod
    def _permissions_from_labels(labels: Dict[str, Any]) -> Dict[str, Any]:
        return cast(Dict[str, Any], json.loads(labels.get("permissions", "{}")))

    @staticmethod
    def _metadata_from_labels(labels: Dict[str, Any]) -> Dict[str, Any]:
        """Extract metadata fields stored inside Docker LABELS."""
        metadata: Dict[str, Any] = {}
        for key in ("version", "type", "readme", "requirements"):
            if key in labels:
                metadata[key] = labels[key]

        permissions = Extension._normalize_permissions(labels.get("permissions"))
        if permissions is not None:
            metadata["permissions"] = permissions

        authors = Extension._load_optional_json_label(labels, "authors", [])
        if authors is not None:
            metadata["authors"] = authors

        company = Extension._load_optional_json_label(labels, "company", {})
        if company is not None:
            metadata["company"] = company

        links = Extension._load_optional_json_label(labels, "links", {})
        if links is not None:
            metadata["links"] = links

        return metadata

    @staticmethod
    def _normalize_permissions(raw_value: Optional[str]) -> Optional[str]:
        """Normalize permission payloads to a JSON-dumped string."""
        if raw_value is None:
            return None
        try:
            permissions = json.loads(raw_value)
            return json.dumps(permissions)
        except json.JSONDecodeError:
            return raw_value

    @staticmethod
    def _load_optional_json_label(
        labels: Mapping[str, Any], key: str, fallback: Dict[str, Any] | List[Any]
    ) -> Optional[Dict[str, Any] | List[Any]]:
        """Attempt to parse a LABEL json payload when the key is present."""
        if key not in labels:
            return None
        try:
            parsed = json.loads(labels[key])
            if isinstance(parsed, (dict, list)):
                return cast(Dict[str, Any] | List[Any], parsed)
            return fallback
        except json.JSONDecodeError:
            return fallback

    @staticmethod
    def _docker_metadata(image_info: Dict[str, Any]) -> Dict[str, str]:
        """Extract docker + tag metadata, falling back to ID snippet."""
        repo_tags = image_info.get("RepoTags", [])
        if repo_tags:
            repo_tag = repo_tags[0]
            if ":" in repo_tag:
                repo, tag = repo_tag.rsplit(":", 1)
                return {"docker": repo, "tag": tag}
            return {"docker": repo_tag, "tag": "latest"}

        image_id = image_info.get("Id", "")
        docker = image_id[:12] if image_id else "unknown"
        return {"docker": docker, "tag": "latest"}

    @staticmethod
    def _get_docker_platform_from_image_info(config: Dict[str, Any]) -> DockerPlatforms | None:
        print("DEBUG config: ", config)
        match config.get("Architecture", None):
            case "arm/v6" | "arm/v7":
                return DockerPlatforms.ARM_V7
            case "amd64":
                return DockerPlatforms.AMD64
            case "arm64":
                return DockerPlatforms.ARM64
            case _:
                return None

    @staticmethod
    def _ensure_extension_name(metadata: Dict[str, Any]) -> None:
        """Ensure the metadata has a friendly name fallback."""
        if "name" in metadata:
            return

        default_name = "Unknown Extension"
        company = metadata.get("company")
        if isinstance(company, dict):
            metadata["name"] = company.get("name", default_name)
            return

        metadata["name"] = metadata.get("docker", default_name).split("/")[-1]

    @classmethod
    async def create_temporary_extension(cls, image_name: str, metadata: Dict[str, Any]) -> "Extension":
        """
        Create a temporary extension with empty identifier to track the uploaded image.
        """

        temp_tag = f"{TEMP_EXTENSION_TAG_PREFIX}{uuid.uuid4().hex[:8]}"
        now = int(time.monotonic())

        # Extract or set defaults
        DEFAULT_EXTENSION_NAME = "Unknown Extension"
        name = metadata.get("name", DEFAULT_EXTENSION_NAME)
        docker = metadata.get("docker", image_name.split(":")[0] if ":" in image_name else image_name)
        permissions = metadata.get("permissions", json.dumps({}))

        # Create temporary extension with empty identifier
        temp_source = ExtensionSource(
            identifier="",  # Empty identifier marks it as temporary
            tag=temp_tag,
            name=name,
            docker=docker,
            enabled=False,
            permissions=permissions,
            user_permissions="",
        )

        extension = Extension(temp_source)

        # Save temporary extension settings
        # Use temp_tag for the settings entry, but docker points to actual loaded image
        temp_settings = ExtensionSettings(
            identifier="",
            name=name,
            docker=docker,  # This is the actual loaded image repo
            tag=temp_tag,  # Use temp_tag to identify this temporary entry
            permissions=permissions,
            enabled=False,
            user_permissions="",
        )
        extension._save_settings(temp_settings)
        cls.temp_extension_activity[temp_tag] = (now, now)

        # Tag the loaded image with the temp_tag for reference
        async with DockerCtx() as client:
            try:
                await client.images.tag(image_name, f"{docker}:{temp_tag}")
            except Exception as error:
                logger.warning(f"Failed to tag image with temp tag: {error}")

        return extension

    @classmethod
    async def finalize_temporary_extension(cls, temp_extension: "Extension", source: ExtensionSource) -> "Extension":
        """
        Finalize a temporary extension by assigning a valid identifier and updating settings.
        """
        old_settings = temp_extension.settings

        # Create new extension with valid identifier
        new_extension = Extension(source)

        # Remove old temporary extension
        temp_extension._save_settings()
        cls.temp_extension_activity.pop(old_settings.tag, None)

        # Retag uploaded image with final coordinates and drop the temporary tag reference
        if old_settings.docker != source.docker or old_settings.tag != source.tag:
            async with DockerCtx() as client:
                temp_reference = f"{old_settings.docker}:{old_settings.tag}"
                new_reference = f"{source.docker}:{source.tag}"
                try:
                    await client.images.tag(temp_reference, new_reference)
                except Exception as error:
                    logger.warning(f"Failed to tag image: {error}")
                try:
                    await client.images.delete(temp_reference, force=True, noprune=False)
                except Exception as error:
                    logger.warning(f"Failed to remove temporary image tag {temp_reference}: {error}")

        return new_extension

    @classmethod
    def keep_temporary_extension_alive(cls, temp_tag: str) -> None:
        """
        Refresh the keep-alive timestamp for a temporary extension identified by temp_tag.
        """
        temp_settings = cls._fetch_settings("", temp_tag)
        if temp_settings.identifier:
            raise ExtensionNotFound(f"Extension with tag {temp_tag} is not temporary")

        now = int(time.monotonic())
        created_at, _ = cls.temp_extension_activity.get(temp_tag, (now, now))
        cls.temp_extension_activity[temp_tag] = (created_at, now)

    @classmethod
    async def cleanup_temporary_extensions(cls) -> None:
        """
        Clean up temporary extensions (those with empty identifiers) and their images when expired.
        """
        extensions: List[ExtensionSettings] = cls._list_settings()
        temp_extensions = [ext for ext in extensions if not ext.identifier or ext.identifier == ""]
        active_temp_refs: Set[str] = {f"{ext.docker}:{ext.tag}" for ext in temp_extensions}

        now = int(time.monotonic())
        for ext in temp_extensions:
            timestamps = cls.temp_extension_activity.get(ext.tag)
            if timestamps is None:
                timestamps = (now, now)
                cls.temp_extension_activity[ext.tag] = timestamps
            created_at, last_keepalive = timestamps
            last_keepalive = last_keepalive or created_at or 0
            if last_keepalive and now - last_keepalive < TEMP_EXTENSION_KEEPALIVE_TTL_SECONDS:
                continue

            try:
                extension = Extension(ExtensionSource.from_settings(ext))
                await extension.uninstall()
                cls.temp_extension_activity.pop(ext.tag, None)
                active_temp_refs.discard(f"{ext.docker}:{ext.tag}")
                logger.info(f"Cleaned up temporary extension {ext.docker}:{ext.tag}")
            except Exception as error:
                logger.warning(f"Failed to cleanup temporary extension {ext.docker}:{ext.tag}: {error}")

        await cls._cleanup_orphan_temp_tags(active_temp_refs)

    @classmethod
    async def _cleanup_orphan_temp_tags(cls, active_temp_refs: Set[str]) -> None:
        """
        Remove docker image tags that follow the temporary naming convention but are no longer tracked in settings.
        """
        async with DockerCtx() as client:
            try:
                images = await client.images.list()
            except Exception as error:
                logger.warning(f"Failed to list images for temporary cleanup: {error}")
                return

            for image in images:
                repo_tags = image.get("RepoTags") or []
                for reference in repo_tags:
                    if not isinstance(reference, str):
                        continue
                    if ":" not in reference:
                        continue
                    _, tag = reference.rsplit(":", 1)
                    if not tag.startswith(TEMP_EXTENSION_TAG_PREFIX):
                        continue

                    if reference in active_temp_refs:
                        continue

                    try:
                        await client.images.delete(reference, force=True, noprune=False)
                        logger.info(f"Removed orphan temporary tag {reference}")
                    except Exception as error:
                        logger.warning(f"Failed to remove orphan temporary tag {reference}: {error}")
