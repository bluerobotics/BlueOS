from pathlib import Path

import pytest
import typedefs
from flight_controller_detector.linux import navigator
from flight_controller_detector.linux.navigator import NavigatorPi4, NavigatorPi5
from loguru import logger
from pydantic import ValidationError
from typedefs import Serial

KERNEL_5_ENDPOINTS = ["/dev/ttyS0", "/dev/ttyAMA1", "/dev/ttyAMA2", "/dev/ttyAMA3"]
KERNEL_6_ENDPOINTS = ["/dev/ttyS0", "/dev/ttyAMA3", "/dev/ttyAMA4", "/dev/ttyAMA5"]


def patch_existing_devices(monkeypatch: pytest.MonkeyPatch, missing: tuple[str, ...] = ()) -> None:
    class FakePath(type(Path())):  # type: ignore[misc]
        def exists(self, **_kwargs: object) -> bool:
            return self.name not in missing

    # Both the Navigator check and the Serial validator look for the device nodes
    monkeypatch.setattr(navigator, "Path", FakePath)
    monkeypatch.setattr(typedefs, "Path", FakePath)


def pi4_endpoints() -> list[str]:
    return [serial.endpoint for serial in NavigatorPi4.model_construct().get_serials()]


@pytest.mark.parametrize(
    "release,expected_endpoints",
    [
        ("5.10.103-v7l+", KERNEL_5_ENDPOINTS),
        ("5.15.84-v8+", KERNEL_5_ENDPOINTS),
        ("6.1.21-v8+", KERNEL_6_ENDPOINTS),
        ("6.12.47+rpt-rpi-v8", KERNEL_6_ENDPOINTS),
        ("7.0.3+rpt-rpi-v8", KERNEL_6_ENDPOINTS),
    ],
)
def test_navigator_pi4_serials_follow_the_kernel(
    release: str, expected_endpoints: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    patch_existing_devices(monkeypatch)
    monkeypatch.setattr("platform.release", lambda: release)
    assert pi4_endpoints() == expected_endpoints


def test_navigator_serials_skip_a_missing_device_and_warn(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_existing_devices(monkeypatch, missing=("ttyAMA4",))
    monkeypatch.setattr("platform.release", lambda: "6.12.47+rpt-rpi-v8")
    warnings: list[str] = []
    sink = logger.add(warnings.append, level="WARNING")
    try:
        assert pi4_endpoints() == ["/dev/ttyS0", "/dev/ttyAMA3", "/dev/ttyAMA5"]
        assert [serial.endpoint for serial in NavigatorPi5.model_construct().get_serials()] == [
            "/dev/ttyAMA0",
            "/dev/ttyAMA2",
            "/dev/ttyAMA3",
        ]
    finally:
        logger.remove(sink)
    assert len(warnings) == 2


def test_navigator_serials_fail_for_another_invalid_value(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_existing_devices(monkeypatch)
    with pytest.raises(ValidationError):
        NavigatorPi4.existing_serials({"A": "/dev/ttyS0"})
    assert NavigatorPi4.existing_serials({"C": "/dev/ttyS0"}) == [Serial(port="C", endpoint="/dev/ttyS0")]
