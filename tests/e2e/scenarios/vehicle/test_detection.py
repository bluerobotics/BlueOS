from blueos.core import BlueOS
from features.vehicle import VirtualNavigator


def test_blueos_detects_navigator(vehicle: BlueOS, simulator: VirtualNavigator) -> None:
    assert vehicle.ardupilot.board()["platform"] == simulator.platform()
    assert simulator.platform() in [board["platform"] for board in vehicle.ardupilot.available_boards()]


def test_firmware_is_ardusub(vehicle: BlueOS) -> None:
    assert vehicle.mavlink.message("HEARTBEAT")["mavtype"]["type"] == "MAV_TYPE_SUBMARINE"
    assert vehicle.ardupilot.firmware_info()["version"]
