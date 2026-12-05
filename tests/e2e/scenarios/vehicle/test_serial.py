import threading
from collections.abc import Iterator
from datetime import datetime, timezone

import pytest
from blueos.ardupilot import Serial
from blueos.core import BlueOS
from features.vehicle import SerialPeer, VirtualNavigator
from utils.retry import wait_until

# The firmware has the GPS on SERIAL3, which ardupilot_manager passes as -B
GPS_PORT = "B"
LATITUDE, LONGITUDE = 48.8566, 2.3522
# The firmware of the stable 4.5.3 names the parameter GPS_TYPE, the newer ones GPS1_TYPE
GPS_TYPE_NMEA = 5
GPS_TYPE_PARAMETERS = ("GPS_TYPE", "GPS1_TYPE")


def checksum(sentence: str) -> str:
    value = 0
    for character in sentence:
        value ^= ord(character)
    return f"${sentence}*{value:02X}\r\n"


def nmea_fix() -> bytes:
    """GGA, RMC and VTG of a vehicle at rest, the three sentences the NMEA driver needs for a fix"""
    # The firmware sets the host clock from the GPS time, so the time must be the real one
    now = datetime.now(timezone.utc)
    time, date = now.strftime("%H%M%S.00"), now.strftime("%d%m%y")
    lat_degrees, lon_degrees = int(LATITUDE), int(LONGITUDE)
    lat = f"{lat_degrees:02d}{(LATITUDE - lat_degrees) * 60:07.4f},N"
    lon = f"{lon_degrees:03d}{(LONGITUDE - lon_degrees) * 60:07.4f},E"
    sentences = [
        f"GPGGA,{time},{lat},{lon},1,12,0.9,35.0,M,0.0,M,,",
        f"GPRMC,{time},A,{lat},{lon},0.0,0.0,{date},,,A",
        "GPVTG,0.0,T,,M,0.0,N,0.0,K,A",
    ]
    return "".join(checksum(sentence) for sentence in sentences).encode()


def gps_type_parameter(vehicle: BlueOS) -> tuple[str, float]:
    """The name this firmware gives the GPS type parameter, and its value"""
    for name in GPS_TYPE_PARAMETERS:
        try:
            return name, vehicle.mavlink.param(name, timeout=3)
        except TimeoutError:
            continue
    raise AssertionError(f"the firmware has none of {GPS_TYPE_PARAMETERS}")


@pytest.fixture(name="gps_port")
def gps_port_fixture(vehicle: BlueOS, simulator: VirtualNavigator) -> Iterator[SerialPeer]:
    """A serial port for the GPS, which ardupilot_manager configures like a user does, and a GPS driver on it"""
    original = vehicle.ardupilot.serials()
    name, original_type = gps_type_parameter(vehicle)
    with simulator.serial_peer() as peer:
        serials = [Serial(port=entry["port"], endpoint=peer.path if entry["port"] == GPS_PORT else entry["endpoint"])
                   for entry in original]  # fmt: skip
        try:
            vehicle.ardupilot.set_serials(serials)
            vehicle.mavlink.set_param(name, GPS_TYPE_NMEA)
            vehicle.restart_firmware()
            yield peer
        finally:
            vehicle.ardupilot.set_serials(original)
            vehicle.mavlink.set_param(name, original_type)
            vehicle.restart_firmware()


def test_gps_on_a_serial_port_gives_a_fix(vehicle: BlueOS, gps_port: SerialPeer) -> None:
    stop = threading.Event()

    def stream() -> None:
        while not stop.wait(0.2):
            gps_port.write(nmea_fix())

    sender = threading.Thread(target=stream, daemon=True)
    sender.start()

    def fix() -> None:
        gps = vehicle.mavlink.message("GPS_RAW_INT")
        assert gps["fix_type"]["type"] in ("GPS_FIX_TYPE_3D_FIX", "GPS_FIX_TYPE_2D_FIX"), gps
        assert abs(gps["lat"] * 1e-7 - LATITUDE) < 1e-4 and abs(gps["lon"] * 1e-7 - LONGITUDE) < 1e-4, gps

    try:
        wait_until(fix, 90, interval=1, errors=(AssertionError, RuntimeError), description="the GPS fix")
    finally:
        stop.set()
        sender.join()
