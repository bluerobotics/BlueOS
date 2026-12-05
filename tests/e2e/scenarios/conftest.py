from collections.abc import Callable, Iterator
from typing import TypeVar

import pytest
from blueos.core import BlueOS
from features.network import ClientPc, Router
from targets.target import Target

T = TypeVar("T")


def feature_or_skip(target: Target, kind: Callable[..., T]) -> T:
    try:
        return target.feature(kind)
    except NotImplementedError as error:
        pytest.skip(str(error))


@pytest.fixture(name="router", scope="session")
def router_fixture(target: Target) -> Router:
    return feature_or_skip(target, Router)


@pytest.fixture(name="client_pc", scope="session")
def client_pc_fixture(target: Target) -> ClientPc:
    return feature_or_skip(target, ClientPc)


@pytest.fixture(scope="module")
def network_without_internet(router: Router, blueos: BlueOS) -> Iterator[set[int]]:
    """Yields the ports of the services BlueOS ran before going offline"""
    online = {service["port"] for service in blueos.helper.web_services()}
    try:
        with router.without_internet():
            blueos.restart()
            yield online
    finally:
        # Services that started offline may not retry what they missed
        blueos.restart()
