from pathlib import Path

import pytest
import typedefs
from flight_controller_detector.linux import navigator
from flight_controller_detector.linux.navigator import NavigatorPi4, NavigatorPi5
from loguru import logger
from pydantic import ValidationError
from typedefs import Serial

BULLSEYE = {"ttyAMA0": "0xFE201000", "ttyAMA1": "0xFE201600", "ttyAMA2": "0xFE201800", "ttyAMA3": "0xFE201A00"}
BOOKWORM = {"ttyAMA3": "0xFE201600", "ttyAMA4": "0xFE201800", "ttyAMA5": "0xFE201A00"}


def patch_existing_devices(monkeypatch: pytest.MonkeyPatch, missing: tuple[str, ...] = ()) -> None:
    class FakePath(type(Path())):  # type: ignore[misc]
        def exists(self, **_kwargs: object) -> bool:
            return self.name not in missing

    # Both the Navigator check and the Serial validator look for the device nodes
    monkeypatch.setattr(navigator, "Path", FakePath)
    monkeypatch.setattr(typedefs, "Path", FakePath)


def pi4_endpoints(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, ttys: dict[str, str]) -> dict[str, str]:
    for tty, address in ttys.items():
        (tmp_path / tty).mkdir()
        (tmp_path / tty / "iomem_base").write_text(f"{address}\n")
    monkeypatch.setattr(navigator, "SYSFS_TTY", tmp_path)
    return {serial.port: serial.endpoint for serial in NavigatorPi4.model_construct().get_serials()}


@pytest.mark.parametrize(
    "ttys,expected",
    [
        (BULLSEYE, {"C": "/dev/ttyS0", "B": "/dev/ttyAMA1", "E": "/dev/ttyAMA2", "F": "/dev/ttyAMA3"}),
        (BOOKWORM, {"C": "/dev/ttyS0", "B": "/dev/ttyAMA3", "E": "/dev/ttyAMA4", "F": "/dev/ttyAMA5"}),
    ],
)
def test_navigator_pi4_serials_follow_the_uart_address(
    ttys: dict[str, str], expected: dict[str, str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    patch_existing_devices(monkeypatch)
    assert pi4_endpoints(monkeypatch, tmp_path, ttys) == expected


def test_navigator_serials_skip_a_missing_device_and_warn(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    patch_existing_devices(monkeypatch, missing=("ttyAMA4",))
    warnings: list[str] = []
    sink = logger.add(warnings.append, level="WARNING")
    try:
        ttys = {"ttyAMA3": "0xFE201600", "ttyAMA4": "0xFE201800"}  # E has no device node, F has no UART
        assert pi4_endpoints(monkeypatch, tmp_path, ttys).keys() == {"C", "B"}
        assert [serial.endpoint for serial in NavigatorPi5.model_construct().get_serials()] == [
            "/dev/ttyAMA0",
            "/dev/ttyAMA2",
            "/dev/ttyAMA3",
        ]
    finally:
        logger.remove(sink)
    assert len(warnings) == 3


def test_navigator_serials_fail_for_another_invalid_value(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_existing_devices(monkeypatch)
    with pytest.raises(ValidationError):
        NavigatorPi4.existing_serials({"A": "/dev/ttyS0"})
    assert NavigatorPi4.existing_serials({"C": "/dev/ttyS0"}) == [Serial(port="C", endpoint="/dev/ttyS0")]
