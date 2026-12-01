import asyncio
import sys
from pathlib import Path
from typing import List, Tuple
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from filebrowser.filebrowser import FILEBROWSER_URL, Filebrowser


def test_folder_zip_relative_url() -> None:
    url = Filebrowser().folder_zip_relative_url("system_root/var/logs/blueos/")

    assert url == f"{FILEBROWSER_URL}/raw/system_root/var/logs/blueos/?algo=zip"


def test_files_zip_relative_url_survives_filebrowser_decoding() -> None:
    paths = ["ardupilot_logs/logs/a,b.tlog", "/system_root/var/logs/blueos/x+y %.log"]

    url = urlsplit(Filebrowser().files_zip_relative_url(paths))

    assert url.path == "/api/raw/"
    query = parse_qs(url.query)
    assert query["algo"] == ["zip"]
    # Same decoding as filebrowser: query string decode, split on ',', then unescape each name
    names = [unquote(name) for name in query["files"][0].split(",")]
    assert names == ["ardupilot_logs/logs/a,b.tlog", "system_root/var/logs/blueos/x+y %.log"]


async def download_from(status: int, body: bytes) -> Tuple[bytes, List[str], bool]:
    auth_headers: List[str] = []

    async def handler(request: web.Request) -> web.Response:
        auth_headers.append(request.headers["X-Auth"])
        return web.Response(status=status, body=body)

    app = web.Application()
    app.router.add_get("/api/raw/", handler)
    async with TestServer(app) as server:
        client = Filebrowser()
        client.auth_token = "token"
        download = await client.open_download(str(server.make_url("/api/raw/?algo=zip")), "2 files")
        content = b"".join([chunk async for chunk in download.body()])
        return content, auth_headers, download.session.closed


def test_open_download_streams_the_body_and_closes_the_session() -> None:
    content, auth_headers, closed = asyncio.run(download_from(200, b"zip bytes"))

    assert content == b"zip bytes"
    assert auth_headers == ["token"]
    assert closed


def test_open_download_raises_before_streaming_on_upstream_errors() -> None:
    with pytest.raises(RuntimeError, match="Could not download 2 files: HTTP 431 too large"):
        asyncio.run(download_from(431, b"too large\n"))
