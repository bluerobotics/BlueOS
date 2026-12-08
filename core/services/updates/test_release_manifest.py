# pylint: disable=unused-argument

import sys
from pathlib import Path
from typing import Any

import aiohttp
import pytest
from pytest import MonkeyPatch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import release_manifest
from release_manifest import board, manifest_url, published

MANIFEST: dict[str, Any] = {
    "releases": [
        {
            "board": "pi5",
            "version": "1.4.0",
            "channel": "stable",
            "revision": "aaa1111",
            "toplevel": "/nix/store/alpha",
            "published": "2026-01-02T00:00:00Z",
        },
        {
            "board": "pi5",
            "version": "1.5.0",
            "channel": "beta",
            "revision": "bbb2222",
            "toplevel": "/nix/store/beta",
            "published": "2026-03-04T00:00:00Z",
        },
        {
            "board": "pi4",
            "version": "9.9.9",
            "toplevel": "/nix/store/other-board",
        },
    ]
}


class FakeResponse:
    def __init__(self, status: int, document: object) -> None:
        self.status = status
        self._document = document

    async def json(self, *args: Any, **kwargs: Any) -> object:
        return self._document

    async def __aenter__(self) -> "FakeResponse":
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None


class FakeSession:
    def __init__(self, response: FakeResponse) -> None:
        self.response = response

    def get(self, url: str) -> FakeResponse:
        return self.response

    async def __aenter__(self) -> "FakeSession":
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None


def answer(monkeypatch: MonkeyPatch, status: int, document: object) -> None:
    session = FakeSession(FakeResponse(status, document))
    monkeypatch.setattr(aiohttp, "ClientSession", lambda *args, **kwargs: session)


@pytest.mark.asyncio
async def test_lists_only_the_releases_published_for_the_board(monkeypatch: MonkeyPatch) -> None:
    answer(monkeypatch, 200, MANIFEST)

    releases = await published("https://example.test/manifest.json", "pi5")

    assert [release.version for release in releases] == ["1.5.0", "1.4.0"]
    assert releases[0].toplevel == "/nix/store/beta"


@pytest.mark.asyncio
async def test_without_a_manifest_url_there_is_nothing_to_list() -> None:
    assert await published(None, "pi5") == []


@pytest.mark.asyncio
async def test_a_manifest_that_rejects_the_request_is_an_error(monkeypatch: MonkeyPatch) -> None:
    answer(monkeypatch, 503, {})

    with pytest.raises(ValueError, match="answered 503"):
        await published("https://example.test/manifest.json", "pi5")


@pytest.mark.asyncio
async def test_an_unreachable_manifest_is_an_error(monkeypatch: MonkeyPatch) -> None:
    def factory(*args: Any, **kwargs: Any) -> None:
        raise aiohttp.ClientConnectionError("no route to host")

    monkeypatch.setattr(aiohttp, "ClientSession", factory)

    with pytest.raises(ValueError, match="cannot reach the release manifest"):
        await published("https://example.test/manifest.json", "pi5")


@pytest.mark.asyncio
async def test_a_manifest_without_releases_is_empty_rather_than_fatal(monkeypatch: MonkeyPatch) -> None:
    answer(monkeypatch, 200, {})

    assert await published("https://example.test/manifest.json", "pi5") == []


@pytest.mark.asyncio
async def test_entries_that_are_not_releases_are_skipped(monkeypatch: MonkeyPatch) -> None:
    document = {
        "releases": [
            {"board": "pi5"},
            "not a release",
            {"board": "pi5", "version": "1.0.0", "toplevel": "/nix/store/one"},
        ]
    }
    answer(monkeypatch, 200, document)

    releases = await published("https://example.test/manifest.json", "pi5")

    assert [release.version for release in releases] == ["1.0.0"]


@pytest.mark.asyncio
async def test_releases_without_a_publication_date_sort_last(monkeypatch: MonkeyPatch) -> None:
    undated = {"board": "pi5", "version": "2.0.0", "toplevel": "/nix/store/undated"}
    answer(monkeypatch, 200, {"releases": [undated, *MANIFEST["releases"]]})

    releases = await published("https://example.test/manifest.json", "pi5")

    assert releases[-1].version == "2.0.0"


def test_the_board_and_the_manifest_come_from_the_environment(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setenv("BLUEOS_BOARD", "pi5")
    monkeypatch.setenv("BLUEOS_UPDATES_MANIFEST", "https://example.test/manifest.json")

    assert board() == "pi5"
    assert manifest_url() == "https://example.test/manifest.json"


def test_an_unset_manifest_url_reads_as_none(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.delenv("BLUEOS_UPDATES_MANIFEST", raising=False)

    assert manifest_url() is None


def test_an_unset_board_is_reported_as_unknown(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.delenv("BLUEOS_BOARD", raising=False)

    assert board() == "unknown"
