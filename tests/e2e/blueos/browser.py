from playwright.sync_api import Browser, Page, ViewportSize

EXPECT_TIMEOUT_MS = 10_000
VIEWPORT = ViewportSize(width=1280, height=800)
# Must match WIZARD_VERSION in core/frontend/src/components/wizard/Wizard.vue, or the wizard blocks every page
WIZARD_VERSION = 4


def new_page(browser: Browser, base_url: str) -> Page:
    page = browser.new_page(base_url=base_url, viewport=VIEWPORT)
    # A fresh vehicle opens the setup wizard on every page load and the guided tour once
    page.route("**/bag/v1.0/get/wizard", lambda route: route.fulfill(json={"version": WIZARD_VERSION}))
    page.add_locator_handler(page.get_by_role("button", name="Skip tour"), lambda skip: skip.click())
    return page
