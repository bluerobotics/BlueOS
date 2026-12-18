import importlib.util
import json
from pathlib import Path

from commonwealth.settings.manager import PydanticManager

# Loaded by path, as another service has a module named settings too
_spec = importlib.util.spec_from_file_location("ping_settings", Path(__file__).with_name("settings.py"))
assert _spec and _spec.loader
ping_settings = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ping_settings)
IgnoredPort, IgnoredPortOwnersV1, SettingsV1 = (
    ping_settings.IgnoredPort,
    ping_settings.IgnoredPortOwnersV1,
    ping_settings.SettingsV1,
)
with_saved_owners = ping_settings.with_saved_owners


def test_the_settings_file_of_the_ports_has_only_the_fields_of_an_older_version(tmp_path: Path) -> None:
    manager = PydanticManager("ping", SettingsV1, tmp_path)
    manager.settings.ping1d_specs = [ping_settings.Ping1dSettingsSpecV1.new("/dev/ttyUSB1", True)]
    manager.settings.ignored_ports = {"/dev/ttyACM1"}
    owners = PydanticManager("ignored_port_owners", IgnoredPortOwnersV1, tmp_path)
    owners.settings.owners = {"/dev/ttyACM1": "ardupilot-manager"}
    manager.save()
    owners.save()

    saved = json.loads((tmp_path / "ping" / "settings-1.json").read_text())

    # An older version does not load a file with a field that it does not know
    assert set(saved) == {"VERSION", "ping1d_specs", "ignored_ports"}
    assert json.loads((tmp_path / "ignored_port_owners" / "settings-1.json").read_text())["owners"] == {
        "/dev/ttyACM1": "ardupilot-manager"
    }


def test_the_owners_are_loaded_again(tmp_path: Path) -> None:
    owners = PydanticManager("ignored_port_owners", IgnoredPortOwnersV1, tmp_path)
    owners.settings.owners = {"/dev/ttyACM1": "ardupilot-manager"}
    owners.save()

    assert PydanticManager("ignored_port_owners", IgnoredPortOwnersV1, tmp_path).settings.owners == {
        "/dev/ttyACM1": "ardupilot-manager"
    }


def test_a_port_without_owner_keeps_the_saved_owner_and_a_missing_port_is_not_in_the_result() -> None:
    saved = {"/dev/a": "ardupilot-manager", "/dev/b": "other-service"}
    sent = [IgnoredPort(path="/dev/a"), IgnoredPort(path="/dev/a"), IgnoredPort(path="/dev/c")]

    assert with_saved_owners(sent, saved, {"/dev/a", "/dev/b"}) == {"/dev/a": "ardupilot-manager", "/dev/c": None}
    assert with_saved_owners([IgnoredPort(path="/dev/a", owner="another")], saved, {"/dev/a"}) == {"/dev/a": "another"}


def test_a_stale_owner_of_a_port_that_is_not_saved_any_more_is_not_used() -> None:
    assert with_saved_owners([IgnoredPort(path="/dev/a")], {"/dev/a": "ardupilot-manager"}, set()) == {"/dev/a": None}


def test_a_plain_path_is_a_port_without_owner() -> None:
    assert IgnoredPort.model_validate("/dev/ttyUSB0") == IgnoredPort(path="/dev/ttyUSB0")
