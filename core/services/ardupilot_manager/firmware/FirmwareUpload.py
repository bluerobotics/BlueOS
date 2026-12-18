import asyncio
import os
import pathlib
import re
import shutil
import subprocess
from typing import Awaitable, Callable, Optional

import serial
from exceptions import FirmwareUploadFail, InvalidUploadTool, UploadToolNotFound
from flight_controller_detector.bootloader.px4_bootloader import BOOT_COMMAND
from loguru import logger

UPLOAD_TIMEOUT_SECONDS = 180
BOARD_REBOOT_SECONDS = 10
# Printed by the uploader once a bootloader answers, it keeps waiting for one forever otherwise
BOOTLOADER_FOUND_MARKER = "Found board"
# Rebooting into the bootloader and coming back on USB takes seconds, this leaves time to plug the board in again
BOOTLOADER_WAIT_SECONDS = 60


READ_CHUNK_SIZE = 4096
# Progress bars redraw their line with \r
LINE_DELIMITERS = re.compile(rb"[\r\n]")


class StreamReader:
    """Splits a stream in lines on both \\n and \\r, a partial line is sent after `timeout` seconds of inactivity."""

    def __init__(
        self,
        stream: asyncio.StreamReader,
        stream_name: str,
        output_callback: Optional[Callable[[str, str], Awaitable[None]]] = None,
        timeout: float = 1.0,
    ) -> None:
        self.stream = stream
        self.stream_name = stream_name
        self.output_callback = output_callback
        self.timeout = timeout
        self.buffer = b""
        self.lines: list[str] = []

    async def _send_line(self, line: bytes) -> None:
        if not line:
            return
        # The uploader's output is not always valid UTF-8
        decoded_line = line.decode(errors="replace")
        logger.debug(f"[{self.stream_name}] {decoded_line}")
        self.lines.append(decoded_line)
        if self.output_callback:
            await self.output_callback(self.stream_name, decoded_line)

    async def _flush_buffer(self) -> None:
        line, self.buffer = self.buffer, b""
        await self._send_line(line)

    async def read_all(self) -> None:
        """Read all data from the stream until it closes.

        A silent uploader is still running, the upload timeout bounds how long we wait for the end of the stream.
        """
        while True:
            try:
                chunk = await asyncio.wait_for(self.stream.read(READ_CHUNK_SIZE), timeout=self.timeout)
            except asyncio.TimeoutError:
                await self._flush_buffer()
                continue
            if not chunk:
                await self._flush_buffer()
                return
            # The last piece has no delimiter yet, it stays buffered until the rest of its line arrives
            *lines, self.buffer = LINE_DELIMITERS.split(self.buffer + chunk)
            for line in lines:
                await self._send_line(line)


class FirmwareUploader:
    def __init__(self) -> None:
        self._autopilot_port: pathlib.Path = pathlib.Path("/dev/autopilot")
        self._baudrate_bootloader: int = 115200
        self._baudrate_flightstack: int = 57600

        binary_path = shutil.which(self.binary_name())
        if binary_path is None:
            raise UploadToolNotFound("Uploader binary not found on system's PATH.")
        self._binary = pathlib.Path(binary_path)

        self.validate_binary()

    @staticmethod
    def binary_name() -> str:
        return "ardupilot_fw_uploader.py"

    def binary(self) -> pathlib.Path:
        return self._binary

    def validate_binary(self) -> None:
        try:
            subprocess.check_output([self.binary(), "--help"])
        except subprocess.CalledProcessError as error:
            raise InvalidUploadTool(f"Binary returned {error.returncode} on '--help' call: {error.output}") from error

    def set_autopilot_port(self, port: pathlib.Path) -> None:
        self._autopilot_port = port

    def set_baudrate_bootloader(self, baudrate: int) -> None:
        self._baudrate_bootloader = baudrate

    def set_baudrate_flightstack(self, baudrate: int) -> None:
        self._baudrate_flightstack = baudrate

    def boot_existing_firmware(self) -> None:
        with serial.Serial(str(self._autopilot_port), self._baudrate_bootloader) as port:
            port.write(BOOT_COMMAND)

    # pylint: disable=too-many-locals
    async def upload(
        self,
        firmware_path: pathlib.Path,
        output_callback: Optional[Callable[[str, str], Awaitable[None]]] = None,
    ) -> None:
        logger.info("Starting upload of firmware to board.")

        # No shell in between, so killing the process stops the uploader itself instead of orphaning it (dash does not
        # exec), and unbuffered output, so the uploader's messages are read as they are printed
        process = await asyncio.create_subprocess_exec(
            self.binary(),
            firmware_path,
            "--port",
            str(self._autopilot_port),
            "--baud-bootloader",
            str(self._baudrate_bootloader),
            "--baud-flightstack",
            str(self._baudrate_flightstack),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={**os.environ, "PYTHONUNBUFFERED": "1"},
        )

        board_mismatch = False
        bootloader_found: asyncio.Future[None] = asyncio.get_running_loop().create_future()

        async def handle_output(stream_name: str, line: str) -> None:
            nonlocal board_mismatch
            if output_callback:
                await output_callback(stream_name, line)
            if BOOTLOADER_FOUND_MARKER in line and not bootloader_found.done():
                bootloader_found.set_result(None)
            # The uploader keeps retrying forever after refusing a firmware built for another board
            if "Firmware not suitable for this board" in line:
                board_mismatch = True
                raise FirmwareUploadFail(line)

        stdout_reader = StreamReader(process.stdout, "stdout", handle_output) if process.stdout else None
        stderr_reader = StreamReader(process.stderr, "stderr", handle_output) if process.stderr else None

        tasks = [asyncio.ensure_future(reader.read_all()) for reader in (stdout_reader, stderr_reader) if reader]
        finished = asyncio.ensure_future(asyncio.gather(*tasks, process.wait()))
        try:
            async with asyncio.timeout(UPLOAD_TIMEOUT_SECONDS):
                done, _ = await asyncio.wait(
                    [finished, bootloader_found], timeout=BOOTLOADER_WAIT_SECONDS, return_when=asyncio.FIRST_COMPLETED
                )
                if not done:
                    raise FirmwareUploadFail(
                        f"No bootloader answered on {self._autopilot_port} within {BOOTLOADER_WAIT_SECONDS} seconds,"
                        " unplug the board and plug it in again."
                    )
                await finished

            return_code = process.returncode
            if return_code != 0:
                uploader_error = "\n".join(stderr_reader.lines) if stderr_reader else ""
                raise FirmwareUploadFail(f"Upload process returned non-zero code {return_code}: {uploader_error}")

            logger.info("Successfully uploaded firmware to board.")
        except asyncio.TimeoutError as error:
            raise FirmwareUploadFail(f"Firmware upload timed out after {UPLOAD_TIMEOUT_SECONDS} seconds.") from error
        except Exception as error:
            raise FirmwareUploadFail(f"Unable to upload firmware to board: {error}") from error
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
            for task in (*tasks, finished, bootloader_found):
                task.cancel()
            await asyncio.gather(*tasks, finished, bootloader_found, return_exceptions=True)
            if board_mismatch:
                # Nothing was flashed, but the uploader left the board in its bootloader, so ask it to boot the firmware
                try:
                    await asyncio.to_thread(self.boot_existing_firmware)
                except serial.SerialException as error:
                    logger.warning(f"Could not ask the bootloader to boot the existing firmware: {error}")
            # Give some time for the board to reboot (preventing fail reconnecting to it)
            await asyncio.sleep(BOARD_REBOOT_SECONDS)
