from __future__ import annotations

import json
from typing import Any, AsyncGenerator, Iterable, Optional
from urllib.parse import quote

import aiohttp

FILEBROWSER_URL = "http://127.0.0.1:7777/api"
FILEBROWSER_CREDENTIALS = {"username": "", "password": "", "recaptcha": ""}


class FilebrowserDownload:
    """Upstream download whose status was already checked, streaming its body on demand."""

    def __init__(self, session: aiohttp.ClientSession, response: aiohttp.ClientResponse) -> None:
        self.session = session
        self.response = response

    async def body(self) -> AsyncGenerator[bytes, None]:
        try:
            async for chunk in self.response.content.iter_chunked(64 * 1024):
                yield chunk
        finally:
            await self.close()

    async def close(self) -> None:
        """Release the upstream connection, safe to call more than once."""
        self.response.close()
        await self.session.close()


class Filebrowser:
    """Minimal filebrowser client"""

    def __init__(self) -> None:
        self.auth_token: Optional[str] = None

    async def update_filebrowser_token(self) -> None:
        """Fetch filebrowser API for an authentication token and store it."""
        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{FILEBROWSER_URL}/login",
                json=FILEBROWSER_CREDENTIALS,
                timeout=aiohttp.ClientTimeout(total=10),
            ) as response:
                if response.status >= 400:
                    detail = await response.text()
                    raise RuntimeError(f"Could not authenticate to filebrowser API: {detail}")
                self.auth_token = self._parse_token(await response.text())

    async def filebrowser_token(self) -> str:
        """Helper to get the auth token, checking before if it was set."""
        if self.auth_token is None:
            await self.update_filebrowser_token()
            if self.auth_token is None:
                raise RuntimeError("Authentication token not set.")
        return self.auth_token

    def folder_zip_relative_url(self, folder_path: str) -> str:
        """Return the URL of a zip of a folder (without auth; use X-Auth header)."""
        path = quote(folder_path.strip("/"), safe="/")
        return f"{FILEBROWSER_URL}/raw/{path}/?algo=zip"

    def files_zip_relative_url(self, file_paths: Iterable[str]) -> str:
        """Return the URL of a zip of multiple files (without auth; use X-Auth header).

        Zip entry names are relative to the files' common parent folder.
        """
        # Filebrowser splits the decoded `files` value on ',' and unescapes each name again,
        # so names are quoted once on their own (',' -> %2C) and once more as a whole.
        names = ",".join(quote(path.strip("/"), safe="/") for path in file_paths)
        return f"{FILEBROWSER_URL}/raw/?files={quote(names, safe='/,')}&algo=zip"

    async def open_folder_zip(self, folder_path: str) -> FilebrowserDownload:
        """Request a folder as a zip, raising if filebrowser rejects it."""
        return await self.open_download(self.folder_zip_relative_url(folder_path), f"folder {folder_path}")

    async def open_files_zip(self, file_paths: Iterable[str]) -> FilebrowserDownload:
        """Request multiple files, given relative to the filebrowser root, as a single zip.

        Needs at least two files: filebrowser v2.30 zips a single file into an empty archive.
        """
        paths = list(file_paths)
        return await self.open_download(self.files_zip_relative_url(paths), f"{len(paths)} files")

    async def open_download(self, url: str, description: str) -> FilebrowserDownload:
        """Send the request and check its status, so errors surface before any byte is streamed."""
        # total=None: download size is unbounded; still fail fast if filebrowser is down or stalls.
        timeout = aiohttp.ClientTimeout(total=None, sock_connect=10, sock_read=60)
        headers = {"X-Auth": await self.filebrowser_token()}
        session = aiohttp.ClientSession(timeout=timeout)
        try:
            response = await session.get(url, headers=headers)
            if response.status >= 400:
                detail = (await response.text()).strip()
                response.close()
                raise RuntimeError(f"Could not download {description}: HTTP {response.status} {detail}")
        except BaseException:
            await session.close()
            raise
        return FilebrowserDownload(session, response)

    @staticmethod
    def _parse_token(raw_token: str) -> str:
        try:
            parsed_token: Any = json.loads(raw_token)
            if isinstance(parsed_token, str):
                return parsed_token
        except json.JSONDecodeError:
            pass
        return raw_token.strip().strip('"')


filebrowser = Filebrowser()
