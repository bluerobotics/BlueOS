import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Generator, List
from unittest.mock import MagicMock, patch

import pytest
from docker.errors import NotFound
from pyfakefs.fake_filesystem_unittest import TestCase

from bootstrap.bootstrap import Bootstrapper

SAMPLE_JSON = """{
    "core": {
        "tag": "master",
        "image": "bluerobotics/blueos-core",
        "enabled": true,
        "webui": false,
        "network": "host",
        "binds": {
            "/dev/": {
                "bind": "/dev/",
                "mode": "rw"
            },
            "/var/run/wpa_supplicant/wlan0": {
                "bind": "/var/run/wpa_supplicant/wlan0",
                "mode": "rw"
            },
            "/tmp/wpa_playground": {
                "bind": "/tmp/wpa_playground",
                "mode": "rw"
            }
        },
        "privileged": true
    },
    "ttyd": {
        "tag": "master",
        "image": "bluerobotics/companion-ttyd",
        "enabled": true,
        "webui": false,
        "network": "host",
        "binds": {},
        "privileged": true
    }
}"""


class FakeContainer:
    """Mocks a single Container from Docker-py"""

    def __init__(self, name: str, raise_if_stopped: bool = False) -> None:
        self.name: str = name
        self.client: Any
        self.raise_if_stopped = raise_if_stopped
        self.created_time = time.monotonic()
        print(f"created container {self.name} at {self.created_time}")

    def age(self) -> float:
        return time.monotonic() - self.created_time

    def set_client(self, client: Any) -> None:
        self.client = client

    def remove(self) -> None:
        if self.raise_if_stopped:
            raise RuntimeError("Container cannot be stopped")
        print(f"removing container {self.name}")
        self.client.containers.remove(self.name)

    def stop(self) -> None:
        pass

    def __repr__(self) -> str:
        return self.name


class FakeContainers:
    """Mocks "Containers" class from docker-py"""

    def __init__(self, containers: List[FakeContainer], client: "FakeClient"):
        self.containers: Dict[str, FakeContainer] = {container.name: container for container in containers}
        self.client = client

    def get(self, container: str) -> FakeContainer:
        result = self.containers.get(container, None)
        if result is None:
            raise NotFound("Container not found")
        return result

    def remove(self, container: str) -> None:
        del self.containers[container]

    # suppress warnings as we need to keep the same signature
    # pylint: disable=unused-argument
    def run(self, image: str, name: str = "", **kargs: Dict[str, Any]) -> None:
        self.containers[name] = FakeContainer(name)
        self.containers[name].set_client(self.client)

    def list(self) -> List[FakeContainer]:
        return list(self.containers.values())


@dataclass
class FakeImage:
    image: str
    tags: List[str]


class FakeImages:
    @staticmethod
    def pull(_image: str) -> None:
        return

    @staticmethod
    def list(image_name: str) -> List[FakeImage]:
        return [FakeImage(image=image_name, tags=["master"])]


class FakeApi:
    """Mocks the low level "APIClient" class from docker-py, as exposed by DockerClient.api"""

    def __init__(self, client: "FakeClient") -> None:
        self.client = client
        self.created: Dict[str, Any] = {}

    @staticmethod
    def create_host_config(**kwargs: Any) -> Dict[str, Any]:
        return kwargs

    def create_container(self, image: str, name: str = "", **kwargs: Any) -> Dict[str, str]:
        self.created = {"image": image, "name": name, **kwargs}
        self.client.containers.run(image, name=name, **kwargs)
        return {"Id": name}

    @staticmethod
    def start(_container_id: str) -> None:
        return


class FakeClient:
    """Mocks a docker-py client for testing purposes"""

    def __init__(self) -> None:
        self.containers = FakeContainers([], self)
        self.api = FakeApi(self)
        self.images = FakeImages()

    def set_active_dockers(self, containers: List[FakeContainer]) -> None:
        for container in containers:
            container.set_client(self)
        self.containers = FakeContainers(containers, self)


class FakeLowLevelAPI:

    progress_text: List[str] = [
        "Pretending we are pulling image {0}",
        "Almost there..",
        "Done!",
    ]

    def pull(self, image: str, stream: bool = True, decode: bool = True) -> Generator[Dict[str, Any], None, None]:
        if not stream or not decode:
            raise NotImplementedError
        for line in self.progress_text:
            yield {"status": line.format(image), "progressDetail": {}, "id": "e72ac664f4f0"}


# The "type: ignore" comment in the next line addresses the fact that TestCase is Any,
# which mypy disallows subclassing
class BootstrapperTests(TestCase):  # type: ignore
    external_defaults = ""

    def load_external_defaults(self) -> str:
        with open("bootstrap/startup.json.default", encoding="utf-8") as f:
            return f.read()

    def setUp(self) -> None:
        # we need to store this before we setup the fake filesystem
        self.external_defaults = self.load_external_defaults()
        self.setUpPyfakefs()
        self.setupRequestsMock()

    def setupRequestsMock(self) -> None:
        # Create a mock response object
        self.mock_response = MagicMock()
        # Patch the requests.get function to return the mock response
        self.requests_mock = patch("requests.get", return_value=self.mock_response)
        self.mock_get = self.requests_mock.start()

    @pytest.mark.timeout(10)
    def test_start_core(self) -> None:
        self.fs.create_file(Bootstrapper.DOCKER_CONFIG_FILE_PATH, contents=SAMPLE_JSON)
        fake_client = FakeClient()
        bootstrapper = Bootstrapper(fake_client, FakeLowLevelAPI())
        bootstrapper.start("core")

    @pytest.mark.timeout(10)
    def test_start_core_sends_binds_only_in_host_config(self) -> None:
        self.fs.create_file(Bootstrapper.DOCKER_CONFIG_FILE_PATH, contents=SAMPLE_JSON)
        fake_client = FakeClient()
        bootstrapper = Bootstrapper(fake_client, FakeLowLevelAPI())
        bootstrapper.start("core")
        created = fake_client.api.created
        assert "volumes" not in created
        assert created["name"] == "blueos-core"
        assert created["host_config"]["log_config"]["Config"]["max-size"] == "30m"

    @pytest.mark.timeout(10)
    def test_start_core_and_ttyd(self) -> None:
        self.fs.create_file(Bootstrapper.DOCKER_CONFIG_FILE_PATH, contents=SAMPLE_JSON)
        fake_client = FakeClient()
        bootstrapper = Bootstrapper(fake_client, FakeLowLevelAPI())
        bootstrapper.start("core")
        self.mock_response.json.return_value = {"repository": ["core"]}
        # we don't check if ttyd is running with requests, so no mock is required
        bootstrapper.start("ttyd")
        assert bootstrapper.is_running("core")
        assert bootstrapper.is_running("ttyd")

    @pytest.mark.timeout(10)
    def test_start_core_no_config(self) -> None:
        self.fs.create_file(Bootstrapper.DEFAULT_FILE_PATH, contents=SAMPLE_JSON)
        self.fs.create_dir(Path(Bootstrapper.DOCKER_CONFIG_PATH))
        fake_client = FakeClient()
        bootstrapper = Bootstrapper(fake_client, FakeLowLevelAPI())
        bootstrapper.start("core")
        self.mock_response.json.return_value = {"repository": ["core"]}
        assert bootstrapper.is_running("core")

    @pytest.mark.timeout(10)
    def test_is_running(self) -> None:
        fake_client = FakeClient()
        bootstrapper = Bootstrapper(fake_client, FakeLowLevelAPI())

        fake_client.set_active_dockers([])
        assert bootstrapper.is_running("core") is False

        fake_core = FakeContainer(Bootstrapper.CORE_CONTAINER_NAME)
        fake_client.set_active_dockers([fake_core])
        assert bootstrapper.is_running("core") is True

    @pytest.mark.timeout(10)
    def test_image_is_available_locally_qualified_tag(self) -> None:
        # Podman reports tags with the registry host in front, and startup.json
        # only carries the short form.
        fake_client = FakeClient()
        listed = patch.object(
            fake_client.images,
            "list",
            return_value=[FakeImage(image="core", tags=["docker.io/bluerobotics/blueos-core:master"])],
        )
        listed.start()
        self.addCleanup(listed.stop)
        bootstrapper = Bootstrapper(fake_client, FakeLowLevelAPI())
        assert bootstrapper.image_is_available_locally("bluerobotics/blueos-core", "master") is True

    @pytest.mark.timeout(10)
    def test_image_is_available_locally_qualified_config(self) -> None:
        # The reverse: a qualified name in startup.json, short tags from the
        # runtime, which is what Docker reports for a loaded image.
        fake_client = FakeClient()
        listed = patch.object(
            fake_client.images, "list", return_value=[FakeImage(image="core", tags=["bluerobotics/blueos-core:master"])]
        )
        listed.start()
        self.addCleanup(listed.stop)
        bootstrapper = Bootstrapper(fake_client, FakeLowLevelAPI())
        assert bootstrapper.image_is_available_locally("docker.io/bluerobotics/blueos-core", "master") is True

    @pytest.mark.timeout(10)
    def test_image_is_available_locally_absent(self) -> None:
        fake_client = FakeClient()
        listed = patch.object(
            fake_client.images,
            "list",
            return_value=[FakeImage(image="core", tags=["docker.io/bluerobotics/blueos-core:factory"])],
        )
        listed.start()
        self.addCleanup(listed.stop)
        bootstrapper = Bootstrapper(fake_client, FakeLowLevelAPI())
        assert bootstrapper.image_is_available_locally("bluerobotics/blueos-core", "master") is False

    @pytest.mark.timeout(10)
    def test_is_version_chooser_online(self) -> None:
        fake_client = FakeClient()
        bootstrapper = Bootstrapper(fake_client, FakeLowLevelAPI())

        self.mock_response.json.return_value = {"repository": []}
        assert bootstrapper.is_version_chooser_online() is False

        self.mock_response.json.return_value = {"repository": ["core"]}
        assert bootstrapper.is_version_chooser_online() is True

    @pytest.mark.timeout(10)
    def test_remove_core(self) -> None:
        fake_client = FakeClient()
        bootstrapper = Bootstrapper(fake_client, FakeLowLevelAPI())
        fake_core = FakeContainer(Bootstrapper.CORE_CONTAINER_NAME)
        fake_client.set_active_dockers([fake_core])
        self.mock_response.json.return_value = {"repository": ["core"]}
        assert bootstrapper.is_running("core") is True
        bootstrapper.remove("core")
        assert bootstrapper.is_running("core") is False

    @pytest.mark.timeout(10)
    def test_bootstrap_start(self) -> None:
        self.fs.create_file(Bootstrapper.DOCKER_CONFIG_FILE_PATH, contents=SAMPLE_JSON)
        bootstrapper = Bootstrapper(FakeClient(), FakeLowLevelAPI())
        assert bootstrapper.is_running("core") is False
        bootstrapper.run()
        self.mock_response.json.return_value = {"repository": ["core"]}
        assert bootstrapper.is_running("core") is True

    @pytest.mark.timeout(10)
    def test_bootstrap_start_bad_json(self) -> None:
        self.fs.create_file(Bootstrapper.DEFAULT_FILE_PATH, contents=SAMPLE_JSON)
        self.fs.create_file(Bootstrapper.DOCKER_CONFIG_FILE_PATH, contents=json.dumps({"potato": "bread"}))
        bootstrapper = Bootstrapper(FakeClient(), FakeLowLevelAPI())
        bootstrapper.run()
        self.mock_response.json.return_value = {"repository": ["core"]}
        assert bootstrapper.is_running("core")

    @pytest.mark.timeout(10)
    def test_bootstrap_start_invalid_json(self) -> None:
        self.fs.create_file(Bootstrapper.DEFAULT_FILE_PATH, contents=SAMPLE_JSON)
        self.fs.create_file(Bootstrapper.DOCKER_CONFIG_FILE_PATH, contents="biscoito")
        bootstrapper = Bootstrapper(FakeClient(), FakeLowLevelAPI())
        bootstrapper.run()
        self.mock_response.json.return_value = {"repository": ["core"]}
        assert bootstrapper.is_running("core")

    @pytest.mark.timeout(50)
    def test_bootstrap_core_timeout(self) -> None:
        start_time = time.monotonic()
        self.fs.create_file(Bootstrapper.DOCKER_CONFIG_FILE_PATH, contents=SAMPLE_JSON)
        self.fs.create_file(Bootstrapper.DEFAULT_FILE_PATH, contents=SAMPLE_JSON)
        fake_client = FakeClient()
        fake_client.set_active_dockers([FakeContainer(Bootstrapper.CORE_CONTAINER_NAME, raise_if_stopped=True)])
        bootstrapper = Bootstrapper(fake_client, FakeLowLevelAPI())
        bootstrapper.run()
        self.mock_response.json.return_value = {"repository": ["core"]}
        assert bootstrapper.is_running("core") is True
        # now make it stop responding to requests
        # first just remove core from the output
        self.mock_response.json.return_value = {"repository": []}

        # This should NOT timeout. An exception will be raise by the container if it stops
        bootstrapper.run()

        # This SHOULD timeout
        # mock time so it passes faster
        # this new FakeContainer will not throw when it stops
        fake_client.set_active_dockers([FakeContainer(Bootstrapper.CORE_CONTAINER_NAME)])
        mock_time = patch("time.monotonic", return_value=start_time + 1000)
        mock_time.start()
        # this should timeout AND restart core
        bootstrapper.run()
        # if the timeout worked, the container age will be zero
        assert fake_client.containers.get("blueos-core").age() == 0
        # check if the age is what we expected, just in case
        assert fake_client.containers.get("blueos-core").created_time == start_time + 1000
        mock_time.stop()

    @pytest.mark.timeout(10)
    def test_bootstrap_core_crash_loop_timeout(self) -> None:
        start_time = time.monotonic()
        defaults = json.loads(SAMPLE_JSON)
        defaults["core"]["tag"] = "stable"
        self.fs.create_file(Bootstrapper.DOCKER_CONFIG_FILE_PATH, contents=SAMPLE_JSON)
        self.fs.create_file(Bootstrapper.DEFAULT_FILE_PATH, contents=json.dumps(defaults))
        fake_client = FakeClient()
        # The image is already local, so starting core does not pull it
        local_images = patch.object(
            fake_client.images, "list", side_effect=lambda name: [FakeImage(image=name, tags=[f"{name}:master"])]
        )
        local_images.start()
        self.addCleanup(local_images.stop)
        bootstrapper = Bootstrapper(fake_client, FakeLowLevelAPI())
        self.mock_response.json.return_value = {"repository": []}
        bootstrapper.run()

        # core exits right after starting and bootstrap starts it again
        fake_client.containers.remove(Bootstrapper.CORE_CONTAINER_NAME)
        with patch("time.monotonic", return_value=start_time + 200):
            bootstrapper.run()
        assert bootstrapper.read_config_file()["core"]["tag"] == "master"

        fake_client.containers.remove(Bootstrapper.CORE_CONTAINER_NAME)
        with patch("time.monotonic", return_value=start_time + 1000):
            bootstrapper.run()
        assert bootstrapper.read_config_file()["core"]["tag"] == "stable"

    @pytest.mark.timeout(10)
    def test_bootstrap_core_slow_pull(self) -> None:
        start_time = time.monotonic()
        defaults = json.loads(SAMPLE_JSON)
        defaults["core"]["tag"] = "stable"
        self.fs.create_file(Bootstrapper.DOCKER_CONFIG_FILE_PATH, contents=SAMPLE_JSON)
        self.fs.create_file(Bootstrapper.DEFAULT_FILE_PATH, contents=json.dumps(defaults))
        bootstrapper = Bootstrapper(FakeClient(), FakeLowLevelAPI())
        self.mock_response.json.return_value = {"repository": []}
        # The image is not local, the pull finishes after the core timeout
        with patch("time.monotonic", return_value=start_time + 1000):
            bootstrapper.run()

        assert bootstrapper.read_config_file()["core"]["tag"] == "master"

    def test_default_is_valid_json(self) -> None:
        config = json.loads(self.external_defaults)
        assert config is not None
        assert "core" in config
