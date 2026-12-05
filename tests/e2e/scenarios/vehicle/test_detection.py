from blueos.core import BlueOS


def test_blueos_detects_navigator64(vehicle: BlueOS) -> None:
    assert vehicle.ardupilot.board()["platform"] == "navigator64"
    assert "navigator64" in [board["platform"] for board in vehicle.ardupilot.available_boards()]


def test_firmware_is_ardusub(vehicle: BlueOS) -> None:
    assert vehicle.mavlink.message("HEARTBEAT")["mavtype"]["type"] == "MAV_TYPE_SUBMARINE"
    assert vehicle.ardupilot.firmware_info()["version"]
