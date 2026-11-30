"""What a visitor's browser and device are, from its User-Agent header.

Only a short description is kept ("Safari on iPhone"), never the header
itself. iPads ask for desktop pages and say they're Macs; the review
page says when a "Mac" has a touch screen, and touched() makes it an
iPad.
"""

import re

# Browsers that name another engine too come first: Edge and Opera say
# Chrome, Chrome says Safari, and the browsers on an iPhone say Safari.
_BROWSERS = (
    (re.compile(r"\b(?:Edg|EdgA|EdgiOS)/"), "Edge"),
    (re.compile(r"\b(?:OPR|OPiOS)/"), "Opera"),
    (re.compile(r"\bSamsungBrowser/"), "Samsung Internet"),
    (re.compile(r"\b(?:Firefox|FxiOS)/"), "Firefox"),
    (re.compile(r"\b(?:FBAN|FBAV)/"), "Facebook App"),
    (re.compile(r"\bInstagram\b"), "Instagram App"),
    (re.compile(r"\bGSA/"), "Google App"),
    (re.compile(r"\b(?:CriOS|Chrome)/"), "Chrome"),
    (re.compile(r"\bVersion/[\d.]+.*\bSafari/"), "Safari"),
)

_DEVICES = (
    ("iPad", "iPad"),
    # An iPod says "iPhone OS" too.
    ("iPod", "iPod"),
    ("iPhone", "iPhone"),
    ("CrOS", "Chromebook"),
    ("Macintosh", "Mac"),
    ("Windows", "Windows"),
)


def describe(header: str) -> str:
    """'Safari on iPhone', 'Chrome on Windows', or '' with no header.

    A browser it doesn't know is "Browser"; an app's own web view on an
    iPhone or iPad (no Safari in its header) is "In-App Browser".
    """
    header = header.strip()
    if not header:
        return ""
    device = _device(header)
    browser = next(
        (name for pattern, name in _BROWSERS if pattern.search(header)), ""
    )
    if not browser:
        apple = device in {"iPhone", "iPad", "iPod"}
        browser = "In-App Browser" if apple else "Browser"
    return f"{browser} on {device}" if device else browser


def touched(description: str) -> str:
    """A "Mac" with a touch screen is an iPad."""
    if description.endswith(" on Mac"):
        return description.removesuffix(" on Mac") + " on iPad"
    return description


def _device(header: str) -> str:
    if "Android" in header:
        return "Android Phone" if "Mobile" in header else "Android Tablet"
    for token, name in _DEVICES:
        if token in header:
            return name
    if "Linux" in header:
        return "Linux"
    return ""
