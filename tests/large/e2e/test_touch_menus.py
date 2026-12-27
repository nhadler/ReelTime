"""Menus on phones and tablets: on screen, and by the finger or a sheet."""

import re
from typing import Any

from playwright.sync_api import expect
import pytest

from cues.services import demo
from tests.large.e2e.conftest import Check
from tests.large.e2e.conftest import SignInAs

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)

PHONE = {"width": 390, "height": 844}
TABLET = {"width": 820, "height": 1180}
SIZES = pytest.mark.parametrize(
    "size", [PHONE, TABLET], ids=["phone", "tablet"]
)
# AG Grid turns a long press into its context menu event only on iOS.
AS_IOS = "Object.defineProperty(navigator, 'platform', {get: () => 'iPhone'})"


@pytest.fixture(name="browser_context_args")
def fixture_browser_context_args(
    browser_context_args: dict[str, Any],
) -> dict[str, Any]:
    return {**browser_context_args, "has_touch": True, "is_mobile": True}


def _assert_on_screen(box: dict[str, float], size: dict[str, int]) -> None:
    assert box["x"] >= 0
    assert box["y"] >= 0
    assert box["x"] + box["width"] <= size["width"]
    assert box["y"] + box["height"] <= size["height"]


@SIZES
def test_the_cue_list_stays_on_screen(
    page: Any,
    app: str,
    sign_in_as: SignInAs,
    axe: Check,
    csp_violations: list[str],
    size: dict[str, int],
) -> None:
    del csp_violations
    page.set_viewport_size(size)
    cue = demo.build_demo().project.cues.get(number="1m02")
    sign_in_as("Casey Composer")
    page.goto(f"{app}/cues/{cue.pk}/")
    page.locator(".cue-head__switch").tap()
    panel = page.locator(".switcher__panel")
    expect(panel).to_be_visible()
    _assert_on_screen(panel.bounding_box(), size)
    axe("cue list", within=".switcher")
    page.locator("#cue-heading").tap()
    expect(panel).to_be_hidden()


@SIZES
def test_a_long_press_opens_the_cues_menu(
    page: Any,
    app: str,
    sign_in_as: SignInAs,
    axe: Check,
    csp_violations: list[str],
    size: dict[str, int],
) -> None:
    del csp_violations
    page.set_viewport_size(size)
    page.add_init_script(AS_IOS)
    project = demo.build_demo().project
    cue = project.cues.get(number="1m03")
    sign_in_as("Casey Composer")
    page.goto(f"{app}/projects/{project.pk}/")
    expect(page.locator("#cue-grid[data-ready=true]")).to_be_attached()
    cell = page.locator(".ag-row", has_text="1m03").first.locator(
        "[col-id=status]"
    )
    box = cell.bounding_box()
    x, y = box["x"] + 30, box["y"] + 10
    touch = page.context.new_cdp_session(page)
    touch.send(
        "Input.dispatchTouchEvent",
        {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]},
    )
    menu = page.get_by_role("menu", name="1m03")
    expect(menu).to_be_visible()
    touch.send(
        "Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []}
    )
    placed = menu.bounding_box()
    _assert_on_screen(placed, size)
    if size is PHONE:
        # A sheet along the bottom, saying which cue it's for.
        assert placed["y"] + placed["height"] == pytest.approx(836, abs=1)
        expect(menu.locator(".context-menu__title")).to_be_visible()
    else:
        assert placed["x"] == pytest.approx(x, abs=1)
        assert placed["y"] == pytest.approx(y, abs=1)
        expect(menu.locator(".context-menu__title")).to_be_hidden()
    axe("cue menu", within=".context-menu")
    # Copy takes the pressed cell.
    expect(cell).to_have_class(re.compile("ag-cell-focus"))
    # A tap on empty space (in the top bar, clear of its links) closes it
    # and does nothing else.
    here = page.url
    page.touchscreen.tap(160 if size is PHONE else 530, 30)
    expect(menu).to_be_hidden()
    assert page.url == here
    cell.click(button="right")
    menu.get_by_role("menuitem", name="Details").tap()
    expect(page).to_have_url(f"{app}/cues/{cue.pk}/")
