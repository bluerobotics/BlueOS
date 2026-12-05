import json
import logging

import pytest
from targets.target import Target
from targets.vnav.target import VnavTarget

# Limit from the runs on ubuntu-24.04-arm, margin and history in the README of the spike
MAX_ROUND_TRIP_US = 2_000
logger = logging.getLogger(__name__)


def test_bus_round_trip_is_fast(target: Target) -> None:
    """This measures the forwarder and the bridge on this host, not BlueOS"""
    if not isinstance(target, VnavTarget):
        pytest.skip("only the vnav target has a forwarder")
    times = target.round_trip_us()
    logger.info("bus round trip: %s", json.dumps(times))
    assert len(times) == 2, times  # one result for the I2C and one for the SPI device
    assert all(device["errors"] == 0 and device["bad"] == 0 for device in times.values()), times
    assert all(device["p99"] < MAX_ROUND_TRIP_US for device in times.values()), times
