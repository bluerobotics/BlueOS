# isort: skip_file
import asyncio
import sys
from pathlib import Path
from typing import Generator, List
from unittest import mock

import pytest

_KRAKEN_DIR = str(Path(__file__).resolve().parent)
sys.path.insert(0, _KRAKEN_DIR)
# Root pytest also collects the other services, whose top-level `config` and
# `settings` modules would otherwise be the ones imported here.
_saved = {module_name: sys.modules.get(module_name) for module_name in ("config", "settings", "utils")}
for module_name in _saved:
    sys.modules.pop(module_name, None)

from loguru import logger  # noqa: E402
from extension.exceptions import IncompatibleExtension  # noqa: E402
from jobs import JobsManager  # noqa: E402
from jobs.exceptions import JobNotFound  # noqa: E402
from jobs.models import Job, JobMethod  # noqa: E402
from kraken import Kraken  # noqa: E402
from settings import ExtensionSettings  # noqa: E402

for module_name, module in _saved.items():
    if module is not None:
        sys.modules[module_name] = module
    else:
        sys.modules.pop(module_name, None)

pytestmark = pytest.mark.asyncio


@pytest.fixture(name="warning_log")
def fixture_warning_log() -> Generator[List[str], None, None]:
    messages: List[str] = []
    handler_id = logger.add(lambda message: messages.append(str(message)), level="WARNING")
    yield messages
    logger.remove(handler_id)


async def test_incompatible_dead_extension_logs_the_reason(warning_log: List[str]) -> None:
    ext = ExtensionSettings(
        identifier="ext", name="Ext", docker="bluerobotics/blueos-ext", tag="1.0.0", permissions="{}",
        enabled=True, user_permissions="",
    )  # fmt: skip
    kraken = mock.Mock()
    kraken._extension_start_try_valid.return_value = True
    kraken.manifest.fetch_extension_version = mock.AsyncMock(side_effect=IncompatibleExtension("needs core 1.5"))
    extension_class = mock.Mock()
    extension_class._fetch_settings.return_value = [ext]
    extension_class.return_value.start = mock.AsyncMock()
    with (
        mock.patch("kraken.ContainerManager.get_running_containers", mock.AsyncMock(return_value=[])),
        mock.patch("kraken.Extension", extension_class),
    ):
        await Kraken.init_dead_extensions(kraken)

    assert any("not compatible anymore" in message and "needs core 1.5" in message for message in warning_log)
    extension_class.return_value.start.assert_awaited_once()
    # an incompatible extension is still started, from the tag already in the settings, with no digest
    assert extension_class.call_args.args[1] is None


@pytest.mark.parametrize("error", [JobNotFound("missing"), RuntimeError("jobs broken")])
def test_default_install_job_lookup(error: Exception) -> None:
    with mock.patch.object(JobsManager, "get_by_identifier", side_effect=error):
        if isinstance(error, JobNotFound):
            assert Kraken.is_install_default_ext_job_created(mock.Mock(), "job") is False
        else:
            with pytest.raises(RuntimeError, match="jobs broken"):
                Kraken.is_install_default_ext_job_created(mock.Mock(), "job")


def test_default_install_job_found() -> None:
    job = Job(id="job", route="v2.0/extension", method=JobMethod.POST, body={}, retries=1)
    with mock.patch.object(JobsManager, "get_by_identifier", return_value=job):
        assert Kraken.is_install_default_ext_job_created(mock.Mock(), "job") is True


async def test_cleaner_task_keeps_running_after_a_default_setup_error(warning_log: List[str]) -> None:
    kraken = mock.Mock()
    kraken.is_running = True
    kraken.setup_default_extensions = mock.AsyncMock(side_effect=RuntimeError("jobs broken"))
    for step in ("kill_invalid_extensions", "kill_dangling_containers", "cleanup_temporary_extensions"):
        setattr(kraken, step, mock.AsyncMock())

    async def second_pass_then_stop(_delay: float) -> None:
        if kraken.setup_default_extensions.await_count == 2:
            kraken.is_running = False

    with mock.patch("kraken.asyncio.sleep", second_pass_then_stop):
        await asyncio.wait_for(Kraken.start_cleaner_task(kraken), timeout=5)

    assert kraken.setup_default_extensions.await_count == 2
    for cleanup_step in (
        kraken.kill_invalid_extensions,
        kraken.kill_dangling_containers,
        kraken.cleanup_temporary_extensions,
    ):
        assert cleanup_step.await_count == 2
    assert any("jobs broken" in message and "Traceback" in message for message in warning_log)
