import asyncio
import socket
import sys
import threading
from pathlib import Path
from typing import cast
from unittest.mock import AsyncMock, Mock, patch

import pytest
from bridges.bridges import Bridge as ProductionBridge

# Other services also import settings and typedefs by their bare names.
_local_names = ("settings", "typedefs")
_saved_modules = {name: sys.modules.pop(name, None) for name in _local_names}
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from pingdriver import BridgeConfig, PingDriver
    from pingmanager import PingManager
    from pingutils import PingDeviceDescriptor, PingType
    from portwatcher import PortWatcher
    from serial.tools.list_ports_linux import SysFS
finally:
    sys.path.pop(0)
    for name, module in _saved_modules.items():
        if module is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = module


def descriptor(module_name: str, kind: PingType = PingType.PING1D) -> PingDeviceDescriptor:
    return PingDeviceDescriptor(kind, 1, 1, 1, 1, 1, 1, None, module_name)


class FailedDriver:
    def __init__(self, ping: PingDeviceDescriptor, port: int) -> None:
        self.ping = ping
        self.port = port
        self.finished = asyncio.Event()

    async def start(self) -> None:
        self.finished.set()
        raise RuntimeError("controlled startup failure")

    def stop(self) -> None:
        pass


@pytest.mark.asyncio
@pytest.mark.parametrize("kind,base", [(PingType.PING1D, 9090), (PingType.PING360, 9092)])
async def test_failed_session_releases_port(kind: PingType, base: int) -> None:
    manager = PingManager()
    with patch("pingmanager.Ping360Driver", FailedDriver), patch("pingmanager.Ping1DDriver", FailedDriver), patch(
        "pingmanager.udp_port_is_in_use", return_value=False
    ):
        ports = []
        for index in range(10):
            ping = descriptor(str(index), kind)
            await manager.launch_driver_instance(ping)
            driver = cast(FailedDriver, manager.drivers[ping])
            await driver.finished.wait()
            ports.append(driver.port)
            await manager.stop_driver_at_port(str(index))
        assert ports == [base] * 10
        assert not manager.connecting_ports


@pytest.mark.asyncio
async def test_active_reservation_and_occupied_socket_are_skipped() -> None:

    manager = PingManager()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as occupied:
        occupied.bind(("127.0.0.1", 0))
        manager.ping1d_base_port = occupied.getsockname()[1]
        with patch("pingmanager.Ping1DDriver", FailedDriver):
            first, second = descriptor("first"), descriptor("second")
            await manager.launch_driver_instance(first)
            await manager.launch_driver_instance(second)
            assert manager.drivers[first].port != manager.ping1d_base_port
            assert manager.drivers[second].port != manager.drivers[first].port
            second_port = manager.drivers[second].port
            await manager.stop_driver_at_port("first")
            assert second_port in manager.connecting_ports
            await manager.stop_driver_at_port("first")
            await manager.stop_driver_at_port("second")
            assert not manager.connecting_ports


@pytest.mark.asyncio
async def test_removal_waits_for_late_bridge_before_releasing_port() -> None:

    entered, release = threading.Event(), threading.Event()
    stopped = threading.Event()

    class Bridge:
        def stop(self) -> None:
            stopped.set()

    class SlowDriver(PingDriver):
        async def start(self) -> None:
            self.bridge = await self.create_bridge(cast(BridgeConfig, None))

        @staticmethod
        def open_bridge(config: BridgeConfig) -> ProductionBridge:
            entered.set()
            assert release.wait(5)
            return cast(ProductionBridge, Bridge())

    manager = PingManager()
    with patch("pingmanager.Ping1DDriver", SlowDriver), patch("pingmanager.udp_port_is_in_use", return_value=False):
        ping = descriptor("slow")
        await manager.launch_driver_instance(ping)
        assert await asyncio.to_thread(entered.wait, 2)
        removing = asyncio.create_task(manager.stop_driver_at_port("slow"))
        try:
            # The cancellation request is an observable ordering boundary.
            driver = manager.drivers[ping]
            for _ in range(100):
                if manager.tasks[driver].cancelling():
                    break
                await asyncio.sleep(0)
            assert manager.tasks[driver].cancelling()
            assert not removing.done()
            assert 9090 in manager.connecting_ports
            with patch("pingmanager.Ping1DDriver", FailedDriver):
                other = descriptor("other")
                await manager.launch_driver_instance(other)
                assert manager.drivers[other].port == 9089
            release.set()
            await asyncio.wait_for(removing, 3)
            assert stopped.is_set()
            assert 9090 not in manager.connecting_ports
            assert 9089 in manager.connecting_ports
            await manager.stop_driver_at_port("other")
            assert not manager.connecting_ports
        finally:
            release.set()
            await asyncio.gather(removing, return_exceptions=True)


class FlakyDriver(FailedDriver):
    def __init__(self, ping: PingDeviceDescriptor, port: int) -> None:
        super().__init__(ping, port)
        self.stop_calls = 0

    def stop(self) -> None:
        self.stop_calls += 1
        if self.stop_calls == 1:
            raise RuntimeError("transient stop failure")


@pytest.mark.asyncio
async def test_stop_failure_retains_reservation_until_retry_succeeds() -> None:
    manager = PingManager()
    with patch("pingmanager.Ping1DDriver", FlakyDriver), patch("pingmanager.udp_port_is_in_use", return_value=False):
        ping = descriptor("flaky")
        await manager.launch_driver_instance(ping)
        driver = cast(FlakyDriver, manager.drivers[ping])
        await driver.finished.wait()
        port = driver.port
        with pytest.raises(RuntimeError, match="transient stop failure"):
            await manager.stop_driver_at_port("flaky")
        assert port in manager.connecting_ports
        assert ping in manager.drivers
        await manager.stop_driver_at_port("flaky")
        assert driver.stop_calls == 2
        assert port not in manager.connecting_ports
        assert ping not in manager.drivers


@pytest.mark.asyncio
async def test_portwatcher_replug_after_failed_stop_starts_new_driver() -> None:
    manager = PingManager()
    port = Mock(spec=SysFS, device="/dev/ttyUSB0", device_path="/sys/test-sonar", subsystem="usb", hwid="test")
    port.name = "ttyUSB0"
    ping = descriptor("replug")
    ping.port = port
    ping.ethernet_discovery_info = None
    first = FlakyDriver(ping, 9090)
    replacement = FailedDriver(ping, 9089)
    observed = []
    sleep = asyncio.sleep
    cycles = 0

    async def probe(_port: SysFS) -> PingDeviceDescriptor:
        await manager.launch_driver_instance(ping)
        driver = cast(FailedDriver, manager.drivers[ping])
        await driver.finished.wait()
        observed.append(driver)
        return ping

    async def next_cycle(delay: float) -> None:
        nonlocal cycles
        if delay == 1:
            cycles += 1
            if cycles == 3:
                raise asyncio.CancelledError
        await sleep(0)

    watcher = PortWatcher(probe, AsyncMock())
    watcher.set_port_post_callback(manager.stop_driver_at_port)
    with patch("pingmanager.Ping1DDriver", side_effect=[first, replacement]) as factory, patch(
        "pingmanager.udp_port_is_in_use", return_value=False
    ), patch("portwatcher.serial.tools.list_ports.comports", side_effect=[[port], [], [port]]), patch(
        "portwatcher.find_ping360_ethernet", new_callable=AsyncMock, return_value=[]
    ), patch(
        "portwatcher.asyncio.sleep", side_effect=next_cycle
    ):
        try:
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(watcher.start_watching(), 3)
            assert observed == [first, replacement]
            assert [item.args[1] for item in factory.call_args_list] == [9090, 9089]
            assert first.stop_calls == 1
            assert cast(FailedDriver, manager.drivers[ping]) is replacement
            assert manager.connecting_ports == {9090, 9089}
            await manager.stop_driver_at_port(port)
            assert manager.connecting_ports == {9090}
        finally:
            # A failed stop must retain its reservation; clean up the fixture explicitly.
            for task in manager.tasks.values():
                task.cancel()
            await asyncio.gather(*manager.tasks.values(), return_exceptions=True)
            first.stop()
