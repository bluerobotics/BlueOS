import logging
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

import pytest
from blueos.browser import new_page
from blueos.core import BlueOS
from blueos.mavlink import COMPASS_PRIORITIES
from playwright.sync_api import Browser, Locator, Page, expect
from utils.retry import wait_until

DEV_IDS = ["COMPASS_DEV_ID", *(f"COMPASS_DEV_ID{index}" for index in range(2, 9))]
# Both the selectable and the disabled checkboxes of the mask picker
MASK_CHECKBOXES = 'input[data-testid^="compass-mask-checkbox"]'
# The vehicle setup pages wait for every parameter to load
PAGE_TIMEOUT_MS = 120_000
BACKEND_TIMEOUT_MS = 60_000
CALIBRATION_CANCEL_TIMEOUT_MS = 30_000
CALIBRATION_START_TIMEOUT_S = 30
CALIBRATION_POLL_INTERVAL_S = 1
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Compasses:
    # COMPASS_DEV_ID* parameter of each device id, the data-compass-param of its checkbox
    params: dict[int, str]
    # Device id in each priority slot, 0 for an empty slot
    priorities: list[int]

    @property
    def slots(self) -> dict[int, str]:
        return {slot: self.params[device_id] for slot, device_id in enumerate(self.priorities) if device_id}


def read_compasses(blueos: BlueOS) -> Compasses:
    priorities = [int(blueos.mavlink.parameter(name)) for name in COMPASS_PRIORITIES]
    missing = {device_id for device_id in priorities if device_id}
    params: dict[int, str] = {}
    # Builds with fewer compasses don't have every COMPASS_DEV_ID*, so stop once the priority compasses are found
    for name in DEV_IDS:
        if not missing:
            break
        try:
            device_id = int(blueos.mavlink.parameter(name))
        except TimeoutError as error:
            raise AssertionError(
                f"could not read {name} while looking for priority compasses {sorted(missing)}, found {params}"
            ) from error
        if device_id in missing:
            params[device_id] = name
            missing.remove(device_id)
    assert not missing, f"priority compasses {sorted(missing)} are not in any COMPASS_DEV_ID*, found {params}"
    logger.info("compasses %s, priorities %s", params, priorities)
    return Compasses(params, priorities)


def mask(slots: Iterable[int]) -> int:
    return sum(1 << slot for slot in set(slots))


# Vuetify puts the attributes of a v-checkbox on its input
def checkbox(dialog: Locator, param: str) -> Locator:
    return dialog.locator(f'input[data-testid="compass-mask-checkbox"][data-compass-param="{param}"]')


def disabled_checkbox_selector(param: str) -> str:
    return f'input[data-testid="compass-mask-checkbox-disabled"][data-compass-param="{param}"]'


def disabled_checkbox(dialog: Locator, param: str) -> Locator:
    return dialog.locator(disabled_checkbox_selector(param))


# Vuetify draws its ripple over the checkbox input, so the click has to go through it, once the dialog stopped moving
def set_checked(checkbox_input: Locator, checked: bool) -> None:
    handle = checkbox_input.element_handle()
    handle.wait_for_element_state("stable")
    checkbox_input.set_checked(checked, force=True)


def open_calibration(page: Page) -> Locator:
    page.goto("/vehicle/setup/configure/compass")
    panel = page.get_by_test_id("full-compass-calibration-panel")
    expect(panel, "the compass page should load").to_be_visible(timeout=PAGE_TIMEOUT_MS)
    panel.click()
    page.get_by_test_id("full-compass-calibration-button").click()
    dialog = page.get_by_test_id("full-compass-calibration-dialog")
    expect(dialog, "the onboard calibration dialog should open").to_be_visible()
    return dialog


def close_dialog(page: Page, dialog: Locator) -> None:
    # Escape only reaches a dialog when something in it has the focus
    dialog.get_by_test_id("full-compass-calibration-title").click()
    page.keyboard.press("Escape")
    expect(dialog, "the dialog should close").to_be_hidden()


def expect_coordinates(dialog: Locator) -> None:
    expect(dialog.get_by_test_id("vehicle-coordinates"), "the SITL GPS should give the coordinates").to_have_text(
        re.compile(r"-?\d"), timeout=BACKEND_TIMEOUT_MS
    )


def start_calibration(blueos: BlueOS, dialog: Locator) -> int:
    expect_coordinates(dialog)
    received = blueos.mavlink.counter("MAG_CAL_PROGRESS")
    dialog.get_by_test_id("full-compass-calibration-calibrate-button").click()
    return received


def expect_calibrating(blueos: BlueOS, received: int, expected: int) -> None:
    def calibrating() -> None:
        progress = blueos.mavlink.message("MAG_CAL_PROGRESS")
        assert progress["status"]["time"]["counter"] > received, "no MAG_CAL_PROGRESS since the click"
        cal_mask = progress["message"]["cal_mask"]
        assert cal_mask == expected, f"the vehicle calibrates {cal_mask:#b}, expected {expected:#b}"

    wait_until(
        calibrating,
        CALIBRATION_START_TIMEOUT_S,
        interval=CALIBRATION_POLL_INTERVAL_S,
        errors=(AssertionError, LookupError),
        description="compass calibration",
    )


def cancel_calibration(page: Page, dialog: Locator) -> None:
    dialog.get_by_test_id("full-compass-calibration-cancel-button").click()
    expect(dialog.get_by_test_id("full-compass-calibration-status"), "it should cancel").to_contain_text(
        "Calibration cancelled", timeout=CALIBRATION_CANCEL_TIMEOUT_MS
    )
    dialog.get_by_test_id("full-compass-calibration-ok-button").click()
    close_dialog(page, dialog)


# Release branches run these tests against their own images, whose frontend can predate the priority slot calibration
# fix. 1.4-dev already has the panel, dialog and compass-mask-checkbox test ids from its own e2e suite, but not
# data-compass-param, so it skips here. A page or dialog that does not load must still fail.
@pytest.fixture(name="priority_slot_frontend", scope="module", autouse=True)
# pylint: disable-next=unused-argument
def priority_slot_frontend_fixture(browser: Browser, blueos: BlueOS, sitl: None) -> None:
    page = new_page(browser, blueos.base_url)
    try:
        dialog = open_calibration(page)
        expect(dialog.locator(MASK_CHECKBOXES).first, "the compasses should be listed").to_be_attached()
        if dialog.locator(f"{MASK_CHECKBOXES}[data-compass-param]").count() == 0:
            pytest.skip("the frontend under test predates the compass priority slot calibration fix")
    finally:
        page.close()


@pytest.fixture(name="compasses", scope="module")
def compasses_fixture(blueos: BlueOS) -> Compasses:
    compasses = read_compasses(blueos)
    assert len(compasses.slots) >= 2, f"SITL should have at least two priority compasses: {compasses.priorities}"
    return compasses


def test_priority_compasses_are_calibrated_by_slot(page: Page, blueos: BlueOS, compasses: Compasses) -> None:
    dialog = open_calibration(page)
    expect(dialog.get_by_test_id("compass-mask-checkbox"), "every priority compass should be listed").to_have_count(
        len(compasses.slots)
    )
    for slot, param in compasses.slots.items():
        expect(checkbox(dialog, param), f"{param} should be enabled").to_be_enabled()
        expect(checkbox(dialog, param), f"{param} should start selected").to_be_checked()
        expect(checkbox(dialog, param), f"{param} should be slot {slot}").to_have_attribute(
            "data-priority-slot", str(slot)
        )

    received = start_calibration(blueos, dialog)
    expect_calibrating(blueos, received, mask(compasses.slots))
    cancel_calibration(page, dialog)


def test_compass_outside_priorities_is_disabled(page: Page, blueos: BlueOS, compasses: Compasses) -> None:
    # Emptying PRIO2 leaves a gap, the PRIO3 compass is third in the list and must keep bit 2
    emptied = 1 if len(compasses.slots) >= 3 else max(compasses.slots)
    removed = compasses.slots[emptied]
    remaining = [slot for slot in compasses.slots if slot != emptied]
    logger.info("removing %s from %s", removed, COMPASS_PRIORITIES[emptied])
    blueos.mavlink.set_parameter(COMPASS_PRIORITIES[emptied], 0)
    try:
        dialog = open_calibration(page)
        expect(checkbox(dialog, removed), f"{removed} should not be selectable").to_have_count(0)
        disabled = disabled_checkbox(dialog, removed)
        expect(disabled, f"{removed} should still be listed").to_be_visible()
        expect(disabled, f"{removed} should be disabled").to_be_disabled()
        for slot, param in compasses.slots.items():
            if slot != emptied:
                expect(checkbox(dialog, param), f"{param} should stay slot {slot}").to_have_attribute(
                    "data-priority-slot", str(slot)
                )

        # The tooltip belongs to the element around the disabled checkbox. A has= locator is matched inside the
        # filtered element, so it can't be rooted at the dialog
        dialog.get_by_test_id("compass-mask-tooltip").filter(
            has=page.locator(disabled_checkbox_selector(removed))
        ).hover()
        tooltip = page.locator(".v-tooltip__content").filter(
            has_text=re.compile("Move this compass into the top 3 priorities on the compass page to calibrate it")
        )
        expect(tooltip, "the tooltip should explain why it cannot be calibrated").to_be_visible()
        page.mouse.move(0, 0)

        received = start_calibration(blueos, dialog)
        expect_calibrating(blueos, received, mask(remaining))
        cancel_calibration(page, dialog)
    finally:
        blueos.mavlink.set_parameter(COMPASS_PRIORITIES[emptied], compasses.priorities[emptied])


def test_calibration_consistent_after_swapping_priorities_and_rebooting(
    page: Page, blueos: BlueOS, compasses: Compasses, restart_autopilot: Callable[[], None]
) -> None:
    """Checks the calibration still targets the selected compasses once a priority swap took effect at reboot

    Before the reboot, the dialog should warn that the swap is pending and keep Calibrate disabled.

    The reboot makes the COMPASS_DEV_ID* order follow the priorities, so the old DEV_ID indexed calibration passes this
    too. test_compass_outside_priorities_is_disabled is the one that tells them apart.
    """
    first, second = compasses.priorities[0], compasses.priorities[1]
    logger.info("swapping %s and %s", COMPASS_PRIORITIES[0], COMPASS_PRIORITIES[1])
    blueos.mavlink.set_parameter(COMPASS_PRIORITIES[0], second)
    try:
        blueos.mavlink.set_parameter(COMPASS_PRIORITIES[1], first)
        dialog = open_calibration(page)
        # Without the coordinates Calibrate is disabled anyway
        expect_coordinates(dialog)
        expect(dialog.get_by_test_id("compass-priority-reboot-warning"), "it should ask for a reboot").to_be_visible()
        expect(
            dialog.get_by_test_id("full-compass-calibration-calibrate-button"),
            "it should not calibrate before the reboot",
        ).to_be_disabled()
        close_dialog(page, dialog)

        restart_autopilot()
        # ArduPilot moves the COMPASS_DEV_ID* to follow the priorities at boot
        swapped = read_compasses(blueos)
        dialog = open_calibration(page)
        expect(checkbox(dialog, swapped.params[second]), "the old PRIO2 should be slot 0").to_have_attribute(
            "data-priority-slot", "0"
        )
        expect(checkbox(dialog, swapped.params[first]), "the old PRIO1 should be slot 1").to_have_attribute(
            "data-priority-slot", "1"
        )

        set_checked(checkbox(dialog, swapped.params[first]), False)
        expect(checkbox(dialog, swapped.params[first]), "the old PRIO1 should be unselected").not_to_be_checked()
        received = start_calibration(blueos, dialog)
        expect_calibrating(blueos, received, mask(slot for slot in swapped.slots if slot != 1))
        cancel_calibration(page, dialog)
    finally:
        blueos.mavlink.set_parameter(COMPASS_PRIORITIES[0], first)
        blueos.mavlink.set_parameter(COMPASS_PRIORITIES[1], second)
        restart_autopilot()
