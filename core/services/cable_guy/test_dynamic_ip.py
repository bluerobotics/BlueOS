import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator
from unittest.mock import MagicMock

import appdirs
import psutil
import pyroute2
import pytest
from fastapi.testclient import TestClient

_CABLE_GUY_DIR = str(Path(__file__).resolve().parent)
_MODULES = ("api", "api.dns", "api.manager", "api.settings", "config", "main", "networksetup", "typedefs")


@pytest.fixture(name="cable_guy")
def fixture_cable_guy(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Any]:
    # The manager opens netlink sockets and the system D-Bus on import, which only exists on a vehicle.
    previous = {name: sys.modules.pop(name, None) for name in _MODULES}
    monkeypatch.syspath_prepend(_CABLE_GUY_DIR)
    monkeypatch.setattr(appdirs, "user_config_dir", lambda *args, **kwargs: str(tmp_path))
    for name in ("IW", "IPRoute", "NDB"):
        monkeypatch.setattr(pyroute2, name, MagicMock())
    monkeypatch.setitem(
        sys.modules,
        "networksetup",
        SimpleNamespace(AbstractNetworkHandler=object, NetworkHandlerDetector=object),
    )
    monkeypatch.setattr(psutil, "net_if_addrs", lambda: {"enx0a1b2c": []})

    import main  # pylint: disable=import-outside-toplevel

    main.manager.network_handler = MagicMock()
    main.manager.save = MagicMock()  # type: ignore[method-assign]
    yield main

    for name, module in previous.items():
        sys.modules.pop(name, None)
        if module is not None:
            sys.modules[name] = module


def saved_names(main: Any) -> list[str]:
    return [interface.name for interface in main.manager._settings.content]


def test_unknown_interface_is_rejected_and_not_saved(cable_guy: Any) -> None:
    client = TestClient(cable_guy.app)

    response = client.post("/v1.0/dynamic_ip", params={"interface_name": "nonexistent0"})

    assert response.status_code == 400
    assert "nonexistent0" in response.json()["detail"]
    assert "nonexistent0" not in saved_names(cable_guy)
    cable_guy.manager.network_handler.trigger_dynamic_ip_acquisition.assert_not_called()


def test_client_marker_is_saved_after_the_trigger_succeeds(cable_guy: Any) -> None:
    client = TestClient(cable_guy.app)

    response = client.post("/v1.0/dynamic_ip", params={"interface_name": "enx0a1b2c"})

    assert response.status_code == 200
    cable_guy.manager.network_handler.trigger_dynamic_ip_acquisition.assert_called_once_with("enx0a1b2c")
    assert "enx0a1b2c" in saved_names(cable_guy)


def test_client_marker_is_not_saved_when_the_trigger_fails(cable_guy: Any) -> None:
    cable_guy.manager.network_handler.trigger_dynamic_ip_acquisition.side_effect = RuntimeError("dhclient failed")
    client = TestClient(cable_guy.app, raise_server_exceptions=False)

    response = client.post("/v1.0/dynamic_ip", params={"interface_name": "enx0a1b2c"})

    assert response.status_code == 500
    assert "enx0a1b2c" not in saved_names(cable_guy)
