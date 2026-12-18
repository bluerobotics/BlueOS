import asyncio
import json
import shutil
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import AsyncGenerator, BinaryIO, Iterator, Optional

from autopilot_manager import AutoPilotManager
from exceptions import InvalidFirmwareFile, NoDefaultFirmwareAvailable
from fastapi import HTTPException, UploadFile, status
from fastapi.responses import StreamingResponse
from firmware.install_job import (
    FirmwareInstallJob,
    FirmwareInstallJobManager,
    InstallJobLocked,
    OutputCallback,
)
from flight_controller_detector.board_identity import (
    find_detected_board,
    is_same_hardware,
)
from typedefs import FlightController, FlightControllerFlags, Parameters

autopilot = AutoPilotManager()
install_jobs = FirmwareInstallJobManager()


async def target_board(board_name: Optional[str], board_id: Optional[int] = None) -> FlightController:
    """Returns the board that should be used to perform operations on.

    Most of the API routes that have operations related to board management will give the option to perform those
    operations on the running board or on some of the connected boards. This function abstract this logic that is
    common on all the routes.

    If both `board_name` and `board_id` are None, it will check if there's a running board, and return it if so.
    Otherwise it returns the first connected board, bootloaders included, matching the ArduPilot board id and whose
    platform (case-insensitive) or name matches `board_name`. The board is usually about to be flashed, so a board in
    its bootloader is left there, as the board list routes do: asking it to boot its application can take it off USB
    before the uploader starts.
    """
    if board_name is None and board_id is None:
        if autopilot.current_board is None:
            raise RuntimeError("No board running and no target board set.")
        return autopilot.current_board

    for board in await autopilot.available_boards(True, keep_bootloaders=True):
        if board_id is not None and board.ardupilot_board_id != board_id:
            continue
        if board_name is not None and board_name.lower() != board.platform.name.lower() and board_name != board.name:
            continue
        return board
    raise ValueError("Chosen board not available.")


async def install_target_board(board_name: Optional[str]) -> FlightController:
    try:
        return await target_board(board_name)
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error)) from error


@contextmanager
def install_job_slot() -> Iterator[None]:
    """Hold the single firmware install slot while a request is validated, mapping validation errors to HTTP codes.

    Errors not handled here end up as 500 through index_to_http_exception.
    """
    try:
        with install_jobs.reserve():
            yield
    except InstallJobLocked:
        raise HTTPException(status_code=status.HTTP_423_LOCKED, detail="Operation already in progress.") from None
    except NoDefaultFirmwareAvailable as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error)) from error
    except InvalidFirmwareFile as error:
        raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=str(error)) from error


def save_upload(source: BinaryIO, destination: Path) -> None:
    with open(destination, "wb") as buffer:
        shutil.copyfileobj(source, buffer)


def running_install_job() -> FirmwareInstallJob:
    job = install_jobs.running_job
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No firmware install running.")
    return job


def stream_install_job(job: FirmwareInstallJob) -> StreamingResponse:
    """Stream the job log as NDJSON, from its start until its final control line."""

    async def generate() -> AsyncGenerator[str, None]:
        async for stream, line in job.follow():
            yield json.dumps({"stream": stream, "data": line}) + "\n"

    return StreamingResponse(
        generate(),
        media_type="application/x-ndjson",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # Disable buffering for nginx
        },
    )


async def wait_install_job(job: FirmwareInstallJob) -> None:
    """Wait for the job to finish, raising its errors as HTTP 500 like the blocking v1 install routes always did."""
    log = [entry async for entry in job.follow()]
    if log[-1] != ("control", "done"):
        errors = [line for stream, line in log if stream == "stderr"]
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="\n".join(errors) or "Firmware install failed."
        )


async def start_install_from_url(
    url: str,
    board_name: Optional[str],
    make_default: bool,
    parameters: Optional[Parameters],
    auto_switch_board: bool,
) -> FirmwareInstallJob:
    with install_job_slot():
        board = await install_target_board(board_name)

        async def switch_board(output_callback: OutputCallback) -> None:
            current = autopilot.current_board
            if not auto_switch_board or current is None or FlightControllerFlags.is_bootloader in board.flags:
                return
            # The flashed build can rename the board it runs on (e.g. "MatekH743" -> "MatekH743-bdshot"), the
            # restart already picked it up under its new name
            if is_same_hardware(board, current):
                autopilot.set_preferred_board(current)
                return
            # In some cases user might install a firmware that implies in a board change but this is not reflected,
            # so if the board is different from the current one, we change it.
            if current.name != board.name:
                # Switch to the board as detected after the flash, which may have been renamed by the new build
                detected_boards = await autopilot.available_boards()
                target = find_detected_board(board, detected_boards) or board
                await autopilot.change_board(target)
                await output_callback("stdout", f"Switched to board {target.name}")

        return install_jobs.start(
            partial(autopilot.install_firmware_from_url, url, board, make_default, parameters),
            post_success_steps=[switch_board],
        )


async def start_install_from_file(
    binary: UploadFile, board_name: Optional[str], parameters: Optional[Parameters]
) -> FirmwareInstallJob:
    with install_job_slot():
        custom_firmware = Path.joinpath(autopilot.settings.firmware_folder, "custom_firmware")

        async def remove_custom_firmware(output_callback: OutputCallback) -> None:
            custom_firmware.unlink(missing_ok=True)
            await output_callback("stdout", "Cleaned up temporary firmware file")

        try:
            try:
                await asyncio.to_thread(save_upload, binary.file, custom_firmware)
            finally:
                binary.file.close()

            board = await install_target_board(board_name)
            autopilot.firmware_manager.validate_firmware(custom_firmware, board)
            return install_jobs.start(
                partial(autopilot.install_firmware_from_file, custom_firmware, board, parameters),
                cleanup_steps=[remove_custom_firmware],
            )
        except BaseException:
            custom_firmware.unlink(missing_ok=True)
            raise


async def start_restore_default_firmware(board_name: Optional[str]) -> FirmwareInstallJob:
    with install_job_slot():
        board = await install_target_board(board_name)
        if not autopilot.firmware_manager.is_default_firmware_available(board.platform):
            raise NoDefaultFirmwareAvailable(f"Default firmware not available for '{board.name}'.")
        return install_jobs.start(partial(autopilot.restore_default_firmware, board))
