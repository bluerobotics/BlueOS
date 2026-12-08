"""Release discovery from a published manifest.

The service only lists what the manifest names; an update is always a user
action.
"""

import os
from typing import List, Optional

import aiohttp
from api_models import Release
from loguru import logger

MANIFEST_URL_ENV = "BLUEOS_UPDATES_MANIFEST"
BOARD_ENV = "BLUEOS_BOARD"
MANIFEST_TIMEOUT_SECONDS = 30.0


def board() -> str:
    return os.environ.get(BOARD_ENV, "unknown")


def manifest_url() -> Optional[str]:
    return os.environ.get(MANIFEST_URL_ENV) or None


async def published(url: Optional[str], wanted_board: str) -> List[Release]:
    """Releases published for `wanted_board`, newest first.

    Without a manifest URL there is nothing to list.
    """
    if url is None:
        return []

    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=MANIFEST_TIMEOUT_SECONDS)) as session:
            async with session.get(url) as response:
                if response.status != 200:
                    raise ValueError(f"the release manifest at {url} answered {response.status}")
                document = await response.json(content_type=None)
    except aiohttp.ClientError as error:
        raise ValueError(f"cannot reach the release manifest at {url}: {error}") from error
    except TimeoutError as error:
        raise ValueError(f"the release manifest at {url} took too long to answer") from error

    entries = document.get("releases") if isinstance(document, dict) else None
    if entries is None:
        entries = []
    if not isinstance(entries, list):
        raise ValueError("the release manifest is not valid JSON")

    releases: List[Release] = []
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("board") != wanted_board:
            continue
        try:
            releases.append(Release.model_validate(entry))
        except ValueError:
            logger.warning(f"skipping a malformed release in the manifest: {entry}")

    releases.sort(key=lambda release: (release.published is not None, release.published, release.version), reverse=True)
    return releases
