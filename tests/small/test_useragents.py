"""Describing a browser and device from a User-Agent header."""

import pytest

from cues import useragents

_MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15"
_IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit"
_WINDOWS = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
_ANDROID = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36"
_TABLET = "Mozilla/5.0 (Linux; Android 14; SM-X710) AppleWebKit/537.36"


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("", ""),
        ("   ", ""),
        (
            f"{_MAC} (KHTML, like Gecko) Version/18.1 Safari/605.1.15",
            "Safari on Mac",
        ),
        (
            f"{_MAC} (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
            "Chrome on Mac",
        ),
        (
            f"{_WINDOWS} (KHTML, like Gecko) Chrome/131.0 Safari/537.36 "
            "Edg/131.0",
            "Edge on Windows",
        ),
        (
            f"{_WINDOWS} (KHTML, like Gecko) Chrome/131.0 Safari/537.36 "
            "OPR/115.0",
            "Opera on Windows",
        ),
        (
            "Mozilla/5.0 (Windows NT 10.0; rv:133.0) Gecko/20100101 "
            "Firefox/133.0",
            "Firefox on Windows",
        ),
        (
            f"{_IPHONE} (KHTML, like Gecko) Version/18.1 Mobile/15E148 "
            "Safari/604.1",
            "Safari on iPhone",
        ),
        (
            f"{_IPHONE} (KHTML, like Gecko) CriOS/131.0 Mobile/15E148 "
            "Safari/604.1",
            "Chrome on iPhone",
        ),
        (
            f"{_IPHONE} (KHTML, like Gecko) FxiOS/133.0 Mobile/15E148 "
            "Safari/605.1.15",
            "Firefox on iPhone",
        ),
        (
            f"{_IPHONE} (KHTML, like Gecko) GSA/340.0 Mobile/15E148 "
            "Safari/604.1",
            "Google App on iPhone",
        ),
        (
            f"{_IPHONE} (KHTML, like Gecko) Mobile/15E148 "
            "[FBAN/FBIOS;FBAV/490]",
            "Facebook App on iPhone",
        ),
        (
            f"{_IPHONE} (KHTML, like Gecko) Mobile/15E148 Instagram 350.0",
            "Instagram App on iPhone",
        ),
        (
            f"{_IPHONE} (KHTML, like Gecko) Mobile/15E148",
            "In-App Browser on iPhone",
        ),
        (
            "Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X) AppleWebKit "
            "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1",
            "Safari on iPad",
        ),
        (
            "Mozilla/5.0 (iPod touch; CPU iPhone OS 15_0 like Mac OS X)",
            "In-App Browser on iPod",
        ),
        (
            f"{_ANDROID} (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36",
            "Chrome on Android Phone",
        ),
        (
            f"{_ANDROID} (KHTML, like Gecko) SamsungBrowser/27.0 Chrome/125.0 "
            "Mobile Safari/537.36",
            "Samsung Internet on Android Phone",
        ),
        (
            f"{_TABLET} (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
            "Chrome on Android Tablet",
        ),
        (
            "Mozilla/5.0 (X11; CrOS x86_64 14541.0.0) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
            "Chrome on Chromebook",
        ),
        (
            "Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 "
            "Firefox/133.0",
            "Firefox on Linux",
        ),
        ("curl/8.7.1", "Browser"),
    ],
)
def test_describe(header: str, expected: str) -> None:
    assert useragents.describe(header) == expected


def test_a_mac_with_a_touch_screen_is_an_ipad() -> None:
    assert useragents.touched("Safari on Mac") == "Safari on iPad"
    assert useragents.touched("Safari on iPhone") == "Safari on iPhone"
    assert useragents.touched("") == ""
