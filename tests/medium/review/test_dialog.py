"""The grid's Review dialog: the cue page's Review section, on its own."""

from collections.abc import Callable
import json

from django.test import Client
from django.urls import reverse
import pytest

from accounts.models import Role
from cues import models
from tests import factories
from tests.medium.review.setup import FILE_LINK
from tests.medium.review.setup import HX
from tests.medium.review.setup import page_url

pytestmark = pytest.mark.django_db

AUDIO_LINK = "https://www.dropbox.com/scl/fi/def/1m01_v1_2mx.wav?rlkey=j&dl=0"


def _get(client: Client, cue: models.Cue) -> str:
    response = client.get(
        reverse("cues:review_dialog", args=[cue.pk]), headers=HX
    )
    assert response.status_code == 200
    return response.content.decode()


def test_an_editor_sees_and_changes_everything(
    role_client: Callable[[Role], Client],
    cue: models.Cue,
    link: models.ReviewLink,
) -> None:
    page = _get(role_client(Role.EDITOR), cue)
    assert "Review: 1m01 Main Title" in page
    assert f"http://testserver{page_url(link)}" in page
    for name in (
        "version-file_link",
        "version-audio_link",
        "password",
        "expires_on",
        "video_start",
        "comments_open",
    ):
        assert f'name="{name}"' in page
    assert "Revoke Link" in page and "Not opened yet" in page


def test_a_cue_without_a_link_offers_one(
    role_client: Callable[[Role], Client], cue: models.Cue
) -> None:
    page = _get(role_client(Role.EDITOR), cue)
    assert "Make a Review Link" in page
    assert not models.ReviewLink.objects.exists()  # looking makes nothing


def test_it_shows_the_current_version(
    role_client: Callable[[Role], Client], cue: models.Cue
) -> None:
    v2 = factories.CueVersionFactory.create(cue=cue, label="v2")
    cue.current_version = v2
    cue.save()
    page = _get(role_client(Role.EDITOR), cue)
    assert f"/versions/{v2.pk}/fields/file_link/" in page
    assert FILE_LINK.split("?", maxsplit=1)[0] not in page


def test_a_save_there_leaves_out_the_cue_pages_parts(
    role_client: Callable[[Role], Client], cue: models.Cue
) -> None:
    editor = role_client(Role.EDITOR)
    version = cue.versions.get()
    url = reverse("cues:version_field", args=[version.pk, "audio_link"])

    def save(**extra: str) -> tuple[str, dict[str, bool]]:
        cue.refresh_from_db()
        response = editor.post(
            url,
            {
                "version-audio_link": AUDIO_LINK,
                "updated_at": cue.updated_at.isoformat(),
                **extra,
            },
            headers=HX,
        )
        return response.content.decode(), json.loads(response["HX-Trigger"])

    page, events = save(dialog="1")
    assert 'id="cue-updated-at"' in page and 'id="cue-heading"' not in page
    assert 'id="cue-versions"' not in page
    assert events == {"cues:changed": True, "cues:saved": True}
    version.refresh_from_db()
    assert version.audio_link == AUDIO_LINK
    page, events = save()
    assert 'id="cue-heading"' in page and 'id="cue-versions"' in page
    assert events == {"cues:changed": True}


def test_a_cue_without_versions(
    role_client: Callable[[Role], Client], cue: models.Cue
) -> None:
    bare = factories.CueFactory.create(project=cue.project, number="1m02")
    page = _get(role_client(Role.EDITOR), bare)
    assert "No versions yet" in page and "version-file_link" not in page


def test_a_viewer_reads_it(
    role_client: Callable[[Role], Client],
    cue: models.Cue,
    link: models.ReviewLink,
) -> None:
    page = _get(role_client(Role.VIEWER), cue)
    assert link.token in page and "1m01_v1.mp4" in page
    assert 'name="version-file_link"' not in page
    assert 'name="password"' not in page and "Revoke Link" not in page


def test_a_direct_visit_goes_to_the_cue_page(
    role_client: Callable[[Role], Client], cue: models.Cue
) -> None:
    response = role_client(Role.EDITOR).get(
        reverse("cues:review_dialog", args=[cue.pk])
    )
    assert response.status_code == 302
    assert response["Location"].endswith(f"/cues/{cue.pk}/#group-review")
