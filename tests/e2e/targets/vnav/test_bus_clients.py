import pytest
from targets.target import Target
from targets.vnav.target import VnavTarget


@pytest.mark.parametrize("bits", [64, 32])
def test_bus_ioctls_work_for_clients_of_each_width(target: Target, bits: int) -> None:
    """This tests the forwarder on this host, not BlueOS"""
    if not isinstance(target, VnavTarget):
        pytest.skip("only the vnav target has a forwarder")
    try:
        target.check_bus_ioctls(bits)
    except NotImplementedError as error:
        pytest.skip(str(error))
