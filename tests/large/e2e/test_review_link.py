"""A review link, as a guest uses it: watch, step frames, comment."""

from collections.abc import Callable
import pathlib
import re
from typing import Any

from playwright.sync_api import expect
import pytest

from cues import models
from cues import timecode
from cues.services import demo
from cues.services import review
from cues.services import review_views
from tests.large.e2e.conftest import Check
from tests.large.e2e.conftest import SignInAs

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)

BOUNCE = pathlib.Path(__file__).parent / "data" / "bounce.webm"
AUDIO = pathlib.Path(__file__).parent / "data" / "cue.wav"
AUDIO_LINK = (
    "https://www.dropbox.com/scl/fi/def456/1m01_v1_2mx.wav?rlkey=j&dl=0"
)
FILE_LINK = "https://www.dropbox.com/scl/fi/abc123/1m01_v1.mp4?rlkey=k&dl=0"


def _dropbox(page: Any) -> list[str]:
    """Answers Dropbox's address: a three-second test video, or audio."""
    asked: list[str] = []

    def answer(route: Any) -> None:
        asked.append(route.request.url)
        audio = ".wav" in route.request.url
        data = (AUDIO if audio else BOUNCE).read_bytes()
        kind = "audio/wav" if audio else "video/webm"
        # Seeking asks for byte ranges, as Dropbox's file servers allow.
        wanted = re.fullmatch(
            r"bytes=(\d+)-(\d*)", route.request.headers.get("range", "")
        )
        if wanted is None:
            route.fulfill(
                body=data,
                content_type=kind,
                headers={"Accept-Ranges": "bytes"},
            )
            return
        first = int(wanted[1])
        last = int(wanted[2]) if wanted[2] else len(data) - 1
        route.fulfill(
            status=206,
            body=data[first : last + 1],
            content_type=kind,
            headers={
                "Accept-Ranges": "bytes",
                "Content-Range": f"bytes {first}-{last}/{len(data)}",
            },
        )

    page.route("https://www.dropbox.com/**", answer)
    return asked


def _watch(page: Any, url: str, name: str = "Dana Director") -> None:
    """Opens a review link as a guest: says who's watching, then watches."""
    page.goto(url)
    page.get_by_label("Your Name").fill(name)
    page.get_by_role("button", name="Watch").click()
    _ready(page)


def _ready(page: Any) -> None:
    """Waits until the review page's scripts have run.

    A test types faster than anyone could: before then Enter would only
    break the line, and Send would post the form the plain way.
    """
    page.wait_for_url(re.compile(r"/review/[^/]+/(\?v=.*)?$"))
    page.wait_for_load_state("load")
    expect(page.locator("#review-time")).not_to_be_empty()


def _same_colour(page: Any, listed: Any) -> None:
    """The bubble and the swatch by the name share the writer's colour."""
    expect(page.locator(".review-scrub__mark.person-0")).to_have_count(1)
    swatch = listed.locator(".review-comment__name").evaluate(
        "e => getComputedStyle(e, '::before').backgroundColor"
    )
    mark = page.locator(".review-scrub__mark").evaluate(
        "e => getComputedStyle(e).color"
    )
    assert swatch == mark


def _played_to(page: Any, seconds: float) -> None:
    """Waits until the video has played past `seconds`.

    Polled from here: the page's CSP won't let Playwright evaluate a
    waiting condition in it.
    """
    for _ in range(100):
        if (
            page.evaluate("document.querySelector('video').currentTime")
            > seconds
        ):
            return
        page.wait_for_timeout(50)
    raise AssertionError(f"the video didn't play past {seconds} s")


def _cue_with_video() -> models.Cue:
    cue = demo.build_demo().project.cues.get(number="1m01")
    version = cue.current_version
    assert version is not None
    version.file_link = FILE_LINK
    version.save()
    return cue


def test_a_guest_watches_and_comments(
    page: Any, app: str, axe: Check, csp_violations: list[str]
) -> None:
    del csp_violations
    cue = _cue_with_video()
    link = review.create(cue, None)
    asked = _dropbox(page)
    rate = cue.project.rate
    start = cue.tc_in
    assert start is not None

    def tc(frames: int) -> str:
        return timecode.format_timecode(start + frames, rate)

    _watch(page, f"{app}/review/{link.token}/")
    expect(page.get_by_role("heading", name="1m01")).to_be_visible()
    # No way into the app from here.
    expect(page.locator(".topbar")).to_have_count(0)
    readout = page.locator("#review-time")
    expect(readout).to_have_text(tc(0))
    # The file itself is asked for, not Dropbox's page about it.
    assert asked and "raw=1" in asked[0] and "dl=0" not in asked[0]
    expect(page.locator("#review-seek")).not_to_have_attribute("max", "0")
    axe("review page")

    forward = page.get_by_role("button", name="Forward one frame")
    for _ in range(12):
        forward.click()
    expect(readout).to_have_text(tc(12))
    page.get_by_role("button", name="Back one frame").click()
    expect(readout).to_have_text(tc(11))

    # A comment at the frame on screen, under the name given; Enter sends.
    expect(page.get_by_text("Commenting as Dana Director")).to_be_visible()
    box = page.get_by_label("Comment", exact=True)
    box.fill("Hold the strings back here")
    expect(page.locator("#review-at")).to_have_text(tc(11))
    box.press("Enter")
    listed = page.locator(".review-comment")
    expect(listed).to_have_count(1)
    expect(listed).to_contain_text("Dana Director")
    expect(listed).to_contain_text(tc(11))
    expect(box).to_have_value("")
    comment = models.ReviewComment.objects.get()
    assert (comment.frame, comment.name) == (11, "Dana Director")
    assert not comment.member
    _same_colour(page, listed)

    # Unticked, a comment is about the whole cue.
    page.locator("#review-timed").uncheck()
    box.fill("Love the theme")
    page.get_by_role("button", name="Send").click()
    expect(listed).to_have_count(2)
    expect(listed.first).to_contain_text("Overall")
    # The choice is kept for the next comment; tick it again.
    expect(page.locator("#review-timed")).not_to_be_checked()
    page.locator("#review-timed").check()
    assert models.ReviewComment.objects.filter(frame=None).count() == 1

    # A comment's timecode goes to its frame.
    forward.click()
    expect(readout).to_have_text(tc(12))
    page.get_by_role("button", name=f"Go to {tc(11)}").click()
    expect(readout).to_have_text(tc(11))
    axe("review page with comments")


def test_the_composer_sets_up_a_link_on_the_cue_page(
    page: Any,
    app: str,
    sign_in_as: SignInAs,
    axe: Check,
    csp_violations: list[str],
) -> None:
    del csp_violations
    cue = demo.build_demo().project.cues.get(number="1m01")
    sign_in_as("Casey Composer")
    page.goto(f"{app}/cues/{cue.pk}/")
    section = page.locator("#cue-review")
    # File Link is in Review; the section says whether it plays.
    expect(section).to_contain_text("Paste a Dropbox link")
    file_link = page.get_by_label("File Link")
    file_link.fill(FILE_LINK)
    file_link.press("Tab")
    expect(section).to_contain_text("Plays on the review page.")
    section.get_by_role("button", name="Make a Review Link").click()
    field = section.get_by_label("Review link")
    expect(field).to_be_visible()
    # The page's "Saved" line is about the cue's fields, not the link.
    expect(page.locator("#cue-status")).not_to_have_text("Not saved.")
    link = models.ReviewLink.objects.get(cue=cue)
    expect(field).to_have_value(f"{app}/review/{link.token}/")
    expect(section).to_contain_text("No password")
    axe("review section", within="#group-review")

    # The settings are fields here, saved as they change.
    section.get_by_label("Password").fill("strings42")
    section.get_by_label("Video Start").click()
    expect(section).to_contain_text("Password set")
    section.get_by_label("Video Start").fill("01:00:00:00")
    section.get_by_label("Allow Comments").uncheck()
    expect(section).to_contain_text("Comments closed")
    link.refresh_from_db()
    assert link.video_start == timecode.parse("01:00:00:00", cue.project.rate)
    assert review.check_password(link, "strings42")
    assert not link.comments_open
    section.get_by_role("button", name="Remove Password").click()
    expect(section).to_contain_text("No password")

    # Comments are counted here and read on the review page.
    version = cue.versions.get()
    review.add_comment(
        version, name="Dana", body="Too busy", frame=None, user=None
    )
    page.reload()
    expect(section).to_contain_text("1 comment on v1, 1 open")
    expect(section).not_to_contain_text("Too busy")

    section.get_by_role("button", name="Revoke Link").click()
    confirm = page.locator(".confirm-dialog")
    expect(confirm).to_contain_text("Revoke this link?")
    # It can't be taken back, so its button is the red one.
    expect(confirm.get_by_role("button", name="Revoke Link")).to_have_class(
        re.compile("button--danger")
    )
    confirm.get_by_role("button", name="Revoke Link").click()
    expect(
        section.get_by_role("button", name="Make a Review Link")
    ).to_be_visible()
    assert not models.ReviewLink.objects.exists()


def test_replies_and_an_editor_resolving_on_the_review_page(
    page: Any,
    app: str,
    sign_in_as: SignInAs,
    axe: Check,
    csp_violations: list[str],
) -> None:
    del csp_violations
    cue = _cue_with_video()
    link = review.create(cue, None)
    version = cue.versions.get()
    note = review.add_comment(
        version, name="Dana", body="Too busy", frame=24, user=None
    )
    _dropbox(page)
    sign_in_as("Casey Composer")
    page.goto(f"{app}/review/{link.token}/")
    _ready(page)
    listed = page.locator(".review-comment")
    expect(listed).to_contain_text("Too busy")
    # Reply turns the comment box into a reply, under the user's own name.
    listed.get_by_role("button", name="Reply to Dana").click()
    expect(page.locator("#review-replying")).to_contain_text("Replying to Dana")
    expect(page.locator("#review-timed")).to_be_hidden()
    box = page.get_by_label("Comment", exact=True)
    expect(box).to_be_focused()
    box.fill("Thinned out in v2")
    page.reload()
    _ready(page)
    expect(box).to_have_value("Thinned out in v2")
    expect(page.locator("#review-replying")).to_contain_text("Replying to Dana")
    box.press("Enter")
    expect(listed.locator(".review-reply")).to_contain_text("Thinned out in v2")
    expect(page.locator("#review-replying")).to_be_hidden()
    expect(page.locator("#review-timed")).to_be_visible()
    reply = models.ReviewComment.objects.get(parent=note)
    assert reply.member and reply.frame is None
    axe("review page with a reply")

    # Resolving marks it here and on the scrubber; Reopen undoes it.
    listed.get_by_role("button", name="Resolve the comment by Dana").click()
    expect(listed).to_contain_text("Resolved")
    axe("review page with a resolved comment")
    expect(page.locator(".review-scrub__mark.is-resolved")).to_have_count(1)
    note.refresh_from_db()
    assert note.resolved_at is not None
    listed.get_by_role("button", name="Reopen the comment by Dana").click()
    expect(listed).not_to_contain_text("Resolved")

    # Deleting the note takes its reply; it asks first.
    listed.get_by_role("button", name="Delete the comment by Dana").click()
    confirm = page.locator(".confirm-dialog")
    expect(confirm).to_contain_text("and its 1 reply")
    confirm.get_by_role("button", name="Delete").click()
    expect(listed).to_have_count(0)
    assert not models.ReviewComment.objects.exists()


def test_a_password_then_a_video_that_cannot_play(
    page: Any, app: str, axe: Check, csp_violations: list[str]
) -> None:
    del csp_violations
    link = review.create(_cue_with_video(), None)
    review.set_password(link, "strings42")
    link.save()
    # Dropbox has nothing at the link any more.
    page.route("https://www.dropbox.com/**", lambda route: route.abort())
    page.goto(f"{app}/review/{link.token}/")
    expect(
        page.get_by_role("heading", name="Enter the Password")
    ).to_be_visible()
    expect(page.locator("video")).to_have_count(0)
    axe("review password")
    page.get_by_label("Password").fill("strings43")
    page.get_by_role("button", name="Open").click()
    expect(page.get_by_text("That isn't the password")).to_be_visible()
    page.get_by_label("Password").fill("strings42")
    page.get_by_role("button", name="Open").click()
    page.get_by_label("Your Name").fill("Dana")
    page.get_by_role("button", name="Watch").click()
    _ready(page)
    expect(page.get_by_role("heading", name="1m01")).to_be_visible()
    # The page says the video can't play, and comments still work.
    expect(page.get_by_role("alert")).to_contain_text(
        "This video can't be played in this browser."
    )
    expect(page.get_by_role("link", name="Open the File")).to_be_visible()
    page.get_by_label("Comment", exact=True).fill("Can't see it")
    page.get_by_role("button", name="Send").click()
    expect(page.locator(".review-comment")).to_contain_text("Can't see it")
    # With nothing on screen, the comment is on the whole cue.
    expect(page.locator("#review-timed")).to_be_hidden()
    assert models.ReviewComment.objects.get().frame is None
    axe("review page without video")


def test_the_audio_alone_plays_under_the_video(
    page: Any, app: str, axe: Check, csp_violations: list[str]
) -> None:
    del csp_violations
    cue = _cue_with_video()
    cue.versions.update(audio_link=AUDIO_LINK)
    link = review.create(cue, None)
    asked = _dropbox(page)
    _watch(page, f"{app}/review/{link.token}/")
    player = page.locator("#review-audio")
    expect(player).to_contain_text("Audio Only")
    expect(player.locator("#review-audio-time")).to_have_text("0:00 / 0:03")
    assert any("1m01_v1_2mx.wav" in url and "raw=1" in url for url in asked)
    axe("review page with audio")
    # One at a time: starting the audio pauses the video, and back.
    page.get_by_role("button", name="Play", exact=True).click()
    expect(page.locator("#review-player.is-playing")).to_have_count(1)
    player.get_by_role("button", name="Play the audio").click()
    expect(player.get_by_role("button", name="Pause the audio")).to_be_visible()
    expect(page.locator("#review-player.is-playing")).to_have_count(0)
    # Listening to the audio, a comment is about the whole cue.
    expect(page.locator("#review-timed")).to_be_hidden()
    page.get_by_role("button", name="Play", exact=True).click()
    expect(player.get_by_role("button", name="Play the audio")).to_be_visible()
    expect(page.locator("#review-timed")).to_be_visible()
    # A version without an Audio Link has no audio player.
    cue.versions.update(audio_link="")
    page.reload()
    expect(page.locator("#review-audio")).to_have_count(0)


def test_keys_work_after_clicking_the_controls(
    page: Any, app: str, csp_violations: list[str]
) -> None:
    del csp_violations
    cue = _cue_with_video()
    link = review.create(cue, None)
    _dropbox(page)
    start = cue.tc_in
    assert start is not None

    def tc(frames: int) -> str:
        return timecode.format_timecode(start + frames, cue.project.rate)

    _watch(page, f"{app}/review/{link.token}/")
    readout = page.locator("#review-time")
    expect(page.locator("#review-seek")).not_to_have_attribute("max", "0")
    # A click leaves the keyboard with the page, not the button.
    page.get_by_role("button", name="Forward one frame").click()
    expect(readout).to_have_text(tc(1))
    page.keyboard.press("ArrowRight")
    expect(readout).to_have_text(tc(2))
    page.keyboard.press("ArrowLeft")
    expect(readout).to_have_text(tc(1))
    # Space plays whatever was clicked last, and letters whatever the case.
    page.get_by_role("button", name="Mute").click()
    page.keyboard.press("Space")
    expect(page.locator("#review-player.is-playing")).to_have_count(1)
    page.keyboard.press("K")
    expect(page.locator("#review-player.is-playing")).to_have_count(0)
    page.keyboard.press("m")
    expect(page.locator("#review-player.is-muted")).to_have_count(0)
    # With the scrubber focused its own arrows step, and Space still plays.
    page.locator("#review-seek").focus()
    before = readout.inner_text()
    page.keyboard.press("ArrowRight")
    expect(readout).not_to_have_text(before)
    page.keyboard.press("Space")
    expect(page.locator("#review-player.is-playing")).to_have_count(1)
    page.keyboard.press("Space")
    # Typing a comment never drives the player.
    page.get_by_label("Comment", exact=True).fill("k j l m f")
    page.get_by_label("Comment", exact=True).press("Space")
    expect(page.locator("#review-player.is-playing")).to_have_count(0)


def test_the_page_fits_a_phone(
    page: Any, app: str, csp_violations: list[str]
) -> None:
    del csp_violations
    cue = _cue_with_video()
    link = review.create(cue, None)
    review.add_comment(
        cue.versions.get(),
        name="W" * 60,  # a name with nowhere to break
        body="x" * 200,
        frame=10,
        user=None,
    )
    _dropbox(page)
    page.set_viewport_size({"width": 375, "height": 700})
    _watch(page, f"{app}/review/{link.token}/")
    expect(page.locator("#review-seek")).not_to_have_attribute("max", "0")
    # Nothing is wider than the screen, and every control is on it.
    assert page.evaluate("document.documentElement.scrollWidth") <= 375
    for name in ("Play", "Back one frame", "Mute", "Full screen"):
        box = page.get_by_role("button", name=name, exact=True).bounding_box()
        assert box is not None
        assert box["x"] >= 0 and box["x"] + box["width"] <= 375, name


def test_a_comment_that_cannot_be_sent_says_so(
    page: Any, app: str, csp_violations: list[str]
) -> None:
    del csp_violations
    cue = _cue_with_video()
    link = review.create(cue, None)
    _dropbox(page)
    _watch(page, f"{app}/review/{link.token}/", "Dana")
    box = page.get_by_label("Comment", exact=True)
    box.fill("Too busy")
    review.revoke(link)  # while the page is open
    box.press("Enter")
    expect(page.locator("#review-form-error")).to_have_text(
        "This link no longer works. Reload the page."
    )
    # What was typed is still there.
    expect(box).to_have_value("Too busy")


def test_a_guest_says_who_is_watching_first(
    page: Any, app: str, axe: Check, csp_violations: list[str]
) -> None:
    del csp_violations
    link = review.create(_cue_with_video(), None)
    _dropbox(page)
    page.goto(f"{app}/review/{link.token}/")
    # Nothing of the cue shows until the guest gives a name.
    expect(page.get_by_role("heading", name="Who's Watching?")).to_be_visible()
    expect(page.locator("video")).to_have_count(0)
    expect(page.get_by_label("Your Name")).to_be_focused()
    axe("review name")
    page.get_by_label("Your Name").fill("Dana Director")
    page.get_by_role("button", name="Watch").click()
    expect(page.get_by_role("heading", name="1m01")).to_be_visible()
    expect(page.get_by_text("Commenting as Dana Director")).to_be_visible()


def test_watching_is_recorded(
    page: Any, app: str, csp_violations: list[str]
) -> None:
    del csp_violations
    cue = _cue_with_video()
    link = review.create(cue, None)
    _dropbox(page)
    _watch(page, f"{app}/review/{link.token}/", "Dana Director")
    expect(page.locator("#review-seek")).not_to_have_attribute("max", "0")
    visit = models.ReviewView.objects.get()
    assert (visit.name, visit.played, visit.furthest) == (
        "Dana Director",
        0,
        None,
    )
    # Play a little, pause, go back and play the start again, then
    # leave: the page reports on its way out.
    play = page.get_by_role("button", name="Play", exact=True)
    play.click()
    _played_to(page, 1.5)
    page.get_by_role("button", name="Pause", exact=True).click()
    expect(play).to_be_visible()  # paused
    page.evaluate("document.querySelector('video').currentTime = 0")
    play.click()
    _played_to(page, 0.8)
    page.goto(f"{app}/auth/login/")
    for _ in range(50):
        visit.refresh_from_db()
        if visit.played and visit.seconds and len(visit.events) >= 3:
            break
        page.wait_for_timeout(100)
    assert visit.played >= 1
    assert visit.furthest is not None and visit.furthest >= 12
    # The first second played twice; the test video is three seconds.
    assert visit.seconds[0] == 2 and visit.seconds[1] >= 1
    assert visit.length == 3
    assert len(visit.pauses) == 1 and visit.pauses[0] >= 12
    # In order: played from the start, paused, played from the start
    # again (moving it while paused isn't a skip); it stopped near 0.8 s.
    assert [event[0] for event in visit.events][:3] == ["play", "pause", "play"]
    assert visit.events[0][2] == 0 and visit.events[1][2] >= 12
    assert visit.left is not None and 0 < visit.left < 30


def _reported(page: Any, app: str) -> models.ReviewView:
    """Leaves the review page; returns the visit once its report is in."""
    before = models.ReviewView.objects.get().last_seen_at
    page.goto(f"{app}/auth/login/")
    for _ in range(50):
        visit = models.ReviewView.objects.get()
        if visit.last_seen_at > before:
            break
        page.wait_for_timeout(100)
    return visit


def test_dragging_the_scrubber_is_not_watching(
    page: Any, app: str, csp_violations: list[str]
) -> None:
    del csp_violations
    link = review.create(_cue_with_video(), None)
    _dropbox(page)
    _watch(page, f"{app}/review/{link.token}/")
    expect(page.locator("#review-seek")).not_to_have_attribute("max", "0")
    page.get_by_role("button", name="Play", exact=True).click()
    _played_to(page, 0.2)
    # Back and forth over the second second while it plays, for 2 s.
    box = page.locator("#review-seek").bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    for step in range(40):
        page.mouse.move(x + step % 10 * 3, y)
        page.wait_for_timeout(50)
    page.mouse.up()
    visit = _reported(page, app)
    assert max(visit.seconds, default=0) <= 1
    assert [event[0] for event in visit.events].count("seek") == 1


def test_play_time_is_kept_over_a_reload(
    page: Any, app: str, csp_violations: list[str]
) -> None:
    del csp_violations
    link = review.create(_cue_with_video(), None)
    _dropbox(page)
    _watch(page, f"{app}/review/{link.token}/")
    play = page.get_by_role("button", name="Play", exact=True)
    # Waiting before pressing Play isn't watching; the three seconds are.
    page.wait_for_timeout(4000)
    play.click()
    _played_to(page, 2.9)
    visit = _reported(page, app)
    assert 2 <= visit.played <= 4
    assert visit.seconds == [1, 1, 1]
    # The same visit again: its time adds up and its clock runs on.
    first = visit.played
    page.goto(f"{app}/review/{link.token}/")
    _ready(page)
    play.click()
    _played_to(page, 2.9)
    visit = _reported(page, app)
    assert first + 2 <= visit.played <= first + 4
    assert visit.seconds == [2, 2, 2]
    times = [event[1] for event in visit.events]
    assert times == sorted(times)


def _at_frame_five(page: Any, app: str) -> Callable[[int], str]:
    """Opens 1m01's review page at its sixth frame; returns frame → timecode."""
    cue = _cue_with_video()
    link = review.create(cue, None)
    _dropbox(page)
    start = cue.tc_in
    assert start is not None
    _watch(page, f"{app}/review/{link.token}/")
    expect(page.locator("#review-seek")).not_to_have_attribute("max", "0")
    for _ in range(5):
        page.get_by_role("button", name="Forward one frame").click()
    return lambda frames: timecode.format_timecode(
        start + frames, cue.project.rate
    )


def test_a_comment_on_a_stretch_of_the_video(
    page: Any, app: str, axe: Check, csp_violations: list[str]
) -> None:
    del csp_violations
    tc = _at_frame_five(page, app)
    at = page.locator("#review-at")
    reset = page.get_by_role("button", name="Reset")
    ends = page.get_by_role("slider", name="Where your comment ends")
    box = page.get_by_label("Comment", exact=True)
    # The comment's marker is on the timeline once the box is clicked
    # into, at the frame on screen.
    expect(at).to_have_text(tc(5))
    expect(page.locator("#review-draft")).to_be_hidden()
    expect(page.locator("#review-hint")).to_be_hidden()
    box.click()
    expect(page.locator("#review-draft")).to_be_visible()
    expect(page.locator("#review-hint")).to_be_visible()
    expect(reset).to_be_hidden()

    # Its end moves with the arrow keys, and the video shows that frame.
    ends.focus()
    for _ in range(7):
        page.keyboard.press("ArrowRight")
    expect(at).to_have_text(f"{tc(5)} – {tc(12)}")
    expect(page.locator("#review-time")).to_have_text(tc(12))
    expect(ends).to_have_attribute("aria-valuetext", tc(12))
    expect(reset).to_be_visible()
    axe("review page with a comment stretched")
    box.fill("Too busy through here")
    box.press("Enter")
    listed = page.locator(".review-comment")
    expect(listed).to_have_count(1)
    expect(listed).to_contain_text(f"{tc(5)} – {tc(12)}")
    note = models.ReviewComment.objects.get()
    assert (note.frame, note.end_frame) == (5, 12)
    # Sent, it's a line on the timeline while the video is inside it,
    # and the next comment is back at the frame on screen.
    expect(page.locator(".review-scrub__span.is-current")).to_have_count(1)
    expect(reset).to_be_hidden()
    expect(at).to_have_text(tc(12))


def test_dragging_the_ends_of_a_comment(
    page: Any, app: str, csp_violations: list[str]
) -> None:
    del csp_violations
    tc = _at_frame_five(page, app)
    at = page.locator("#review-at")
    readout = page.locator("#review-time")
    starts = page.get_by_role("slider", name="Where your comment starts")
    page.get_by_label("Comment", exact=True).click()

    # The start, dragged three frames earlier with the mouse.
    last = int(page.locator("#review-seek").get_attribute("max") or 0)
    track = page.locator("#review-draft").bounding_box()
    grip = starts.bounding_box()
    assert last and track and grip
    x, y = grip["x"] + grip["width"] / 2, grip["y"] + grip["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x - 3 * track["width"] / last, y, steps=4)
    page.mouse.up()
    expect(at).to_have_text(f"{tc(2)} – {tc(5)}")
    expect(readout).to_have_text(tc(2))
    # It stays put while the video moves on.
    page.get_by_role("button", name="Forward one frame").click()
    expect(readout).to_have_text(tc(3))
    expect(at).to_have_text(f"{tc(2)} – {tc(5)}")
    # An end never passes the other.
    starts.focus()
    page.keyboard.press("Shift+ArrowRight")
    expect(at).to_have_text(tc(5))
    expect(readout).to_have_text(tc(5))

    # Reset: the comment is about the frame on screen again.
    page.get_by_role("button", name="Reset").click()
    page.get_by_role("button", name="Forward one frame").click()
    expect(at).to_have_text(tc(6))
    # With nothing typed and the box left, the marker is gone.
    expect(page.locator("#review-draft")).to_be_hidden()
    box = page.get_by_label("Comment", exact=True)
    box.fill("This hit is late")
    box.press("Enter")
    expect(page.locator(".review-comment")).to_have_count(1)
    late = models.ReviewComment.objects.get()
    assert (late.frame, late.end_frame) == (6, None)


def test_a_stretch_is_lit_while_the_video_is_inside_it(
    page: Any, app: str, csp_violations: list[str]
) -> None:
    del csp_violations
    cue = _cue_with_video()
    link = review.create(cue, None)
    version = cue.current_version
    assert version is not None and cue.tc_in is not None
    review.add_comment(
        version, name="Dana", body="Too busy", frame=5, user=None, end=12
    )
    review.add_comment(
        version, name="Dana", body="Late hit", frame=8, user=None
    )
    _dropbox(page)
    start = timecode.format_timecode(cue.tc_in + 5, cue.project.rate)
    _watch(page, f"{app}/review/{link.token}/")
    expect(page.locator("#review-seek")).not_to_have_attribute("max", "0")
    forward = page.get_by_role("button", name="Forward one frame")
    listed = page.locator(".review-comment")
    lit = re.compile("is-current")
    line = page.locator(".review-scrub__span")
    box = page.get_by_label("Comment", exact=True)

    # A comment on the whole cue has no marker, and loses its stretch.
    box.click()
    page.locator("#review-to").focus()
    page.keyboard.press("ArrowRight")
    expect(page.get_by_role("button", name="Reset")).to_be_visible()
    page.locator("#review-timed").uncheck()
    expect(page.locator("#review-draft")).to_be_hidden()
    expect(page.get_by_role("button", name="Reset")).to_be_hidden()
    page.locator("#review-timed").check()
    expect(page.locator("#review-draft")).to_be_visible()
    page.get_by_role("button", name="Back one frame").click()

    # Lit from its first frame to its last, whatever else starts inside,
    # and only then drawn over its stretch of the timeline.
    expect(listed.first).not_to_have_class(lit)
    expect(line).not_to_have_class(lit)
    page.get_by_role("button", name=f"Go to {start}").click()
    expect(page.locator("#review-time")).to_have_text(start)
    expect(listed.first).to_have_class(lit)
    # Its background reaches past the text without scrolling the list
    # sideways.
    assert page.locator(".review-comments__list").evaluate(
        "list => list.scrollWidth <= list.clientWidth"
    )
    for _ in range(7):
        forward.click()
    expect(listed.first).to_have_class(lit)
    expect(line).to_have_class(lit)
    expect(listed.nth(1)).to_have_class(lit)
    forward.click()
    expect(listed.first).not_to_have_class(lit)
    expect(line).not_to_have_class(lit)


def test_the_cue_page_shows_where_the_video_played(
    page: Any,
    app: str,
    sign_in_as: SignInAs,
    axe: Check,
    csp_violations: list[str],
) -> None:
    del csp_violations
    cue = _cue_with_video()
    review.create(cue, None)
    version = cue.current_version
    assert version is not None
    rate = cue.project.rate.nominal
    for name, counts, pauses in [
        ("Dana Director", [1] * 40 + [2] * 6 + [4] * 8 + [1] * 30, [41, 52]),
        ("Sam Producer", [1] * 90, []),
    ]:
        review_views.start(version, name=name, member=False, browser=name)
        views = models.ReviewView.objects.filter(name=name)
        views.update(
            seconds=counts, pauses=[at * rate for at in pauses], length=95
        )
    sign_in_as("Casey Composer")
    page.goto(f"{app}/cues/{cue.pk}/")
    views = page.locator(".cue-review__views")
    views.locator("summary").click()
    expect(views).to_contain_text("Watched Again Most")
    expect(views).to_contain_text("1:01:00:00–1:01:14:00 Dana Director ×4")
    expect(views.locator(".watch-strip")).to_have_count(3)
    expect(views).to_contain_text("Paused At")
    axe("views", within=".cue-review__views")


def _two_versions(page: Any, app: str) -> tuple[models.CueVersion, Any]:
    """A cue with v1 and v2, v2's video ten frames later into the
    picture, watched at v1; returns v1 and a timecode for a frame of v1.
    """
    cue = _cue_with_video()
    first = cue.versions.get()
    start = first.tc_in if first.tc_in is not None else cue.tc_in
    assert start is not None
    first.tc_in = start
    first.save()
    models.CueVersion.objects.create(
        cue=cue, label="v2", tc_in=start + 10, file_link=FILE_LINK
    )
    link = review.create(cue, None)
    _dropbox(page)
    _watch(page, f"{app}/review/{link.token}/")
    page.goto(f"{app}/review/{link.token}/?v=v1")
    _ready(page)
    expect(page.locator("#review-seek")).not_to_have_attribute("max", "0")

    def tc(frames: int) -> str:
        return timecode.format_timecode(start + frames, cue.project.rate)

    return first, tc


def _choose(page: Any, label: str) -> None:
    page.get_by_role("link", name=label).click()
    page.wait_for_url(f"**/?v={label}")
    _ready(page)


def test_mobile_review_draft_across_versions(
    page: Any, app: str, csp_violations: list[str]
) -> None:
    del csp_violations
    page.set_viewport_size({"width": 390, "height": 844})
    first, tc = _two_versions(page, app)
    page.locator("#review-play").click()
    _played_to(page, 0.1)
    page.locator("#review-play").click()
    page.locator("#review-seek").fill("24")
    box = page.locator("#review-body")
    box.click()
    box.fill("Bring the strings in here")
    page.get_by_role("slider", name="Where your comment ends").focus()
    page.keyboard.press("ArrowRight")
    expect(page.locator("#review-at")).to_have_text(f"{tc(24)} – {tc(25)}")
    _choose(page, "v2")
    expect(box).to_have_value("")
    page.locator("#review-seek").fill("32")
    _choose(page, "v1")
    expect(box).to_have_value("Bring the strings in here")
    expect(page.locator("#review-at")).to_have_text(f"{tc(24)} – {tc(25)}")
    page.get_by_role("button", name="Send", exact=True).click()
    expect(box).to_have_value("")
    note = models.ReviewComment.objects.get()
    assert (note.version_id, note.frame, note.end_frame) == (first.pk, 24, 25)
    page.reload()
    _ready(page)
    expect(box).to_have_value("")


def test_another_version_opens_at_the_same_timecode(
    page: Any, app: str, csp_violations: list[str]
) -> None:
    del csp_violations
    first, tc = _two_versions(page, app)
    readout = page.locator("#review-time")
    seek = page.locator("#review-seek")
    seek.fill("40")
    expect(readout).to_have_text(tc(40))

    # v2 opens at the same timecode: frame 30 of its video, which starts
    # ten frames later.
    _choose(page, "v2")
    expect(readout).to_have_text(tc(40))
    expect(seek).to_have_value("30")
    expect(page).not_to_have_url(re.compile("#"))
    # Landing there isn't reported as watching.
    view = models.ReviewView.objects.filter(version=first).get()
    assert not view.events

    # A reload starts as usual.
    page.reload()
    _ready(page)
    expect(readout).to_have_text(tc(10))
    # So does a version whose video doesn't reach the timecode.
    seek.fill("70")
    _choose(page, "v1")
    expect(readout).to_have_text(tc(0))
