import logging
from collections.abc import Iterator

import pytest
from blueos.browser import EXPECT_TIMEOUT_MS, new_page
from blueos.core import BlueOS
from playwright.sync_api import Browser, Page, expect, sync_playwright
from targets.sil.target import SilTarget
from targets.target import Target

logger = logging.getLogger(__name__)


@pytest.fixture(name="target", scope="session", params=[SilTarget], ids=lambda target_class: target_class.name)
def target_fixture(request: pytest.FixtureRequest) -> Iterator[Target]:
    target = request.param()
    logger.info("setting up %s target...", target.name)
    try:
        target.up()
    except NotImplementedError:
        pytest.skip(f"{target.name} target not implemented")
    except BaseException:
        target.down()
        raise
    yield target
    target.down()


@pytest.fixture(name="blueos", scope="session")
def blueos_fixture(target: Target) -> BlueOS:
    blueos = BlueOS(target.base_url)
    blueos.wait_ready()
    return blueos


@pytest.fixture(name="browser", scope="session")
def browser_fixture() -> Iterator[Browser]:
    expect.set_options(timeout=EXPECT_TIMEOUT_MS)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        yield browser
        browser.close()


@pytest.fixture(name="page")
def page_fixture(browser: Browser, target: Target) -> Iterator[Page]:
    page = new_page(browser, target.base_url)
    yield page
    page.close()
