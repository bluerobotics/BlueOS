import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator
from unittest.mock import AsyncMock, MagicMock

import appdirs
import psutil
import pyroute2
import pytest

_CABLE_GUY_DIR = str(Path(__file__).resolve().parent)
_MODULES = ("api", "api.dns", "api.manager", "api.settings", "config", "networksetup", "typedefs")


@pytest.fixture(name="ethernet")
def fixture_ethernet(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Any]:
    # The manager opens netlink sockets and the system D-Bus on import, which only exists on a vehicle.
    previous = {name: sys.modules.pop(name, None) for name in _MODULES}
    monkeypatch.syspath_prepend(_CABLE_GUY_DIR)
    monkeypatch.setattr(appdirs, "user_config_dir", lambda *args, **kwargs: str(tmp_path / "cable-guy"))
    for name in ("IW", "IPRoute", "NDB"):
        monkeypatch.setattr(pyroute2, name, MagicMock())
    sys.modules["networksetup"] = SimpleNamespace(  # type: ignore[assignment]
        AbstractNetworkHandler=object, NetworkHandlerDetector=object
    )

    from api.manager import EthernetManager  # pylint: disable=import-outside-toplevel

    manager = EthernetManager()
    manager.save = MagicMock()  # type: ignore[method-assign]
    yield manager

    for name, module in previous.items():
        sys.modules.pop(name, None)
        if module is not None:
            sys.modules[name] = module


def plugged(monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
    monkeypatch.setattr(psutil, "net_if_addrs", lambda: {name: [] for name in names})


def primary(ethernet: Any, name: str | None) -> None:
    ethernet.get_primary_interfaces = MagicMock(return_value=SimpleNamespace(ethernet=name))


def saved_names(ethernet: Any) -> list[str]:
    return [interface.name for interface in ethernet._settings.content]


def test_the_default_profile_follows_the_onboard_port(ethernet: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    plugged(monkeypatch, "end0", "usb0")
    primary(ethernet, "end0")

    ethernet._adopt_default_ethernet()

    assert saved_names(ethernet) == ["end0", "usb0"]
    end0 = ethernet.get_saved_interface_by_name("end0")
    assert any(str(address.ip) == "192.168.2.2" for address in end0.addresses)
    # save() serializes model_dump(), so the rename has to be visible there.
    assert [item["name"] for item in ethernet._settings.model_dump()["content"]] == ["end0", "usb0"]
    ethernet.save.assert_called_once()


def test_a_present_eth0_keeps_the_profile(ethernet: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    plugged(monkeypatch, "eth0", "end0", "usb0")
    primary(ethernet, "eth0")

    ethernet._adopt_default_ethernet()

    assert saved_names(ethernet) == ["eth0", "usb0"]
    ethernet.save.assert_not_called()


def test_a_port_that_already_has_a_profile_is_left_alone(ethernet: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    # Otherwise the user's own end0 configuration would be overwritten by the default profile.
    plugged(monkeypatch, "end0", "usb0")
    primary(ethernet, "end0")
    ethernet._settings.content = [
        *ethernet._settings.content,
        ethernet.get_saved_interface_by_name("eth0").model_copy(update={"name": "end0"}),
    ]

    ethernet._adopt_default_ethernet()

    assert saved_names(ethernet) == ["eth0", "usb0", "end0"]
    ethernet.save.assert_not_called()


def test_nothing_happens_without_an_ethernet_port(ethernet: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    plugged(monkeypatch, "usb0")
    primary(ethernet, None)

    ethernet._adopt_default_ethernet()

    assert saved_names(ethernet) == ["eth0", "usb0"]
    ethernet.save.assert_not_called()


def test_the_adopted_profile_is_handed_back_for_the_caller_to_apply(
    ethernet: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugged(monkeypatch, "end0", "usb0")
    primary(ethernet, "end0")

    adopted = ethernet._adopt_default_ethernet()

    assert adopted is not None
    assert adopted.name == "end0"
    # Nothing to hand back once the profile is where it belongs.
    assert ethernet._adopt_default_ethernet() is None


class _StopWatchdog(BaseException):
    pass


def stop_watchdog(monkeypatch: pytest.MonkeyPatch) -> None:
    async def sleep(_: float) -> None:
        raise _StopWatchdog

    monkeypatch.setattr(asyncio, "sleep", sleep)


@pytest.mark.asyncio
async def test_the_watchdog_applies_a_late_rename_through_the_full_path(
    ethernet: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A rename in the watchdog runs long after initialize(). Left to the mismatch loop it would be applied
    # with watchdog_call=True, which skips the NetworkManager cleanup that actually seizes the interface.
    plugged(monkeypatch, "end0", "usb0")
    primary(ethernet, "end0")
    ethernet.set_configuration = AsyncMock()  # type: ignore[method-assign]
    # Isolate the adoption: the mismatch loop would otherwise apply the same profile again.
    ethernet.config_mismatch = MagicMock(return_value=set())  # type: ignore[method-assign]
    ethernet.priorities_mismatch = MagicMock(return_value=[])  # type: ignore[method-assign]
    stop_watchdog(monkeypatch)

    with pytest.raises(_StopWatchdog):
        await ethernet.watchdog()

    assert saved_names(ethernet) == ["end0", "usb0"]
    applied = ethernet.set_configuration.await_args
    assert applied is not None
    assert applied.args[0].name == "end0"
    assert applied.kwargs.get("watchdog_call") is not True
