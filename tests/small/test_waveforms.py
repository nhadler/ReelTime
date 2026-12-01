"""Audio Link waveforms without the database (cues.services.waveforms).

Dropbox is faked with `responses` or a stand-in client, and audio files
are written to a temporary folder.
"""

from collections.abc import Iterator
import datetime
import io
import pathlib
from typing import Any

import numpy as np
import pytest
import requests
import responses
import soundfile

from cues.services import waveforms

PLAY = "https://www.dropbox.com/scl/fi/abc/Theme.wav?rlkey=k&raw=1"
CONTENT = "https://uc1.dl.dropboxusercontent.com/cd/0/inline/Theme.wav"
RATE = 8_000


def test_the_session_ignores_the_environment() -> None:
    assert waveforms.session().trust_env is False


# ---- Downloading -----------------------------------------------------------


@pytest.fixture(name="dropbox")
def fixture_dropbox() -> Iterator[responses.RequestsMock]:
    with responses.RequestsMock() as mock:
        yield mock


def _redirect(mock: responses.RequestsMock, url: str, to: str) -> None:
    mock.add(responses.GET, url, status=302, headers={"Location": to})


def _download(url: str = PLAY, **kwargs: Any) -> bytes:
    into = io.BytesIO()
    waveforms.download(url, into, client=waveforms.session(), **kwargs)
    return into.getvalue()


def test_download_follows_dropboxs_redirect(
    dropbox: responses.RequestsMock,
) -> None:
    _redirect(dropbox, PLAY, CONTENT)
    dropbox.add(responses.GET, CONTENT, body=b"RIFF....")
    assert _download() == b"RIFF...."


def test_download_follows_a_relative_redirect(
    dropbox: responses.RequestsMock,
) -> None:
    _redirect(dropbox, PLAY, "/scl/fi/abc/Other.wav")
    dropbox.add(
        responses.GET,
        "https://www.dropbox.com/scl/fi/abc/Other.wav",
        body=b"data",
    )
    assert _download() == b"data"


def test_dropbox_itself_is_allowed(dropbox: responses.RequestsMock) -> None:
    dropbox.add(responses.GET, "https://dropbox.com/s/a/b.wav", body=b"x")
    assert _download("https://dropbox.com/s/a/b.wav") == b"x"


@pytest.mark.parametrize(
    "elsewhere",
    [
        "https://evil.example/Theme.wav",
        "https://dropbox.com.evil.example/x",
        "https://evildropbox.com/x",
        "http://uc1.dl.dropboxusercontent.com/x",
        "https://uc1.dl.dropboxusercontent.com:8443/x",
        "https://user:pw@uc1.dl.dropboxusercontent.com/x",
        "file:///etc/passwd",
    ],
)
def test_download_refuses_redirects_off_dropbox(
    dropbox: responses.RequestsMock, elsewhere: str
) -> None:
    _redirect(dropbox, PLAY, elsewhere)
    with pytest.raises(waveforms.WaveformError, match="didn't send"):
        _download()
    assert len(dropbox.calls) == 1


@pytest.mark.parametrize(
    "url",
    [
        "",
        "https://example.com/Theme.wav",
        "http://www.dropbox.com/scl/fi/abc/Theme.wav",
        "https://127.0.0.1/x",
    ],
)
def test_download_refuses_other_hosts_without_asking(url: str) -> None:
    with responses.RequestsMock() as mock:
        with pytest.raises(waveforms.WaveformError):
            _download(url)
        assert not mock.calls


def test_download_gives_up_after_a_few_redirects(
    dropbox: responses.RequestsMock,
) -> None:
    hops = [f"https://www.dropbox.com/s/a/{n}.wav" for n in range(5)]
    for here, there in zip(hops, hops[1:], strict=False):
        _redirect(dropbox, here, there)
    with pytest.raises(waveforms.WaveformError, match="didn't send"):
        _download(hops[0])
    assert len(dropbox.calls) == waveforms.MAX_REDIRECTS + 1


def test_a_redirect_without_a_location(
    dropbox: responses.RequestsMock,
) -> None:
    dropbox.add(responses.GET, PLAY, status=302)
    with pytest.raises(waveforms.WaveformError):
        _download()


@pytest.mark.parametrize("status", [403, 404, 500, 204])
def test_download_refuses_other_answers(
    dropbox: responses.RequestsMock, status: int
) -> None:
    dropbox.add(responses.GET, PLAY, status=status)
    with pytest.raises(waveforms.WaveformError, match="didn't send"):
        _download()


def test_download_survives_a_lost_connection(
    dropbox: responses.RequestsMock,
) -> None:
    dropbox.add(responses.GET, PLAY, body=requests.ConnectionError("down"))
    with pytest.raises(waveforms.WaveformError, match="didn't send"):
        _download()


def test_download_refuses_a_file_said_to_be_too_large(
    dropbox: responses.RequestsMock,
) -> None:
    dropbox.add(
        responses.GET,
        PLAY,
        body=b"x",
        headers={"Content-Length": str(waveforms.MAX_BYTES + 1)},
        auto_calculate_content_length=False,
    )
    with pytest.raises(waveforms.WaveformError, match="too large"):
        _download()


class _Response:
    """A streamed answer whose chunks are given, for limits mid-download."""

    is_redirect = False
    status_code = 200

    def __init__(self, chunks: list[bytes | Exception]) -> None:
        self.headers: dict[str, str] = {}
        self._chunks = chunks

    def __enter__(self) -> "_Response":
        return self

    def __exit__(self, *args: object) -> None:
        del args

    def iter_content(self, size: int) -> Iterator[bytes]:
        assert size == waveforms.CHUNK
        for chunk in self._chunks:
            if isinstance(chunk, Exception):
                raise chunk
            yield chunk


class _Client:
    def __init__(self, response: _Response) -> None:
        self.response = response

    def get(self, url: str, **kwargs: Any) -> _Response:
        assert kwargs == {
            "stream": True,
            "allow_redirects": False,
            "timeout": waveforms.TIMEOUT,
        }
        del url
        return self.response


def _stream(chunks: list[bytes | Exception], **kwargs: Any) -> bytes:
    into = io.BytesIO()
    client: Any = _Client(_Response(chunks))
    waveforms.download(PLAY, into, client=client, **kwargs)
    return into.getvalue()


def test_download_stops_a_stream_that_grows_too_large(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(waveforms, "MAX_BYTES", 10)
    assert _stream([b"12345", b"67890"]) == b"1234567890"
    with pytest.raises(waveforms.WaveformError, match="too large"):
        _stream([b"12345", b"67890", b"1"])


def test_download_survives_a_stream_that_breaks() -> None:
    broken = requests.exceptions.ChunkedEncodingError("cut off")
    with pytest.raises(waveforms.WaveformError, match="didn't send"):
        _stream([b"123", broken])


def test_download_stops_after_max_seconds() -> None:
    start = datetime.datetime(2026, 11, 30, tzinfo=datetime.UTC)
    times = iter(
        [
            start,
            start + datetime.timedelta(seconds=waveforms.MAX_SECONDS),
            start + datetime.timedelta(seconds=waveforms.MAX_SECONDS + 1),
        ]
    )
    with pytest.raises(waveforms.WaveformError, match="didn't send"):
        _stream([b"a", b"b", b"c"], clock=lambda: next(times))


# ---- Reading -----------------------------------------------------------------


def _write(
    folder: pathlib.Path,
    data: np.ndarray,
    fmt: str = "WAV",
    rate: int = RATE,
    **kwargs: Any,
) -> str:
    path = folder / f"sound.{fmt.lower()}"
    soundfile.write(path, data, rate, format=fmt, **kwargs)
    return str(path)


def _ramp(seconds: float, channels: int = 2, rate: int = RATE) -> np.ndarray:
    """Quiet for the first half, then loud (in the second channel)."""
    frames = int(seconds * rate)
    level = np.where(np.arange(frames) < frames // 2, 0.1, 0.8)
    data = np.zeros((frames, channels))
    data[:, -1] = level * np.sin(np.arange(frames) * 0.3)
    return data


@pytest.mark.parametrize("fmt", ["WAV", "FLAC", "MP3", "AIFF"])
def test_read_a_file(tmp_path: pathlib.Path, fmt: str) -> None:
    rate = 44_100 if fmt == "MP3" else RATE
    duration, peaks = waveforms.read(
        _write(tmp_path, _ramp(20.0, rate=rate), fmt, rate)
    )
    assert duration == pytest.approx(20_000, abs=100)
    assert len(peaks) == waveforms.POINTS
    assert all(0 <= value <= 255 for value in peaks)
    assert max(peaks[:390]) < 40 < min(peaks[410:])
    assert max(peaks) == pytest.approx(204, abs=8)


def test_points_are_spread_evenly(tmp_path: pathlib.Path) -> None:
    # 12 s is 1,200 hundredths: 800 points take 1 or 2 of them each, and
    # the loud last second shows in the last 1/12 of the points.
    data = np.zeros((12 * RATE, 1))
    data[11 * RATE :, 0] = 0.5
    duration, peaks = waveforms.read(_write(tmp_path, data))
    assert duration == 12_000
    loud = [i for i, value in enumerate(peaks) if value]
    assert loud[0] == pytest.approx(800 * 11 / 12, abs=1)
    assert loud[-1] == 799


def test_a_short_file_has_one_point_per_hundredth(
    tmp_path: pathlib.Path,
) -> None:
    duration, peaks = waveforms.read(_write(tmp_path, _ramp(0.5, 1)))
    assert duration == 500
    assert len(peaks) == 50


def test_a_tiny_file_has_one_point(tmp_path: pathlib.Path) -> None:
    duration, peaks = waveforms.read(_write(tmp_path, np.full((10, 1), 0.5)))
    assert duration == 1
    assert peaks == [128]


def test_a_full_scale_file_peaks_at_255(tmp_path: pathlib.Path) -> None:
    data = np.full((RATE, 1), 1.0)
    _, peaks = waveforms.read(_write(tmp_path, data, subtype="FLOAT"))
    assert set(peaks) == {255}


def test_silence(tmp_path: pathlib.Path) -> None:
    _, peaks = waveforms.read(_write(tmp_path, np.zeros((RATE * 2, 2))))
    assert set(peaks) == {0}


def test_a_very_low_rate(tmp_path: pathlib.Path) -> None:
    # Under 100 samples a second: one per sample.
    duration, peaks = waveforms.read(
        _write(tmp_path, np.full((50, 1), 0.5), rate=50)
    )
    assert duration == 1_000 and len(peaks) == 50


def test_a_file_read_in_several_blocks(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path, _ramp(5.55, 6))
    whole = waveforms.read(path)
    monkeypatch.setattr(waveforms, "_BLOCK_SECONDS", 1)
    assert waveforms.read(path)[0] == 5_550
    assert len(waveforms.read(path)[1]) == len(whole[1])


def test_a_file_that_isnt_audio(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "notes.txt"
    path.write_text("not audio at all")
    with pytest.raises(waveforms.WaveformError, match="MP3, WAV"):
        waveforms.read(str(path))
    with pytest.raises(waveforms.WaveformError):
        waveforms.read(str(tmp_path / "missing.wav"))


def test_an_empty_file(tmp_path: pathlib.Path) -> None:
    with pytest.raises(waveforms.WaveformError, match="MP3, WAV"):
        waveforms.read(_write(tmp_path, np.zeros((0, 2))))


def test_a_file_that_breaks_while_reading(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(sound: object) -> Iterator[np.ndarray]:
        del sound
        yield np.zeros((10, 2), dtype=np.float32)
        raise RuntimeError("Internal psf_fseek() failed.")

    monkeypatch.setattr(waveforms, "_blocks", broken)
    with pytest.raises(waveforms.WaveformError, match="MP3, WAV"):
        waveforms.read(_write(tmp_path, _ramp(1.0)))
