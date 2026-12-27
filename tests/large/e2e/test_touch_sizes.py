"""Fields, checkboxes and buttons sized for fingers."""

from typing import Any

from playwright.sync_api import expect
import pytest

from cues.services import demo
from cues.services import review
from tests.large.e2e.conftest import AXE
from tests.large.e2e.conftest import SignInAs

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)

# iOS zooms the page when a field under 16px takes focus.
SMALL_FIELDS = """() => [...document.querySelectorAll(
    'input:not([type=checkbox], [type=radio], [type=range], [type=hidden]),' +
    'select, textarea')]
  .filter((e) => e.checkVisibility() &&
    parseFloat(getComputedStyle(e).fontSize) < 16)
  .map((e) => e.id || e.name)"""
# WCAG 2.2's 24px, which the axe fixture's rule set predates.
SMALL_TARGETS = """async () => (await axe.run(document,
    {runOnly: {type: 'rule', values: ['target-size']}}))
  .violations.flatMap((v) => v.nodes.map((n) => n.target.join(' ')))"""


@pytest.fixture(name="browser_context_args")
def fixture_browser_context_args(
    browser_context_args: dict[str, Any],
) -> dict[str, Any]:
    return {
        **browser_context_args,
        "viewport": {"width": 375, "height": 812},
        "has_touch": True,
        "is_mobile": True,
    }


def _assert_sized(page: Any) -> None:
    page.evaluate(AXE.read_text(encoding="utf-8"))
    assert not page.evaluate(SMALL_FIELDS), page.url
    assert not page.evaluate(SMALL_TARGETS), page.url


def test_the_apps_pages(page: Any, app: str, sign_in_as: SignInAs) -> None:
    project = demo.build_demo().project
    cue = project.cues.get(number="1m02")
    sign_in_as("Casey Composer")
    for path in (
        "/projects/",
        "/projects/new/",
        "/settings/",
        "/notifications/",
        f"/cues/{cue.pk}/",
    ):
        page.goto(app + path)
        _assert_sized(page)
    page.goto(f"{app}/projects/{project.pk}/")
    expect(page.locator("#cue-grid[data-ready=true]")).to_be_attached()
    _assert_sized(page)


def test_the_review_page(page: Any, app: str) -> None:
    cue = demo.build_demo().project.cues.get(number="1m01")
    version = cue.current_version
    assert version is not None
    version.file_link = "https://www.dropbox.com/scl/fi/a/1m01.mp4?rlkey=k"
    version.save()
    page.route("https://www.dropbox.com/**", lambda route: route.abort())
    page.goto(f"{app}/review/{review.create(cue, None).token}/")
    _assert_sized(page)
    page.get_by_label("Your Name").fill("Dana Director")
    page.get_by_role("button", name="Watch").click()
    expect(page.locator("#review-time")).not_to_be_empty()
    _assert_sized(page)
    # The timecode keeps clear of the buttons either side.
    assert page.locator("#review-time").evaluate(
        "e => e.scrollWidth <= e.clientWidth"
    )
