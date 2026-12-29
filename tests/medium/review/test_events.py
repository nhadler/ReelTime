"""What happened on a review visit: plays, pauses, skips, and where it ended.

The cue is 1m01 at 24 fps from 01:00:10:00, so frame 48 is 1:00:12:00.
Time is frozen (conftest), so a visit has been open 0 seconds and its
times may run 30 seconds ahead.
"""

from collections.abc import Callable
from typing import Any

from django.test import Client
from django.urls import reverse
import pytest

from accounts.models import Role
from cues import models
from cues.services import review_views
from tests.medium.review.setup import HX
from tests.medium.review.setup import guest
from tests.medium.review.setup import page_url
from tests.medium.review.setup import panel_url

pytestmark = pytest.mark.django_db


def _watching(link: models.ReviewLink) -> str:
    return reverse("cues:review_watching", args=[link.token])


def _visit(link: models.ReviewLink) -> tuple[Client, str]:
    client = guest("Dana")
    page = client.get(page_url(link))
    return client, str(page.context["player"]["visit"])


def _send(link: models.ReviewLink, **data: str) -> models.ReviewView:
    client, key = _visit(link)
    sent = client.post(_watching(link), {"visit": key, "length": "10", **data})
    assert sent.status_code == 204
    return models.ReviewView.objects.get(key=key)


def test_posted_events(link: models.ReviewLink) -> None:
    view = _send(
        link,
        events=",".join(
            [
                "play:5:48",
                "pause:9:120",
                "seek:12:120:240",
                "end:20:264",
                "play:21:0:99",  # a "to" only a skip keeps
                "seek:22:1:2:3",  # five parts: the first four count
            ]
        ),
        left="200",
    )
    assert view.events == [
        ["play", 5, 48],
        ["pause", 9, 120],
        ["seek", 12, 120, 240],
        ["end", 20, 264],
        ["play", 21, 0],
        ["seek", 22, 1, 2],
    ]
    assert view.left == 200


@pytest.mark.parametrize(
    "events",
    [
        "",
        ",,",
        "stop:1:2",
        "play",
        "play:",
        "play:x:5",
        "play:1:-2",
        "play:1:2.5",
        "seek:1:2",  # a skip needs where it went
        "seek:1:2:265",  # past the end (10 s is 264 frames, and one more)
        "play:31:2",  # after the time it has been open
        "pause:1:265",
    ],
)
def test_posted_events_that_make_no_sense(
    link: models.ReviewLink, events: str
) -> None:
    assert _send(link, events=events).events == []


@pytest.mark.parametrize("left", ["", "x", "-1", "265"])
def test_left_that_makes_no_sense(link: models.ReviewLink, left: str) -> None:
    assert _send(link, left=left).left is None


def test_reports_add_events_and_move_left(link: models.ReviewLink) -> None:
    client, key = _visit(link)
    client.post(
        _watching(link),
        {"visit": key, "length": "10", "events": "play:1:0", "left": "24"},
    )
    client.post(
        _watching(link), {"visit": key, "events": "pause:3:48", "left": "48"}
    )
    client.post(_watching(link), {"visit": key})
    view = models.ReviewView.objects.get()
    assert view.events == [["play", 1, 0], ["pause", 3, 48]]
    assert view.left == 48


def test_events_are_limited(
    link: models.ReviewLink, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(review_views, "MAX_EVENTS", 3)
    client, key = _visit(link)
    events = ",".join(f"play:{n}:0" for n in range(5))
    client.post(_watching(link), {"visit": key, "events": events})
    view = models.ReviewView.objects.get()
    assert [e[1] for e in view.events] == [0, 1, 2]
    client.post(_watching(link), {"visit": key, "events": "end:9:0"})
    view.refresh_from_db()
    assert len(view.events) == 3
    view.events = [["play", n, 0] for n in range(5)]  # over, somehow
    view.save()
    client.post(_watching(link), {"visit": key, "events": "end:9:0"})
    view.refresh_from_db()
    assert len(view.events) == 5


@pytest.mark.parametrize(
    "event",
    [
        ["play", 1],
        ["pause", True, 2],
        ["pause", 1, False],
        ["play", "1", 2],
        ["play", 1.0, 2],
        ["seek", 1, 2, True],
        ["dance", 1, 2],
        [],
    ],
)
def test_the_service_checks_types(
    cue: models.Cue, link: models.ReviewLink, event: list[Any]
) -> None:
    _, key = _visit(link)
    assert review_views.report(
        cue, key, played=0, furthest=None, events=[event]
    )
    assert models.ReviewView.objects.get().events == []


def test_the_service_takes_events_without_a_length(
    cue: models.Cue, link: models.ReviewLink
) -> None:
    _, key = _visit(link)
    review_views.report(
        cue, key, played=0, furthest=None, events=[["seek", 0, 0, 300_000]]
    )
    # Before the length is known, the end is four hours on.
    assert models.ReviewView.objects.get().events == [["seek", 0, 0, 300_000]]


def test_a_drag_of_the_scrubber_is_one_skip(
    cue: models.Cue, link: models.ReviewLink
) -> None:
    view = _send(
        link,
        events="play:1:0,seek:4:72:80,seek:4:72:96,seek:5:96:120,"
        "seek:6:120:48,seek:9:120:24,pause:10:48",
    )
    # Its steps are a second apart or less; the skip at 9 is another.
    merged = [
        ["play", 1, 0],
        ["seek", 4, 72, 48],
        ["seek", 9, 120, 24],
        ["pause", 10, 48],
    ]
    assert view.events == merged
    # Visits saved before this are listed the same way.
    view.events = [["seek", 4, 72, 80], ["seek", 4, 72, 96]]
    view.save()
    (listed,) = review_views.visits(link, cue.versions.get())
    assert listed.events == ("Skipped from 1:00:13:00 to 1:00:14:00, 0:04 in",)


# What the cue page shows.


def test_the_cue_page_lists_what_happened(
    role_client: Callable[[Role], Client],
    cue: models.Cue,
    link: models.ReviewLink,
) -> None:
    _send(
        link,
        seconds="0,1,2,3",
        events="pause:2:24,play:5:48,seek:12:72:216,end:25:240",
        left="0",
    )
    (listed,) = review_views.visits(link, cue.versions.get())
    assert listed.events == (
        "Paused at 1:00:11:00, 0:02 in",
        "Played from 1:00:12:00, 0:05 in",
        "Skipped from 1:00:13:00 to 1:00:19:00, 0:12 in",
        "Reached the end at 1:00:20:00, 0:25 in",
    )
    assert listed.strip is not None
    # First played from frame 48 (2 s of 10); last seen at 0, kept clear
    # of the strip's edge.
    assert listed.strip.entered == 200.0
    assert listed.strip.left == 3.0
    panel = (
        role_client(Role.EDITOR)
        .get(
            panel_url(cue), {"version": str(cue.versions.get().pk)}, headers=HX
        )
        .content.decode()
    )
    assert "Show What Happened (4)" in panel
    assert "Skipped from 1:00:13:00 to 1:00:19:00, 0:12 in" in panel
    assert "The dashed mark is where they started" in panel
    assert 'class="watch-strip__start"' in panel
    assert 'class="watch-strip__stop"' in panel


def test_a_visit_without_events_has_no_marks(
    role_client: Callable[[Role], Client],
    cue: models.Cue,
    link: models.ReviewLink,
) -> None:
    _send(link, seconds="0,1")
    (listed,) = review_views.visits(link, cue.versions.get())
    assert listed.events == ()
    assert listed.strip is not None
    assert (listed.strip.entered, listed.strip.left) == (None, None)
    panel = role_client(Role.EDITOR).get(panel_url(cue), headers=HX)
    html = panel.content.decode()
    assert "Show What Happened" not in html
    assert "dashed mark" not in html


def test_stored_events_read_as_sentences(
    cue: models.Cue, link: models.ReviewLink
) -> None:
    view = _send(link, seconds="0")
    view.events = [["seek", 4, 24], ["rewind", 3, 0], ["end", 3700, 999_999]]
    view.left = 9_999
    view.save()
    (listed,) = review_views.visits(link, cue.versions.get())
    assert listed.events[0] == "Seek 1:00:11:00, 0:04 in"
    assert listed.events[1] == "Rewind 1:00:10:00, 0:03 in"
    assert listed.events[2].endswith(", 1:01:40 in")
    assert listed.strip is not None and listed.strip.left == 997.0


def test_strip_marks() -> None:
    made = review_views.strip([1, 1], [], 10, entered=5, left=20)
    assert made is not None
    assert (made.entered, made.left) == (500.0, 997.0)
    made = review_views.strip([1], [], 10, entered=0.01)
    assert made is not None and made.entered == 3.0 and made.left is None
