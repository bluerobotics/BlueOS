import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import appdirs
import psutil
import pyroute2
import pytest
from fastapi.testclient import TestClient

_CABLE_GUY_DIR = str(Path(__file__).resolve().parent)
_MODULES = ("api", "api.dns", "api.manager", "api.settings", "config", "main", "networksetup", "typedefs")


def import_cable_guy(monkeypatch: pytest.MonkeyPatch, config_dir: Path) -> Any:
    # The manager opens netlink sockets and the system D-Bus on import, which only exists on a vehicle.
    # Each setitem records the original entry, so monkeypatch restores it even when the import below raises.
    for name in _MODULES:
        monkeypatch.setitem(sys.modules, name, None)
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.syspath_prepend(_CABLE_GUY_DIR)
    monkeypatch.setattr(appdirs, "user_config_dir", lambda *args, **kwargs: str(config_dir))
    for name in ("IW", "IPRoute", "NDB"):
        monkeypatch.setattr(pyroute2, name, MagicMock())
    monkeypatch.setitem(
        sys.modules, "networksetup", SimpleNamespace(AbstractNetworkHandler=object, NetworkHandlerDetector=object)
    )
    monkeypatch.setattr(psutil, "net_if_addrs", lambda: {"enx0a1b2c": []})

    import main  # pylint: disable=import-outside-toplevel

    return main


@pytest.fixture(name="cable_guy")
def fixture_cable_guy(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    main = import_cable_guy(monkeypatch, tmp_path)
    main.manager.network_handler = MagicMock()
    main.manager.save = MagicMock()
    return main


def test_failed_import_does_not_leak_the_stubs(tmp_path: Path) -> None:
    not_a_directory = tmp_path / "file"
    not_a_directory.touch()
    before = {name: sys.modules.get(name) for name in _MODULES}

    with pytest.MonkeyPatch.context() as monkeypatch:
        with pytest.raises(FileExistsError):
            import_cable_guy(monkeypatch, not_a_directory)

    assert {name: sys.modules.get(name) for name in _MODULES} == before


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


def test_client_marker_is_not_saved_when_the_handler_raises(cable_guy: Any) -> None:
    cable_guy.manager.network_handler.trigger_dynamic_ip_acquisition.side_effect = RuntimeError("dhclient failed")
    client = TestClient(cable_guy.app, raise_server_exceptions=False)

    response = client.post("/v1.0/dynamic_ip", params={"interface_name": "enx0a1b2c"})

    assert response.status_code == 500
    assert "enx0a1b2c" not in saved_names(cable_guy)
