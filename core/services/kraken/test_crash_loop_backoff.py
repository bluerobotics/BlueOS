# isort: skip_file
import sys
from pathlib import Path
from typing import Callable, Iterator, List
from unittest import mock

import pytest

_KRAKEN_DIR = str(Path(__file__).resolve().parent)
sys.path.insert(0, _KRAKEN_DIR)
_saved = {module_name: sys.modules.get(module_name) for module_name in ("config", "settings", "utils")}
for module_name in _saved:
    sys.modules.pop(module_name, None)

from extension import extension as extension_module  # noqa: E402
from extension.extension import Extension  # noqa: E402
from extension.models import ExtensionSource  # noqa: E402
from harbor import ContainerManager  # noqa: E402
from kraken import Kraken  # noqa: E402
from settings import ExtensionSettings  # noqa: E402

for module_name, module in _saved.items():
    if module is not None:
        sys.modules[module_name] = module
    else:
        sys.modules.pop(module_name, None)

pytestmark = pytest.mark.asyncio

NOW = 100_000
STABLE_RUN_SECONDS = 60
STARTER_PERIOD = 5
fake_time = {"now": NOW}


def make_settings() -> ExtensionSettings:
    return ExtensionSettings(
        identifier="test.crashy",
        name="crashy",
        docker="test/crashy",
        tag="1.0",
        permissions="{}",
        enabled=True,
        user_permissions="{}",
    )


KEY = "test.crashy1.0"


@pytest.fixture(autouse=True)
def clock() -> Iterator[None]:
    Extension.start_attempts.clear()
    Extension.locked_entries.clear()
    fake_time["now"] = NOW
    with mock.patch("time.monotonic", side_effect=lambda: fake_time["now"]):
        yield
    Extension.start_attempts.clear()


async def run_starter(settings: ExtensionSettings, is_running: bool) -> None:
    container = mock.Mock()
    container.name = f"/{settings.container_name()}"
    kraken = object.__new__(Kraken)
    kraken.manifest = mock.Mock(fetch_extension_version=mock.AsyncMock(return_value=None))
    with mock.patch.object(
        ContainerManager, "get_running_containers", return_value=[container] if is_running else []
    ), mock.patch.object(Extension, "_fetch_settings", return_value=[settings]), mock.patch.object(
        Extension, "start", mock.AsyncMock()
    ):
        await kraken.init_dead_extensions()


async def test_good_start_keeps_the_attempt_count() -> None:
    settings = make_settings()
    client = mock.AsyncMock()
    client.images.inspect.return_value = {"Id": "sha256:abc"}
    docker_ctx = mock.MagicMock()
    docker_ctx.return_value.__aenter__.return_value = client
    with mock.patch.object(extension_module, "DockerCtx", docker_ctx), mock.patch.object(
        Extension, "settings", settings
    ), mock.patch.object(Extension, "_start_or_create", mock.AsyncMock()):
        await Extension(ExtensionSource.from_settings(settings)).start()

    assert Extension.start_attempts[KEY] == (1, NOW)
    # The container died again: the next check must wait before it starts it
    assert not object.__new__(Kraken)._extension_start_try_valid(settings)


async def test_delay_grows_and_is_capped() -> None:
    settings = make_settings()
    kraken = object.__new__(Kraken)
    for attempts, age, valid in [(1, 11, False), (1, 13, True), (10, 599, False), (10, 601, True)]:
        Extension.start_attempts[KEY] = (attempts, NOW - age)
        assert kraken._extension_start_try_valid(settings) is valid, (attempts, age)


async def test_attempts_reset_after_a_stable_run() -> None:
    Extension.start_attempts[KEY] = (3, NOW - STABLE_RUN_SECONDS - 1)
    await run_starter(make_settings(), True)
    assert KEY not in Extension.start_attempts


async def test_attempts_kept_while_the_run_is_short() -> None:
    Extension.start_attempts[KEY] = (3, NOW - 5)
    await run_starter(make_settings(), True)
    assert Extension.start_attempts[KEY][0] == 3


async def test_attempts_reset_only_after_more_than_the_stable_run() -> None:
    for age, kept in [(STABLE_RUN_SECONDS, True), (STABLE_RUN_SECONDS + 1, False)]:
        Extension.start_attempts[KEY] = (3, NOW - age)
        await run_starter(make_settings(), True)
        assert (KEY in Extension.start_attempts) is kept, age


async def test_a_dead_container_keeps_the_attempt_count_however_old() -> None:
    Extension.start_attempts[KEY] = (3, NOW - 10 * STABLE_RUN_SECONDS)
    await run_starter(make_settings(), False)
    assert Extension.start_attempts[KEY][0] == 3


@pytest.mark.parametrize("action", ["enable", "disable"])
async def test_enable_and_disable_clear_the_backoff_so_the_next_check_acts_at_once(action: str) -> None:
    settings = make_settings()
    Extension.start_attempts[KEY] = (9, NOW - 1)
    kraken = object.__new__(Kraken)
    assert not kraken._extension_start_try_valid(settings)
    with mock.patch.object(Extension, "settings", settings), mock.patch.object(
        Extension, "_save_settings"
    ), mock.patch.object(Extension, "remove", mock.AsyncMock()):
        await getattr(Extension(ExtensionSource.from_settings(settings)), action)()

    assert KEY not in Extension.start_attempts
    assert kraken._extension_start_try_valid(settings) is (action == "enable")


async def crash_loop(
    lifetime: Callable[[int], int],
    seconds: int,
    docker_down: Callable[[int], bool] = lambda _elapsed: False,
    create_fails: bool = False,
) -> List[int]:
    """Runs the starter every 5 s on a host where a started container stays up for lifetime(elapsed) s.

    Returns the elapsed seconds of every container start.
    """
    settings = make_settings()
    kraken = object.__new__(Kraken)
    kraken.manifest = mock.Mock(fetch_extension_version=mock.AsyncMock(return_value=None))
    starts: List[int] = []
    exit_at = [0]

    async def list_running() -> List[mock.Mock]:
        if docker_down(fake_time["now"] - NOW):
            raise RuntimeError("docker is down")
        container = mock.Mock()
        container.name = f"/{settings.container_name()}"
        return [container] if exit_at[0] > fake_time["now"] else []

    async def start_or_create(*_args: object) -> mock.Mock:
        if create_fails:
            raise RuntimeError("cannot create")
        container = mock.Mock()

        async def start() -> None:
            starts.append(fake_time["now"] - NOW)
            exit_at[0] = fake_time["now"] + lifetime(fake_time["now"] - NOW)

        container.start = start
        return container

    client = mock.AsyncMock()
    client.images.inspect.return_value = {"Id": "sha256:abc"}
    docker_ctx = mock.MagicMock()
    docker_ctx.return_value.__aenter__.return_value = client
    with mock.patch.object(ContainerManager, "get_running_containers", list_running), mock.patch.object(
        Extension, "_fetch_settings", return_value=[settings]
    ), mock.patch.object(extension_module, "DockerCtx", docker_ctx), mock.patch.object(
        Extension, "settings", settings
    ), mock.patch.object(
        Extension, "_start_or_create", start_or_create
    ):
        for _ in range(seconds // STARTER_PERIOD):
            await kraken.init_dead_extensions()
            fake_time["now"] += STARTER_PERIOD
    return starts


async def test_a_crash_loop_starts_less_and_less_often() -> None:
    starts = await crash_loop(lambda _elapsed: 1, 700)
    assert starts == [0, 15, 30, 50, 80, 125, 200, 340, 610]
    assert len([start for start in starts if start < 60]) <= 4


async def test_the_delay_starts_over_after_a_healthy_run() -> None:
    def lifetime(elapsed: int) -> int:
        return 200 if 40 <= elapsed < 400 else 1

    starts = await crash_loop(lifetime, 700)
    # Three quick crashes, one healthy run of 200 s (from 50 s), then the same steps from zero
    assert starts == [0, 15, 30, 50, 250, 450, 465, 480, 500, 530, 575, 650]


async def test_a_failed_docker_listing_neither_starts_nor_resets_the_backoff() -> None:
    starts = await crash_loop(lambda _elapsed: 1, 400, docker_down=lambda elapsed: 100 <= elapsed < 160)
    assert starts == [0, 15, 30, 50, 80, 160, 235, 375]


async def test_a_container_that_cannot_be_created_backs_off_too() -> None:
    starts = await crash_loop(lambda _elapsed: 1, 200, create_fails=True)
    assert starts == []
    assert Extension.start_attempts[KEY] == (6, NOW + 125)
