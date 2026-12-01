"""Review links and the comments left on a cue's versions.

Re-exported from cues.models.
"""

from django.conf import settings
from django.db import models

from cues.model_base import Timestamped
from cues.model_base import _history


class ReviewLink(Timestamped):
    """A cue's review link: its bounces and comments, without signing in.

    Whoever holds the link watches the cue's versions whose File Link a
    browser can play, and comments on them. The token is kept as it is,
    so the link can be copied again later: it opens nothing this row and
    the cue's versions don't already hold. A password is kept hashed.

    Not tracked by history: revoking is final, and a deleted cue's link
    doesn't come back with the cue.
    """

    cue = models.OneToOneField(
        "cues.Cue", on_delete=models.CASCADE, related_name="review_link"
    )
    token = models.CharField(max_length=64, unique=True)
    # Django's password hash, or "" for a link without a password.
    password = models.CharField(max_length=255, blank=True)
    # The last day the link works, or None for no end.
    expires_on = models.DateField(null=True, blank=True)
    comments_open = models.BooleanField(default=True)
    # The timecode of the video's first frame, in frames, or None for
    # videos that start at their version's IN.
    video_start = models.PositiveIntegerField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    last_opened_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "review link"

    def __str__(self) -> str:
        """Returns the cue it reviews."""
        return f"Review link for {self.cue}"


class ReviewComment(Timestamped):
    """A comment on one version, from its review page.

    Either a note (on the whole version, at a frame of its video or on
    a stretch of it) or
    a reply to one. A note can be resolved once it's dealt with. Tracked
    by history, so resolving undoes, and a comment deleted on its own or
    with its version or cue comes back with undo.
    """

    version = models.ForeignKey(
        "cues.CueVersion",
        on_delete=models.CASCADE,
        related_name="review_comments",
    )
    # Frames from the video's first frame, or None for a comment on the
    # version as a whole. The timecode shown follows from it (the link's
    # Video Start, else the version's IN), so fixing those moves it.
    frame = models.PositiveIntegerField(null=True, blank=True)
    # The last frame of a note about a stretch of the video, which
    # starts at `frame`; None for a note about the one frame.
    end_frame = models.PositiveIntegerField(null=True, blank=True)
    # Whether a signed-in ReelTime user wrote it, rather than a guest.
    member = models.BooleanField(default=False)
    # The name shown: the guest's, or the user's when it was written.
    name = models.CharField(max_length=60)
    body = models.TextField()
    # The comment this one replies to; replies don't nest further and
    # have no frame of their own.
    parent = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="replies",
    )
    # When the note was dealt with, and who said so; replies have none.
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.CharField(max_length=60, blank=True)

    history = _history()

    class Meta:
        verbose_name = "review comment"
        ordering = ["created_at", "id"]

    def __str__(self) -> str:
        """Returns who commented on what."""
        return f"{self.name} on {self.version}"


class ReviewView(models.Model):
    """One visit to a version's review page: who watched, and how much.

    Made when the page opens, then kept up to date by the page while it
    stays open. A record, not tracked by history; it goes with its
    version.
    """

    version = models.ForeignKey(
        "cues.CueVersion",
        on_delete=models.CASCADE,
        related_name="review_views",
    )
    # What the page sends back to say which visit it is.
    key = models.CharField(max_length=32, unique=True)
    # The same for every visit from one browser, so a reload within the
    # half hour carries on its visit rather than starting another.
    browser = models.CharField(max_length=32)
    name = models.CharField(max_length=60)
    # Whether a signed-in ReelTime user watched, rather than a guest.
    member = models.BooleanField(default=False)
    started_at = models.DateTimeField()
    last_seen_at = models.DateTimeField()
    # Seconds the video or the audio actually played.
    played = models.PositiveIntegerField(default=0)
    # The furthest frame of the video reached, if any was.
    furthest = models.PositiveIntegerField(null=True, blank=True)
    # How many times each second of the video played, by its place from
    # the video's first second: replays count again.
    seconds = models.JSONField(default=list, blank=True)
    # Where the video was paused, in frames from its first, in order.
    pauses = models.JSONField(default=list, blank=True)
    # The video's length in seconds, as the page found it.
    length = models.PositiveIntegerField(null=True, blank=True)
    # The browser and device, e.g. "Safari on iPhone" (cues.useragents).
    device = models.CharField(max_length=60, blank=True)
    # What happened, in order: [kind, seconds into the visit, frame, and
    # for a skip the frame it went to]; kind is play, pause, seek or end.
    events = models.JSONField(default=list, blank=True)
    # The frame the video was last seen playing at: where they stopped.
    left = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        verbose_name = "review view"
        ordering = ["-started_at", "-id"]

    def __str__(self) -> str:
        """Returns who watched what."""
        return f"{self.name} watched {self.version}"


class AudioWaveform(models.Model):
    """A Dropbox audio file's waveform, read once, for the review page.

    Keyed by the link, not the version: a link used on several versions
    is read once, and versions (and their history) stay as they are. A
    record, made and filled by the scheduler (cues.services.waveforms).
    """

    # The Audio Link as it was pasted.
    link = models.CharField(max_length=1024, unique=True)
    # How loud each stretch is, from 0 to 255, evenly along the file.
    peaks = models.JSONField(default=list, blank=True)
    duration_ms = models.PositiveIntegerField(null=True, blank=True)
    measured_at = models.DateTimeField(null=True, blank=True)
    # Why it couldn't be read; tried again only when asked.
    error = models.CharField(max_length=200, blank=True)
    tried_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "audio waveform"

    def __str__(self) -> str:
        """Returns the link it's for."""
        return f"Waveform of {self.link[:60]}"
