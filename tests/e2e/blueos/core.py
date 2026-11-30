import urllib.parse
from collections.abc import Iterable
from typing import TypedDict

from blueos.http import Response, download, request
from utils.retry import wait_until


class LogSummary(TypedDict):
    # Files modified in the requested time range
    files: int
    bytes: int
    # Every file, regardless of the time range
    total_files: int
    total_bytes: int
    newest: float | None


class BlueOS:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url

    def wait_ready(self, timeout: float = 600) -> None:
        wait_until(self.version, timeout, errors=(OSError, RuntimeError), description=f"BlueOS at {self.base_url}")

    def version(self) -> dict[str, str]:
        version: dict[str, str] = request("GET", f"{self.base_url}/version-chooser/v1.0/version/current")
        return version

    def logs_summary(
        self, categories: Iterable[str], since: int | None = None, max_age: int | None = None
    ) -> dict[str, LogSummary]:
        summary: dict[str, LogSummary] = request("GET", self._logs_url("summary", categories, since, max_age))
        return summary

    def check_logs_download(
        self, categories: Iterable[str], since: int | None = None, max_age: int | None = None
    ) -> dict[str, int]:
        check: dict[str, int] = request("GET", self._logs_url("download/check", categories, since, max_age))
        return check

    def download_logs(
        self, categories: Iterable[str], since: int | None = None, max_age: int | None = None
    ) -> Response:
        return download(self._logs_url("download", categories, since, max_age))

    def _logs_url(self, endpoint: str, categories: Iterable[str], since: int | None, max_age: int | None) -> str:
        query = {"categories": ",".join(categories), "since": since, "max_age": max_age}
        parameters = urllib.parse.urlencode({name: value for name, value in query.items() if value is not None})
        return f"{self.base_url}/commander/v1.0/logs/{endpoint}?{parameters}"
