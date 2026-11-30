from collections.abc import Iterator

import pytest
from blueos.core import BlueOS
from features.network import Router


@pytest.fixture
def network_without_dhcp_server(router: Router, blueos: BlueOS) -> Iterator[None]:
    try:
        with router.without_dhcp_server():
            blueos.restart()
            yield
    finally:
        blueos.restart()
