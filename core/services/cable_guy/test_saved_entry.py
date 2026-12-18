import sys
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import psutil
import pytest
from fastapi.testclient import TestClient

_CABLE_GUY_DIR = str(Path(__file__).resolve().parent)
sys.path.insert(0, _CABLE_GUY_DIR)

from test_dynamic_ip import (  # noqa: E402  pylint: disable=wrong-import-position
    import_cable_guy,
    saved_names,
)


@pytest.fixture(name="cable_guy")
def fixture_cable_guy(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    main = import_cable_guy(monkeypatch, tmp_path)
    main.manager.network_handler = MagicMock()

    # What the real handler does for a link that is not present: ipr.link_lookup returns []
    def remove_static_ip(interface_name: str, _ip: str) -> None:
        if interface_name not in psutil.net_if_addrs():
            raise IndexError("list index out of range")

    main.manager.network_handler.remove_static_ip.side_effect = remove_static_ip

    from typedefs import (  # pylint: disable=import-outside-toplevel
        AddressMode,
        InterfaceAddress,
        NetworkInterface,
        Route,
    )

    marker = InterfaceAddress(ip="0.0.0.0", mode=AddressMode.Client)
    main.manager._settings.content = [
        NetworkInterface(name="enx0a1b2c", addresses=[marker], routes=[]),
        NetworkInterface(
            name="nonexistent0",
            addresses=[marker],
            routes=[Route(destination="10.0.0.0/8", gateway="10.0.0.1", managed=True)],
            priority=50,
        ),
    ]
    return main


def test_delete_address_cannot_remove_the_entry_of_a_missing_interface(cable_guy: Any) -> None:
    client = TestClient(cable_guy.app, raise_server_exceptions=False)

    response = client.delete("/v1.0/address", params={"interface_name": "nonexistent0", "ip_address": "0.0.0.0"})

    assert response.status_code == 500
    assert "nonexistent0" in saved_names(cable_guy)


def test_saved_entry_of_a_missing_interface_is_removed(cable_guy: Any) -> None:
    client = TestClient(cable_guy.app, raise_server_exceptions=False)

    response = client.delete("/v1.0/ethernet", params={"interface_name": "nonexistent0"})

    assert response.status_code == 200
    assert saved_names(cable_guy) == ["enx0a1b2c"]
    cable_guy.manager.network_handler.remove_static_ip.assert_not_called()


def test_saved_entry_of_a_present_interface_is_removed_without_touching_the_interface(cable_guy: Any) -> None:
    client = TestClient(cable_guy.app, raise_server_exceptions=False)

    response = client.delete("/v1.0/ethernet", params={"interface_name": "enx0a1b2c"})

    assert response.status_code == 200
    assert saved_names(cable_guy) == ["nonexistent0"]
    cable_guy.manager.network_handler.remove_static_ip.assert_not_called()


def test_removing_an_entry_that_is_not_saved_returns_404(cable_guy: Any) -> None:
    client = TestClient(cable_guy.app, raise_server_exceptions=False)

    response = client.delete("/v1.0/ethernet", params={"interface_name": "unknown0"})

    assert response.status_code == 404
    assert "unknown0" in response.json()["detail"]
    assert saved_names(cable_guy) == ["enx0a1b2c", "nonexistent0"]
