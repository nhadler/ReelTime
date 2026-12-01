"""Audio Link waveforms: read once by the scheduler, shown on review pages."""

from collections.abc import Callable, Iterator
import io
import logging
import threading
from typing import Any

from django.test import Client
from django.utils import timezone
import numpy as np
import pytest
import responses
import soundfile

from accounts.models import Role
from cues import models
from cues.services import waveforms
from reeltime import maintenance
from reeltime import updates
from tests import factories
from tests.medium.review.setup import HX
from tests.medium.review.setup import guest
from tests.medium.review.setup import page_url
from tests.medium.review.setup import panel_url

pytestmark = pytest.mark.django_db

AUDIO = "https://www.dropbox.com/scl/fi/def/1m01_v1_2mx.wav?rlkey=j&dl=0"
PLAY = "https://www.dropbox.com/scl/fi/def/1m01_v1_2mx.wav?rlkey=j&raw=1"
CONTENT = "https://uc1.dl.dropboxusercontent.com/cd/0/inline/2mx.wav"
OTHER = "https://www.dropbox.com/scl/fi/xyz/1m02_v1_2mx.wav?rlkey=q&dl=0"


def _wav(seconds: float = 3.0) -> bytes:
    rate = 8_000
    times = np.arange(int(seconds * rate)) / rate
    out = io.BytesIO()
    soundfile.write(
        out, 0.5 * np.sin(2 * np.pi * 440 * times), rate, "PCM_16", format="WAV"
    )
    return out.getvalue()


@pytest.fixture(name="dropbox")
def fixture_dropbox() -> Iterator[responses.RequestsMock]:
    with responses.RequestsMock() as mock:
        mock.add(responses.GET, PLAY, status=302, headers={"Location": CONTENT})
        yield mock


@pytest.fixture(name="version")
def fixture_version(cue: models.Cue) -> models.CueVersion:
    version = cue.versions.get()
    version.audio_link = AUDIO
    version.save()
    return version


def _waveform(link: str = AUDIO, **fields: Any) -> models.AudioWaveform:
    values: dict[str, Any] = {
        "peaks": [10, 200, 30],
        "duration_ms": 3_000,
        "measured_at": timezone.now(),
        "tried_at": timezone.now(),
    }
    return models.AudioWaveform.objects.create(link=link, **(values | fields))


# ---- What's due ------------------------------------------------------------


def test_due_is_a_playable_audio_link_not_yet_read(
    cue: models.Cue, version: models.CueVersion
) -> None:
    # The same link on another version is read once.
    factories.CueVersionFactory.create(cue=cue, label="v2", audio_link=AUDIO)
    factories.CueVersionFactory.create(
        cue=cue, label="v3", audio_link="/Volumes/Bounces/1m01.wav"
    )
    factories.CueVersionFactory.create(cue=cue, label="v4", audio_link="")
    assert waveforms.due() == AUDIO
    # Asked for but not tried yet: still due.
    models.AudioWaveform.objects.create(link=AUDIO)
    assert waveforms.due() == AUDIO
    models.AudioWaveform.objects.filter(link=AUDIO).update(
        tried_at=timezone.now()
    )
    assert waveforms.due() is None
    del version


def test_nothing_due() -> None:
    assert waveforms.due() is None


# ---- Reading one -------------------------------------------------------------


def test_measure_keeps_the_waveform(
    dropbox: responses.RequestsMock, version: models.CueVersion
) -> None:
    dropbox.add(responses.GET, CONTENT, body=_wav(3.0))
    found = waveforms.measure(AUDIO, client=waveforms.session())
    found.refresh_from_db()
    assert found.link == AUDIO and found.duration_ms == 3_000
    assert len(found.peaks) == 300
    assert max(found.peaks) == pytest.approx(128, abs=2)
    assert found.measured_at == found.tried_at == timezone.now()
    assert found.error == ""
    assert str(found) == f"Waveform of {AUDIO[:60]}"
    assert waveforms.due() is None
    del version


def test_measure_keeps_why_it_failed(
    dropbox: responses.RequestsMock, version: models.CueVersion
) -> None:
    _waveform()  # read before; the file has changed since
    dropbox.add(responses.GET, CONTENT, body=b"<html>not audio</html>")
    found = waveforms.measure(AUDIO, client=waveforms.session())
    found.refresh_from_db()
    assert found.error == waveforms.UNREADABLE
    assert found.peaks == [] and found.measured_at is None
    assert found.tried_at is not None
    assert models.AudioWaveform.objects.count() == 1
    del version


def test_a_link_that_doesnt_play_isnt_downloaded() -> None:
    with responses.RequestsMock() as mock:
        found = waveforms.measure(
            "/Volumes/Bounces/1m01.wav", client=waveforms.session()
        )
        assert not mock.calls
    assert found.error == waveforms.UNREACHABLE


def test_again_reads_it_again(version: models.CueVersion) -> None:
    _waveform(error="x", measured_at=None)
    assert waveforms.due() is None
    waveforms.again(AUDIO)
    assert waveforms.due() == AUDIO
    waveforms.again("never read")
    del version


def test_peaks_for() -> None:
    _waveform()
    assert waveforms.peaks_for(AUDIO) == [10, 200, 30]
    assert not waveforms.peaks_for("")
    assert not waveforms.peaks_for(OTHER)
    _waveform(OTHER, peaks=[], measured_at=None, error="x")
    assert not waveforms.peaks_for(OTHER)


def test_status() -> None:
    assert waveforms.status(AUDIO) == "waiting"
    models.AudioWaveform.objects.create(link=AUDIO)
    assert waveforms.status(AUDIO) == "waiting"
    models.AudioWaveform.objects.filter(link=AUDIO).delete()
    _waveform()
    assert waveforms.status(AUDIO) == "ready"
    _waveform(OTHER, measured_at=None, error=waveforms.TOO_LARGE)
    assert waveforms.status(OTHER) == waveforms.TOO_LARGE


def test_prune_forgets_links_no_version_uses(
    version: models.CueVersion,
) -> None:
    _waveform()
    _waveform(OTHER)
    assert waveforms.prune() == 1
    assert list(
        models.AudioWaveform.objects.values_list("link", flat=True)
    ) == [AUDIO]
    version.audio_link = ""
    version.save()
    assert waveforms.prune() == 1
    assert not models.AudioWaveform.objects.exists()


def test_the_nightly_run_prunes(monkeypatch: pytest.MonkeyPatch) -> None:
    pruned: list[str] = []

    def prune() -> int:
        pruned.append("x")
        return 0

    monkeypatch.setattr(waveforms, "prune", prune)
    monkeypatch.setattr(updates, "check", lambda: None)
    maintenance.nightly(timezone.now())
    assert pruned == ["x"]


# ---- The loop -------------------------------------------------------------


class _OnePass(threading.Event):
    """Stops the loop the first time it waits."""

    def __init__(self) -> None:
        super().__init__()
        self.waits: list[float | None] = []

    def wait(self, timeout: float | None = None) -> bool:
        self.waits.append(timeout)
        self.set()
        return True


def test_run_reads_everything_waiting_then_waits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queue = iter([AUDIO, OTHER, None])
    read: list[str] = []
    monkeypatch.setattr(waveforms, "due", lambda: next(queue))
    monkeypatch.setattr(
        waveforms, "measure", lambda link, client: read.append(link)
    )
    stop = _OnePass()
    waveforms.run(stop, interval=2.5)
    assert read == [AUDIO, OTHER]
    assert stop.waits == [2.5]


def test_run_logs_a_failure_and_keeps_going(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken() -> None:
        raise RuntimeError("database is locked")

    monkeypatch.setattr(waveforms, "due", broken)
    stop = _OnePass()
    with caplog.at_level(logging.ERROR, logger=waveforms.__name__):
        waveforms.run(stop)
    assert "reading an audio waveform failed" in caplog.text
    assert stop.waits == [waveforms.INTERVAL]


def test_run_stops_at_once_when_asked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(waveforms, "due", lambda: calls.append("due"))
    stop = threading.Event()
    stop.set()
    waveforms.run(stop)
    assert not calls


# ---- The pages ------------------------------------------------------------


def test_the_review_page_draws_the_waveform(
    link: models.ReviewLink, version: models.CueVersion
) -> None:
    waiting = guest().get(page_url(link))
    assert waiting.context["audio_wave"] == []
    assert "review-audio-wave" not in waiting.content.decode()
    _waveform()
    page = guest().get(page_url(link))
    assert page.context["audio_wave"] == [10, 200, 30]
    html = page.content.decode()
    assert 'id="review-audio-peaks"' in html and "[10, 200, 30]" in html
    assert '<canvas class="review-scrub__wave"' in html
    assert "review-scrub--wave" in html
    del version


def test_no_audio_no_waveform(
    link: models.ReviewLink, version: models.CueVersion
) -> None:
    _waveform("/Volumes/Bounces/1m01.wav")
    version.audio_link = "/Volumes/Bounces/1m01.wav"
    version.save()
    assert guest().get(page_url(link)).context["audio_wave"] == []


@pytest.mark.parametrize(
    ("fields", "said"),
    [
        (None, "Its waveform appears in a minute or so."),
        ({}, "Its waveform is ready."),
        (
            {"measured_at": None, "error": waveforms.UNREACHABLE},
            "No waveform: Dropbox didn&#x27;t send the file.",
        ),
    ],
)
def test_the_cue_page_says_how_the_waveform_is(
    role_client: Callable[[Role], Client],
    cue: models.Cue,
    version: models.CueVersion,
    link: models.ReviewLink,
    fields: dict[str, object] | None,
    said: str,
) -> None:
    del link
    if fields is not None:
        _waveform(AUDIO, **fields)
    panel = role_client(Role.EDITOR).get(panel_url(cue), headers=HX)
    assert panel.context["audio_wave"] in (
        "waiting",
        "ready",
        waveforms.UNREACHABLE,
    )
    assert said in panel.content.decode()
    del version


def test_the_cue_page_says_nothing_without_a_dropbox_audio_link(
    role_client: Callable[[Role], Client],
    cue: models.Cue,
    link: models.ReviewLink,
) -> None:
    del link
    panel = role_client(Role.EDITOR).get(panel_url(cue), headers=HX)
    assert panel.context["audio_wave"] == ""
    assert "waveform" not in panel.content.decode().lower()
