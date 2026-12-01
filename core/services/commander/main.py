#! /usr/bin/env python3
import asyncio
import json
import logging
import os
import subprocess
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, AsyncGenerator, Awaitable, List, Optional
from urllib.parse import quote

import appdirs
import uvicorn
from commonwealth.utils.apis import GenericErrorHandlingRoute, use_local_docs_assets
from commonwealth.utils.commands import run_command
from commonwealth.utils.general import delete_everything, delete_everything_stream
from commonwealth.utils.logs import InterceptHandler, init_logger
from commonwealth.utils.streaming import streamer
from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.responses import HTMLResponse, Response, StreamingResponse
from fastapi_versioning import VersionedFastAPI, version
from filebrowser.filebrowser import FilebrowserDownload, filebrowser
from loguru import logger
from starlette.background import BackgroundTask

from dump_host_logs import prepare_system_logs
from log_collection import (
    SYSTEM,
    TELEMETRY,
    InvalidLogCategoryError,
    LogCollector,
    LogEntry,
)

SERVICE_NAME = "commander"

log_collector = LogCollector()
LOG_FOLDER_PATH = log_collector.categories[SYSTEM].directory
MAVLINK_LOG_FOLDER_PATH = log_collector.categories[TELEMETRY].directory

# 2100-01-01T00:00:00Z, far past any plausible log modification time
MAX_LOGS_SINCE = 4102444800
MAX_LOGS_MAX_AGE = 100 * 365 * 24 * 60 * 60
# Filebrowser runs Go's net/http server with default limits, which rejects requests whose request
# line plus headers exceed http.DefaultMaxHeaderBytes (1 MiB). Keep the zip URL well below that.
MAX_FILEBROWSER_URL_LENGTH = 512 * 1024
# Stops nginx from spooling multi-GB downloads to disk when the client is slower than the source
NO_BUFFERING_HEADERS = {"X-Accel-Buffering": "no"}
FILE_CHUNK_SIZE = 64 * 1024

logging.basicConfig(handlers=[InterceptHandler()], level=0)
init_logger(SERVICE_NAME)

app = FastAPI(
    title="Commander API",
    description="Commander is a BlueOS service responsible to abstract simple commands to the frontend.",
)
app.router.route_class = GenericErrorHandlingRoute
logger.info("Starting Commander!")


class ShutdownType(str, Enum):
    """Valid shutdown types.
    For more information: https://www.kernel.org/doc/html/latest/admin-guide/sysrq.html#what-are-the-command-keys
    """

    REBOOT = "reboot"
    POWEROFF = "poweroff"


def check_what_i_am_doing(i_know_what_i_am_doing: bool = False) -> None:
    if not i_know_what_i_am_doing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Developer, you don't know what you are doing, command aborted.",
        )


def deletion_stream_response(path: Path) -> StreamingResponse:
    async def generate() -> AsyncGenerator[str, None]:
        try:
            async for info in delete_everything_stream(path):
                yield json.dumps(info)
        except Exception as error:
            logger.error(f"Error during deletion stream of {path}: {error}")
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(error)) from error

    return StreamingResponse(
        streamer(generate(), heartbeats=1.0),
        media_type="application/x-ndjson",
        headers={
            "Content-Type": "application/x-ndjson",
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # Disable buffering for nginx
        },
    )


async def refresh_filebrowser_token() -> None:
    try:
        # Fresh token every download so a cached JWT cannot expire mid-stream.
        # Fail before StreamingResponse so auth errors return 502, not a broken zip.
        await filebrowser.update_filebrowser_token()
    except Exception as error:
        logger.exception(f"Failed to authenticate with filebrowser: {error}")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to authenticate with filebrowser: {error}",
        ) from error


async def checked_download(request: Awaitable[FilebrowserDownload]) -> FilebrowserDownload:
    try:
        return await request
    except Exception as error:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(error)) from error


def zip_stream_response(download: FilebrowserDownload, filename: str) -> StreamingResponse:
    return StreamingResponse(
        download.body(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', **NO_BUFFERING_HEADERS},
        # Closes the upstream connection even if the client leaves before the body is iterated
        background=BackgroundTask(download.close),
    )


def attachment_disposition(filename: str) -> str:
    quoted = quote(filename)
    # RFC 6266: names that need escaping only fit the percent-encoded filename* form
    return f"attachment; filename*=utf-8''{quoted}" if quoted != filename else f'attachment; filename="{filename}"'


async def file_stream_response(entry: LogEntry) -> StreamingResponse:
    try:
        file = await asyncio.to_thread(lambda: entry.path.open("rb"))
    except FileNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"Log file {entry.path.name} no longer exists."
        ) from error

    # Logs still being written (.BIN while armed, tlogs) grow after Content-Length is sent, and sending more
    # than that breaks the connection, so stream exactly the collected size.
    async def body() -> AsyncGenerator[bytes, None]:
        remaining = entry.size
        while remaining > 0:
            chunk = await asyncio.to_thread(file.read, min(remaining, FILE_CHUNK_SIZE))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk

    return StreamingResponse(
        body(),
        media_type="application/octet-stream",
        headers={
            "Content-Length": str(entry.size),
            "Content-Disposition": attachment_disposition(entry.path.name),
            **NO_BUFFERING_HEADERS,
        },
        # Closes the file even if the client leaves before the body is iterated
        background=BackgroundTask(file.close),
    )


@dataclass
class LogSelection:
    categories: List[str]
    since: Optional[float]


def log_selection(
    categories: str = Query(..., description="Comma separated log categories."),
    since: Optional[float] = Query(
        None, ge=0, le=MAX_LOGS_SINCE, description="Only files modified at or after this unix time, in seconds."
    ),
    max_age: Optional[float] = Query(
        None,
        ge=0,
        le=MAX_LOGS_MAX_AGE,
        description="Only files modified in the last `max_age` seconds, according to the vehicle clock.",
    ),
) -> LogSelection:
    try:
        names = log_collector.parse_categories(categories)
    except InvalidLogCategoryError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error
    if since is not None and max_age is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Use either `since` or `max_age`, not both."
        )
    # Resolved on the vehicle clock, which also wrote the file modification times
    if max_age is not None:
        since = time.time() - max_age
    return LogSelection(names, since)


async def collect_logs(selection: LogSelection, allow_empty: bool = False) -> List[LogEntry]:
    entries = await asyncio.to_thread(log_collector.collect, selection.categories, selection.since)
    if not entries and not allow_empty:
        since = selection.since
        period = (
            f" modified since {time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime(since))}" if since is not None else ""
        )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No log files found for {', '.join(selection.categories)}{period}.",
        )
    return entries


def logs_zip_paths(entries: List[LogEntry]) -> List[str]:
    paths = [log_collector.filebrowser_path(entry.path) for entry in entries]
    if len(filebrowser.files_zip_relative_url(paths)) > MAX_FILEBROWSER_URL_LENGTH:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Too many files ({len(paths)}) for one download; choose a shorter time range or fewer log types.",
        )
    return paths


@app.post("/command/host", status_code=status.HTTP_200_OK)
@version(1, 0)
async def command_host(command: str, i_know_what_i_am_doing: bool = False) -> Any:
    check_what_i_am_doing(i_know_what_i_am_doing)
    logger.debug(f"Running command: {command}")
    output = run_command(command, False)
    logger.debug(f"Output: {output}")
    message = {
        "stdout": f"{output.stdout!r}",
        "stderr": f"{output.stderr!r}",
        "return_code": output.returncode,
    }
    return message


@app.post("/set_time", status_code=status.HTTP_200_OK)
@version(1, 0)
async def set_time(unix_time_seconds: int, i_know_what_i_am_doing: bool = False) -> Any:
    unix_time_seconds_now = int(time.time())
    if abs(unix_time_seconds_now - unix_time_seconds) < 5 * 60:
        return {
            "message": f"External time ({unix_time_seconds}) is close to internal time ({unix_time_seconds_now})"
            ", not updating."
        }

    # It's necessary to stop ntp sync before setting time
    command = f"sudo timedatectl set-ntp false; sudo date -s '@{unix_time_seconds}'; sudo timedatectl set-ntp true"
    return await command_host(command, i_know_what_i_am_doing)


# TODO: Update commander to work with openapi modules and improve modularity and code organization
@app.post("/shutdown", status_code=status.HTTP_200_OK)
@version(1, 0)
async def shutdown(shutdown_type: ShutdownType, i_know_what_i_am_doing: bool = False) -> Any:
    check_what_i_am_doing(i_know_what_i_am_doing)
    hold_time_seconds = 5
    if shutdown_type == ShutdownType.REBOOT:
        output = run_command(f"(sleep {hold_time_seconds}; sudo reboot)&")
        logger.debug(f"reboot: {output}")
    elif shutdown_type == ShutdownType.POWEROFF:
        output = run_command(f"(sleep {hold_time_seconds}; sudo shutdown --poweroff -h now)&")
        logger.debug(f"shutdown: {output}")


@app.get("/raspi_config/camera_legacy", status_code=status.HTTP_200_OK)
@version(1, 0)
async def raspi_config_camera_legacy() -> Any:
    which_output = await command_host("command -v raspi-config", True)
    if which_output["return_code"] != 0:
        return {"enabled": False, "configurable": False}
    output = await command_host("raspi-config nonint get_legacy", True)
    logger.debug(f"raspi-config get_legacy: {output}")
    if output["return_code"] != 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Failed to get legacy mode: {output}",
        )
    stdout_result = (
        bytes(output["stdout"], encoding="raw_unicode_escape").decode("unicode_escape").replace("'", "").strip()
    )
    return {"enabled": stdout_result == "0", "configurable": True}


@app.post("/raspi_config/camera_legacy", status_code=status.HTTP_200_OK)
@version(1, 0)
async def raspi_config_camera_legacy_set(enable: bool = True) -> Any:
    argument = "0" if enable else "1"
    output = await command_host(f"sudo raspi-config nonint do_legacy {argument}", True)
    logger.debug(f"raspi-config do_legacy: {output}")
    if output["return_code"] != 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Failed to set legacy mode: {output}",
        )

    return output


@app.get("/raspi/vcgencmd", status_code=status.HTTP_200_OK)
@version(1, 0)
async def vcgencmd(i_know_what_i_am_doing: bool = False) -> Any:
    check_what_i_am_doing(i_know_what_i_am_doing)
    output_vl085_firmware_version = await command_host("sudo vcgencmd otp_dump", True)
    logger.debug(f"VL085 firmware version command: {output_vl085_firmware_version}")
    output_bootloader_version = await command_host("sudo vcgencmd bootloader_version", True)
    logger.debug(f"Bootloader version command output: {output_bootloader_version}")
    output_raspberry_firmware_version = await command_host("sudo vcgencmd version", True)
    logger.debug(f"RPI firmware version command output: {output_raspberry_firmware_version}")

    return {
        "vl085": output_vl085_firmware_version,
        "bootloader": output_bootloader_version,
        "firmware": output_raspberry_firmware_version,
    }


@app.get("/raspi/eeprom_update", status_code=status.HTTP_200_OK)
@version(1, 0)
async def eeprom_update(i_know_what_i_am_doing: bool = False) -> Any:
    check_what_i_am_doing(i_know_what_i_am_doing)
    return await command_host("sudo rpi-eeprom-update", True)


@app.post("/raspi/eeprom_update", status_code=status.HTTP_200_OK)
@version(1, 0)
async def do_eeprom_update(i_know_what_i_am_doing: bool = False) -> Any:
    check_what_i_am_doing(i_know_what_i_am_doing)
    return await command_host("sudo rpi-eeprom-update -a -d", True)


@app.post("/settings/reset", status_code=status.HTTP_200_OK)
@version(1, 0)
async def reset_settings(i_know_what_i_am_doing: bool = False) -> Any:
    check_what_i_am_doing(i_know_what_i_am_doing)
    # Be sure to not delete bootstrap to avoid going back to factory image
    # .ssh holds the keypair used to run host commands; wiping it forces the
    # sshpass fallback, which fails whenever the default password was changed
    ignore = [
        Path("/root/.config/.ssh"),
        Path("/root/.config/ardupilot-manager"),
        Path("/root/.config/bag-of-holding"),
        Path("/root/.config/bootstrap"),
        Path("/root/.config/kraken"),
    ]
    delete_everything(Path(appdirs.user_config_dir()), ignore=ignore)


@app.post("/services/remove_log", status_code=status.HTTP_200_OK)
@version(1, 0)
async def remove_log_services(i_know_what_i_am_doing: bool = False) -> Any:
    check_what_i_am_doing(i_know_what_i_am_doing)
    delete_everything(LOG_FOLDER_PATH)


@app.post("/services/remove_log_stream", status_code=status.HTTP_200_OK)
@version(1, 0)
async def remove_log_services_stream(i_know_what_i_am_doing: bool = False) -> StreamingResponse:
    """Stream the deletion of log files, providing real-time updates about each file being deleted."""
    check_what_i_am_doing(i_know_what_i_am_doing)
    return deletion_stream_response(LOG_FOLDER_PATH)


@app.post("/services/remove_mavlink_log", status_code=status.HTTP_200_OK)
@version(1, 0)
async def remove_mavlink_log_services(i_know_what_i_am_doing: bool = False) -> Any:
    check_what_i_am_doing(i_know_what_i_am_doing)
    delete_everything(MAVLINK_LOG_FOLDER_PATH)


@app.post("/services/remove_mavlink_log_stream", status_code=status.HTTP_200_OK)
@version(1, 0)
async def remove_mavlink_log_services_stream(i_know_what_i_am_doing: bool = False) -> StreamingResponse:
    """Stream the deletion of MAVLink log files, providing real-time updates about each file being deleted."""
    check_what_i_am_doing(i_know_what_i_am_doing)
    return deletion_stream_response(MAVLINK_LOG_FOLDER_PATH)


@app.get("/services/check_log_folder_size", status_code=status.HTTP_200_OK)
@version(1, 0)
async def check_log_folder_size() -> Any:
    log_path = LOG_FOLDER_PATH
    # Return the total size in bytes
    return sum(file.stat().st_size for file in log_path.glob("**/*") if file.is_file())


@app.get("/services/download_system_logs", status_code=status.HTTP_200_OK)
@version(1, 0)
async def download_system_logs() -> StreamingResponse:
    """Dump host diagnostics, then stream filebrowser's on-the-fly zip of system_logs."""
    try:
        await prepare_system_logs()
    except Exception as error:
        logger.exception(f"Failed to prepare system logs diagnostics: {error}")

    await refresh_filebrowser_token()
    download = await checked_download(filebrowser.open_folder_zip(log_collector.filebrowser_path(LOG_FOLDER_PATH)))
    return zip_stream_response(download, time.strftime("blueos-system-logs-%Y%m%d-%H%M%S.zip", time.gmtime()))


@app.get("/logs/summary", status_code=status.HTTP_200_OK)
@version(1, 0)
async def logs_summary(selection: LogSelection = Depends(log_selection)) -> Any:
    """Count the log files of each category, in the requested time range and in total."""
    return await asyncio.to_thread(log_collector.summarize, selection.categories, selection.since)


@app.get("/logs/download/check", status_code=status.HTTP_200_OK)
@version(1, 0)
async def check_logs_download(selection: LogSelection = Depends(log_selection)) -> Any:
    """Fail like /logs/download would, without preparing diagnostics or streaming anything."""
    # Host diagnostics are only generated by the download itself, so system logs are never empty
    entries = await collect_logs(selection, allow_empty=SYSTEM in selection.categories)
    if len(entries) > 1:
        logs_zip_paths(entries)
    return {"files": len(entries), "bytes": sum(entry.size for entry in entries)}


@app.get("/logs/download", status_code=status.HTTP_200_OK)
@version(1, 0)
async def download_logs(selection: LogSelection = Depends(log_selection)) -> Response:
    """Stream a single zip with the log files of each requested category.

    When exactly one file matches, it is sent as is instead of zipped.
    """
    if SYSTEM in selection.categories:
        try:
            await prepare_system_logs()
        except Exception as error:
            logger.exception(f"Failed to prepare system logs diagnostics: {error}")

    entries = await collect_logs(selection)

    # Filebrowser v2.30 names zip entries relative to the files' common prefix, which for a
    # single file is the file itself, so it writes no entry and returns an empty zip.
    if len(entries) == 1:
        return await file_stream_response(entries[0])

    # Zip entries are named relative to the selected files' common prefix, so the layout depends on
    # the selection: a flat list for one folder, `system_root/...` paths when system logs are included.
    # Files are zipped by name: one that log_zipper gzips and deletes meanwhile is skipped by filebrowser
    # (logged as "Failed to archive"), its .gz replacement is only included by the next download.
    paths = logs_zip_paths(entries)
    await refresh_filebrowser_token()
    download = await checked_download(filebrowser.open_files_zip(paths))
    return zip_stream_response(download, time.strftime("blueos-logs-%Y%m%d-%H%M%S.zip", time.gmtime()))


@app.get("/services/check_mavlink_log_folder_size", status_code=status.HTTP_200_OK)
@version(1, 0)
async def check_mavlink_log_folder_size() -> Any:
    log_path = MAVLINK_LOG_FOLDER_PATH
    # Return the total size in bytes
    return sum(file.stat().st_size for file in log_path.glob("**/*") if file.is_file())


@app.get("/environment_variables", status_code=status.HTTP_200_OK)
@version(1, 0)
async def environment_variables() -> Any:
    return os.environ


app = VersionedFastAPI(app, version="1.0.0", prefix_format="/v{major}.{minor}", enable_latest=True)
use_local_docs_assets(app)


@app.get("/")
async def root() -> Any:
    html_content = """
    <html>
        <head>
            <title>Commander</title>
        </head>
    </html>
    """
    return HTMLResponse(content=html_content, status_code=200)


def setup_ssh() -> None:
    # store the key in the docker .config volume
    key_path = Path("/root/.config/.ssh")
    private_key = key_path / "id_rsa"
    public_key = private_key.with_suffix(".pub")
    user = os.environ.get("SSH_USER", "pi")
    gid = int(os.environ.get("USER_GID", 1000))
    uid = int(os.environ.get("USER_UID", 1000))
    authorized_keys = Path(f"/home/{user}/.ssh/authorized_keys")

    try:
        key_path.mkdir(parents=True, exist_ok=True)
        # check if id_rsa.pub exists, creates a new one if it doesnt
        if not public_key.is_file():
            subprocess.run(["ssh-keygen", "-t", "rsa", "-f", private_key, "-q", "-N", ""], check=True)
        public_key_text = public_key.read_text("utf-8")
        # add id_rsa.pub to authorized_keys if not there already
        try:
            authorized_keys_text = authorized_keys.read_text("utf-8")
        except FileNotFoundError:
            logger.info(f"File does not exist: {authorized_keys}")
            authorized_keys_text = ""

        if public_key_text not in authorized_keys_text:
            if not authorized_keys_text.endswith("\n"):
                authorized_keys_text += "\n"
            authorized_keys_text += public_key_text
            authorized_keys.write_text(authorized_keys_text, "utf-8")

        os.chown(authorized_keys, uid, gid)
        authorized_keys.chmod(0o600)
    except Exception as error:
        logger.error(f"Error setting up ssh: {error}")
    logger.info("SSH setup done")


if __name__ == "__main__":
    setup_ssh()
    # Register ssh client and remove message from the following commands
    run_command("ls")

    # Running uvicorn with log disabled so loguru can handle it
    uvicorn.run(app, host="0.0.0.0", port=9100, log_config=None)
