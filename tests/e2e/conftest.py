import logging
import os
from collections.abc import Iterator

import pytest
from blueos.core import BlueOS
from targets.sil.target import SilTarget
from targets.target import Target
from targets.vnav.target import VnavTarget

logger = logging.getLogger(__name__)
TARGETS = {"sil": SilTarget, "vnav": VnavTarget}


@pytest.fixture(
    name="target",
    scope="session",
    params=[TARGETS[os.environ.get("E2E_TARGET", "sil")]],
    ids=lambda target_class: target_class.name,
)
def target_fixture(request: pytest.FixtureRequest) -> Iterator[Target]:
    target = request.param()
    logger.info("setting up %s target...", target.name)
    try:
        target.up()
    except NotImplementedError:
        pytest.skip(f"{target.name} target not implemented")
    except BaseException:
        target.down()
        raise
    yield target
    target.down()


@pytest.fixture(name="blueos", scope="session")
def blueos_fixture(target: Target) -> BlueOS:
    blueos = BlueOS(target.base_url)
    blueos.wait_ready()
    return blueos
