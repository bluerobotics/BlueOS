import asyncio
import os
import pathlib
import pty
from typing import List, Tuple

import firmware.FirmwareUpload as upload_module
import pytest
from exceptions import FirmwareUploadFail
from firmware.FirmwareUpload import FirmwareUploader, StreamReader

# Mimics ArduPilot's uploader.py: no explicit flush and, after refusing a firmware for another board, retries forever
MISMATCHED_BOARD_UPLOADER = """
with open(os.path.join(os.path.dirname(__file__), "uploader.pid"), "w", encoding="utf-8") as pid_file:
    pid_file.write(str(os.getpid()))
print("WARNING: Firmware not suitable for this board (board_type=9 (fmuv3) board_id=1013 (None))")
while True:
    time.sleep(1)
"""

FAILING_UPLOADER = """
sys.exit("ERROR: Program CRC failed")
"""

# Longer than the 1 s partial-line flush, so the readers time out before the mismatch is printed
SILENT_THEN_MISMATCHED_UPLOADER = """
time.sleep(1.5)
print("WARNING: Firmware not suitable for this board (board_type=9 (fmuv3) board_id=1013 (None))")
while True:
    time.sleep(1)
"""

LOST_BOOTLOADER_UPLOADER = """
with open(os.path.join(os.path.dirname(__file__), "uploader.pid"), "w", encoding="utf-8") as pid_file:
    pid_file.write(str(os.getpid()))
print("Loaded firmware for 8c,0, size: 1234 bytes, waiting for the bootloader...")
while True:
    time.sleep(1)
"""

# Flashing takes longer than the bootloader wait once the bootloader answered
SLOW_FLASH_UPLOADER = """
print("Found board 8c,0 bootloader rev 5 on /dev/ttyACM0")
time.sleep(1)
print("Program complete")
"""

NON_UTF8_UPLOADER = """
sys.stdout.buffer.write(b"Erase  \\xff\\xfe done\\n")
print("Upload complete")
"""


def install_fake_uploader(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, body: str) -> None:
    uploader_path = tmp_path / FirmwareUploader.binary_name()
    header = '#!/usr/bin/env python3\nimport os\nimport sys\nimport time\n\nif "--help" in sys.argv:\n    sys.exit(0)\n'
    uploader_path.write_text(header + body, encoding="utf-8")
    uploader_path.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setattr(upload_module, "BOARD_REBOOT_SECONDS", 0)


@pytest.mark.timeout(30)
def test_upload_fails_fast_on_board_id_mismatch(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_uploader(tmp_path, monkeypatch, MISMATCHED_BOARD_UPLOADER)
    bootloader, autopilot_port = pty.openpty()
    uploader = FirmwareUploader()
    uploader.set_autopilot_port(pathlib.Path(os.ttyname(autopilot_port)))

    with pytest.raises(FirmwareUploadFail, match="Firmware not suitable for this board"):
        asyncio.run(uploader.upload(tmp_path / "custom.apj"))

    uploader_pid = int((tmp_path / "uploader.pid").read_text(encoding="utf-8"))
    assert not pathlib.Path(f"/proc/{uploader_pid}").exists(), "uploader process was left running"
    os.set_blocking(bootloader, False)
    boot_command = os.read(bootloader, 16)
    os.close(bootloader)
    os.close(autopilot_port)
    assert boot_command == b"\x30\x20", "bootloader was not asked to boot the existing firmware"


@pytest.mark.timeout(30)
def test_upload_reports_uploader_failure(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_uploader(tmp_path, monkeypatch, FAILING_UPLOADER)

    with pytest.raises(FirmwareUploadFail, match="non-zero code 1.*Program CRC failed"):
        asyncio.run(FirmwareUploader().upload(tmp_path / "custom.apj"))


@pytest.mark.timeout(30)
def test_upload_detects_mismatch_after_silence(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_uploader(tmp_path, monkeypatch, SILENT_THEN_MISMATCHED_UPLOADER)
    bootloader, autopilot_port = pty.openpty()
    uploader = FirmwareUploader()
    uploader.set_autopilot_port(pathlib.Path(os.ttyname(autopilot_port)))

    try:
        with pytest.raises(FirmwareUploadFail, match="Firmware not suitable for this board"):
            asyncio.run(uploader.upload(tmp_path / "custom.apj"))
    finally:
        os.close(bootloader)
        os.close(autopilot_port)


@pytest.mark.timeout(30)
def test_upload_fails_when_no_bootloader_answers(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_uploader(tmp_path, monkeypatch, LOST_BOOTLOADER_UPLOADER)
    monkeypatch.setattr(upload_module, "BOOTLOADER_WAIT_SECONDS", 0.5)

    with pytest.raises(FirmwareUploadFail, match="No bootloader answered"):
        asyncio.run(FirmwareUploader().upload(tmp_path / "custom.apj"))

    uploader_pid = int((tmp_path / "uploader.pid").read_text(encoding="utf-8"))
    assert not pathlib.Path(f"/proc/{uploader_pid}").exists(), "uploader process was left running"


@pytest.mark.timeout(30)
def test_bootloader_wait_ends_once_the_bootloader_answers(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_uploader(tmp_path, monkeypatch, SLOW_FLASH_UPLOADER)
    monkeypatch.setattr(upload_module, "BOOTLOADER_WAIT_SECONDS", 0.5)
    output: List[Tuple[str, str]] = []

    async def collect(stream: str, line: str) -> None:
        output.append((stream, line))

    asyncio.run(FirmwareUploader().upload(tmp_path / "custom.apj", collect))
    assert output[-1] == ("stdout", "Program complete")


@pytest.mark.timeout(30)
def test_upload_survives_non_utf8_output(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_uploader(tmp_path, monkeypatch, NON_UTF8_UPLOADER)
    output: List[Tuple[str, str]] = []

    async def collect(stream: str, line: str) -> None:
        output.append((stream, line))

    asyncio.run(FirmwareUploader().upload(tmp_path / "custom.apj", collect))
    assert output == [("stdout", "Erase  \ufffd\ufffd done"), ("stdout", "Upload complete")]


@pytest.mark.asyncio
async def test_stream_reader_splits_chunks_on_cr_and_lf() -> None:
    stream = asyncio.StreamReader()
    reader = StreamReader(stream, "stdout")
    task = asyncio.ensure_future(reader.read_all())
    stream.feed_data(b"Erase \r[==  ] 50%\r[====] 100%\r\nProg")
    while len(reader.lines) < 3:
        await asyncio.sleep(0)
    stream.feed_data(b"ram done\n\nVerify")
    stream.feed_eof()
    await task
    assert reader.lines == ["Erase ", "[==  ] 50%", "[====] 100%", "Program done", "Verify"]


@pytest.mark.asyncio
async def test_stream_reader_sends_partial_line_when_silent() -> None:
    stream = asyncio.StreamReader()
    stream.feed_data(b"Erase \xe2\x9c")
    reader = StreamReader(stream, "stdout", timeout=0.05)
    task = asyncio.ensure_future(reader.read_all())
    await asyncio.sleep(0.2)
    assert reader.lines == ["Erase \ufffd"]

    stream.feed_data(b"done\r")
    stream.feed_eof()
    await task
    assert reader.lines == ["Erase \ufffd", "done"]
