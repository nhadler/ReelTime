"""Review from the grid: one dialog with the links and every setting."""

import re
from typing import Any

from playwright.sync_api import expect
import pytest

from cues import models
from cues.services import demo
from cues.services import review
from tests.large.e2e.conftest import Check
from tests.large.e2e.conftest import SignInAs

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)

FILE_LINK = "https://www.dropbox.com/scl/fi/abc123/1m01_v1.mp4?rlkey=k&dl=0"
AUDIO_LINK = "https://www.dropbox.com/scl/fi/def456/1m01_v1.wav?rlkey=j&dl=0"


def _open_grid(page: Any, app: str, project: models.Project) -> None:
    page.goto(f"{app}/projects/{project.pk}/")
    expect(page.locator("#cue-grid[data-ready=true]")).to_be_attached()


def _cell(page: Any, number: str, column: str = "title") -> Any:
    row = page.locator(".ag-row", has_text=number).first
    return row.locator(f"[col-id={column}]")


def _tick(page: Any, number: str) -> None:
    _cell(page, number, "ag-Grid-SelectionColumn").locator("input").check()


def test_set_up_and_open(
    page: Any,
    app: str,
    sign_in_as: SignInAs,
    axe: Check,
    csp_violations: list[str],
) -> None:
    del csp_violations
    page.context.route("https://www.dropbox.com/**", lambda r: r.abort())
    project = demo.build_demo().project
    cue = project.cues.get(number="1m01")
    sign_in_as("Casey Composer")
    _open_grid(page, app, project)
    button = page.locator("#grid-review")
    status = page.locator("#grid-status")
    button.click()
    expect(status).to_have_text("Pick a cue in the grid first.")

    # The cue last clicked, with nothing ticked.
    _cell(page, "1m01").click()
    button.click()
    dialog = page.locator("#app-dialog")
    expect(dialog.get_by_role("heading", name="Review: 1m01")).to_be_visible()
    dialog.get_by_label("File Link").fill(FILE_LINK)
    dialog.get_by_label("Audio Link").fill(AUDIO_LINK)
    expect(dialog.locator("#review-plays")).to_contain_text(
        "Plays on the review page."
    )
    dialog.get_by_role("button", name="Make a Review Link").click()
    expect(dialog.locator("#review-plays")).to_contain_text(
        "The audio plays under the video."
    )
    axe("review dialog", within="#app-dialog")
    dialog.get_by_label("Video Start").fill("01:00:00:00")
    dialog.get_by_label("Video Start").press("Tab")
    expect(dialog.locator("#review-status")).to_contain_text(
        re.compile(r"Video starts at 0?1:00:00:00")
    )
    with page.expect_popup() as opened:
        dialog.get_by_role("link", name="Open", exact=True).click()
    expect(opened.value).to_have_url(re.compile(r"/review/.+/$"))
    opened.value.close()

    # Escape saves what's being typed, as leaving the field does.
    dialog.get_by_label("Password").fill("lighthouse")
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    expect(dialog.locator(".review-dialog")).to_have_count(0)
    assert models.ReviewLink.objects.get(cue=cue).password

    # The saves moved the cue on; the grid's rows know, so a cell saves.
    title = _cell(page, "1m01")
    title.dblclick()
    page.keyboard.press("ControlOrMeta+a")
    page.keyboard.type("New Title")
    page.keyboard.press("Enter")
    expect(title).to_have_text("New Title")
    expect(status).not_to_contain_text("Someone else")

    # The menu acts on its own cue, whatever is ticked.
    _tick(page, "1m01")
    _cell(page, "1m02").click(button="right")
    page.get_by_role("menuitem", name="Review…").click()
    expect(dialog.get_by_role("heading", name="Review: 1m02")).to_be_visible()
    dialog.get_by_role("button", name="Close").last.click()
    _tick(page, "1m02")
    button.click()
    expect(status).to_have_text("Tick just one cue to review.")


def test_a_day_picked_just_before_closing_is_kept(
    page: Any, app: str, sign_in_as: SignInAs, csp_violations: list[str]
) -> None:
    del csp_violations
    project = demo.build_demo().project
    link = review.create(project.cues.get(number="1m01"), None)
    sign_in_as("Casey Composer")
    _open_grid(page, app, project)
    _cell(page, "1m01").click()
    page.locator("#grid-review").click()
    dialog = page.locator("#app-dialog")
    dialog.get_by_label("Last Day").fill("2099-01-31")
    dialog.get_by_role("button", name="Close").last.click()
    expect(dialog.locator(".review-dialog")).to_have_count(0)
    link.refresh_from_db()
    assert str(link.expires_on) == "2099-01-31"


def test_viewers_read_it(
    page: Any,
    app: str,
    sign_in_as: SignInAs,
    axe: Check,
    csp_violations: list[str],
) -> None:
    del csp_violations
    project = demo.build_demo().project
    review.create(project.cues.get(number="1m01"), None)
    sign_in_as("Vic Viewer")
    _open_grid(page, app, project)
    _cell(page, "1m01").click(button="right")
    page.get_by_role("menuitem", name="Review…").click()
    dialog = page.locator("#app-dialog")
    expect(dialog.get_by_role("link", name="Open", exact=True)).to_be_visible()
    expect(dialog.get_by_label("Password")).to_have_count(0)
    axe("review dialog, viewer", within="#app-dialog")
