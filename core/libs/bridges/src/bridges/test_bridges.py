from unittest.mock import Mock, patch

import pytest
from bridges.bridges import Bridge


def test_stop_exited_process_does_not_kill_or_sleep() -> None:
    bridge = Bridge.__new__(Bridge)
    process = Mock()
    bridge.process = process
    process.poll.return_value = 0
    with patch("bridges.bridges.time.sleep") as sleep:
        bridge.stop()
        bridge.stop()
        del bridge
        process.kill.assert_not_called()
        sleep.assert_not_called()


def test_stop_live_process_waits_only_once() -> None:
    bridge = Bridge.__new__(Bridge)
    process = Mock()
    bridge.process = process
    process.poll.return_value = None

    def exit_process() -> None:
        process.poll.return_value = 0

    process.kill.side_effect = exit_process
    with patch("bridges.bridges.time.sleep") as sleep:
        bridge.stop()
        bridge.stop()
        del bridge
        process.kill.assert_called_once()
        sleep.assert_called_once_with(1.0)


def test_stop_reports_process_that_survives_kill() -> None:
    bridge = Bridge.__new__(Bridge)
    process = Mock()
    bridge.process = process
    process.poll.return_value = None
    try:
        with patch("bridges.bridges.time.sleep") as sleep:
            with pytest.raises(RuntimeError, match="Failed to kill bridges process"):
                bridge.stop()
            process.kill.assert_called_once()
            sleep.assert_called_once_with(1.0)
    finally:
        process.poll.return_value = 0
