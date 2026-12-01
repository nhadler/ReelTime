"""Waveforms for the review page's Audio Only player, read once per link.

When a version's Audio Link is a Dropbox file, the scheduler downloads
it once to a temporary file, reads it in blocks for the loudest moment
in each stretch, keeps about POINTS of them, and deletes the file. The
review page draws them under its slider. ReelTime never keeps or serves
the audio itself.
"""

from collections.abc import Callable, Iterator
import datetime
import logging
import tempfile
import threading
from typing import Any
import urllib.parse

from django.db import close_old_connections
from django.utils import timezone
import requests

from cues import models
from cues.services import review

_LOGGER = logging.getLogger(__name__)

# Points kept per file: more than any screen draws.
POINTS = 800
# The largest file read: about 25 minutes of 24-bit 48 kHz stereo WAV.
MAX_BYTES = 400 * 1024 * 1024
CHUNK = 1024 * 1024
TIMEOUT = 30  # seconds to connect, and between reads
MAX_SECONDS = 600  # for a whole download
MAX_REDIRECTS = 3
# How often the scheduler looks for links to read.
INTERVAL = 10.0
# Hosts a Dropbox link, or its redirects, may lead to.
_HOSTS = ("dropbox.com", "dropboxusercontent.com")
# Seconds of audio decoded at a time.
_BLOCK_SECONDS = 10

UNREADABLE = "Use MP3, WAV, AIFF or FLAC for a waveform."
TOO_LARGE = "The file is too large to read."
UNREACHABLE = "Dropbox didn't send the file."


class WaveformError(Exception):
    """The file couldn't be read; the message says why."""


def _allowed(url: str) -> bool:
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    return (
        parts.scheme == "https"
        and parts.netloc.lower() == host
        and any(host == name or host.endswith("." + name) for name in _HOSTS)
    )


def session() -> requests.Session:
    """A requests session that ignores proxy and .netrc settings."""
    made = requests.Session()
    made.trust_env = False
    return made


def download(
    url: str,
    into: Any,
    *,
    client: requests.Session,
    clock: Callable[[], datetime.datetime] = timezone.now,
) -> None:
    """Writes a Dropbox file into the open binary file `into`.

    Follows Dropbox's own redirects only, and stops at MAX_BYTES or
    MAX_SECONDS.

    Raises:
        WaveformError: The file didn't come, or is too large.
    """
    started = clock()
    for _ in range(MAX_REDIRECTS + 1):
        if not _allowed(url):
            raise WaveformError(UNREACHABLE)
        try:
            response = client.get(
                url, stream=True, allow_redirects=False, timeout=TIMEOUT
            )
        except requests.RequestException:
            raise WaveformError(UNREACHABLE) from None
        with response:
            if response.is_redirect:
                url = urllib.parse.urljoin(
                    url, response.headers.get("Location", "")
                )
                continue
            if response.status_code != 200:
                raise WaveformError(UNREACHABLE)
            if int(response.headers.get("Content-Length") or 0) > MAX_BYTES:
                raise WaveformError(TOO_LARGE)
            written = 0
            try:
                for chunk in response.iter_content(CHUNK):
                    written += len(chunk)
                    if written > MAX_BYTES:
                        raise WaveformError(TOO_LARGE)
                    if (clock() - started).total_seconds() > MAX_SECONDS:
                        raise WaveformError(UNREACHABLE)
                    into.write(chunk)
            except requests.RequestException:
                raise WaveformError(UNREACHABLE) from None
            into.flush()
            return
    raise WaveformError(UNREACHABLE)


def _blocks(sound: Any) -> Iterator[Any]:
    size = max(1, int(sound.samplerate) * _BLOCK_SECONDS)
    while True:
        block = sound.read(size, dtype="float32", always_2d=True)
        if len(block) == 0:
            return
        yield block


def read(path: str) -> tuple[int, list[int]]:
    """An audio file's length in milliseconds, and its waveform.

    The waveform is the loudest sample in each of POINTS evenly spaced
    stretches (fewer for a file under POINTS hundredths of a second),
    from 0 to 255.

    Raises:
        WaveformError: It isn't audio soundfile can read.
    """
    # Loaded here, not with the module: only the scheduler reads files,
    # and the web workers needn't carry them.
    import numpy as np  # pylint: disable=import-outside-toplevel
    import soundfile  # pylint: disable=import-outside-toplevel

    try:
        sound = soundfile.SoundFile(path)
    except (soundfile.LibsndfileError, RuntimeError, TypeError):
        raise WaveformError(UNREADABLE) from None
    with sound:
        rate = int(sound.samplerate)
        # The loudest sample in each hundredth of a second: small however
        # long the file (one per sample would be over 100 MB for ten
        # minutes).
        step = max(1, rate // 100)
        maxima: list[Any] = []
        frames = 0
        try:
            for block in _blocks(sound):
                frames += len(block)
                maxima.append(
                    np.maximum.reduceat(
                        np.abs(block).max(axis=1),
                        np.arange(0, len(block), step),
                    )
                )
        except (soundfile.LibsndfileError, RuntimeError):
            raise WaveformError(UNREADABLE) from None
    if not frames:
        raise WaveformError(UNREADABLE)
    levels = np.concatenate(maxima)
    # Evenly spaced along the file (array_split would give the first
    # points more of it than the last).
    count = min(POINTS, len(levels))
    starts = np.linspace(0, len(levels), count, endpoint=False).astype(int)
    peaks = [
        min(255, int(round(float(value) * 255)))
        for value in np.maximum.reduceat(levels, starts)
    ]
    return int(round(frames * 1000 / rate)), peaks


def due() -> str | None:
    """An Audio Link that plays but hasn't been read (or asked again)."""
    done = models.AudioWaveform.objects.filter(tried_at__isnull=False)
    links = (
        models.CueVersion.objects.exclude(audio_link="")
        .exclude(audio_link__in=done.values("link"))
        .values_list("audio_link", flat=True)
        .distinct()
    )
    return next((link for link in links if review.play_url(link)), None)


def measure(link: str, *, client: requests.Session) -> models.AudioWaveform:
    """Downloads and reads one link's file, and keeps what it found.

    A failure is kept as `error`; it's tried again only when asked
    (`again`).
    """
    values: dict[str, Any] = {"tried_at": timezone.now()}
    try:
        with tempfile.NamedTemporaryFile(suffix=".audio") as file:
            download(review.play_url(link), file, client=client)
            duration, peaks = read(file.name)
    except WaveformError as exc:
        values |= {"error": str(exc), "peaks": [], "measured_at": None}
    else:
        values |= {
            "peaks": peaks,
            "duration_ms": duration,
            "measured_at": timezone.now(),
            "error": "",
        }
    found, _ = models.AudioWaveform.objects.update_or_create(
        link=link, defaults=values
    )
    return found


def again(link: str) -> None:
    """Asks for a link's file to be read again."""
    models.AudioWaveform.objects.filter(link=link).delete()


def peaks_for(link: str) -> list[int]:
    """The waveform for an Audio Link, or [] while there's none."""
    if not link:
        return []
    found = (
        models.AudioWaveform.objects.filter(link=link)
        .values_list("peaks", flat=True)
        .first()
    )
    return list(found or [])


def status(link: str) -> str:
    """For the cue page: "ready", "waiting", or why it failed."""
    found = models.AudioWaveform.objects.filter(link=link).first()
    if found is None or found.tried_at is None:
        return "waiting"
    return "ready" if found.measured_at else found.error


def prune() -> int:
    """Forgets waveforms no version's Audio Link uses; how many."""
    used = models.CueVersion.objects.exclude(audio_link="").values("audio_link")
    deleted, _ = models.AudioWaveform.objects.exclude(link__in=used).delete()
    return deleted


def run(stop: threading.Event, interval: float = INTERVAL) -> None:
    """Reads waiting links, one at a time, until `stop` is set."""
    client = session()
    while not stop.is_set():
        close_old_connections()
        try:
            link = due()
            if link is not None:
                measure(link, client=client)
                continue  # straight on to the next one
        except Exception:  # pylint: disable=broad-exception-caught
            # Keep going; the next pass may succeed.
            _LOGGER.exception("reading an audio waveform failed")
        stop.wait(interval)
    close_old_connections()
