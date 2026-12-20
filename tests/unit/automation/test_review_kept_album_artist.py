"""Verification probe (0.8.65, Review comparisons, after the fixes): the album artist a row
shows against the album artist Apply writes. The synthetic UAT seed only."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.automation.test_v0720_credits_and_lookalikes import (
    _LOOKALIKE_TAGS,
    _TYPOGRAPHIC_TITLE,
    _retag,
)

from beatneat.application.review_rows import review_field_pairs
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.models import IdentificationCandidateModel


def test_apply_writes_the_album_artist_the_row_shows_when_the_artist_is_kept(
    tmp_path: Path,
) -> None:
    """The owner keeps the Artist, Album and Title rows of a file whose artist and album
    artist hold a look-alike character. The Album artist row then shows no change (it follows
    the kept artist), so it offers no Keep box. Apply must not change the album artist."""

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-rv2-album-artist")
    service = AutomationService.open(seeded.app_paths)
    path = seeded.source_path
    try:
        _retag(service, path, title=_TYPOGRAPHIC_TITLE, **_LOOKALIKE_TAGS)
        item = service._review_queue_item(path)
        assert item is not None
        service.approve(
            path, item.top_candidate_id, lock_title=True, lock_artist=True, lock_album=True
        )
        approved = service._review_queue_item(path)
        assert approved is not None
        shown = {name: (before, after) for name, before, after in review_field_pairs(approved)}
        preview = service.preview_review_apply(path, item.top_candidate_id)
    finally:
        service.close()
    before, after = shown["album_artist"]
    written = preview["manifest"]["managed_values"]["album_artist"]
    assert before == _LOOKALIKE_TAGS["album_artist"]
    # What every Review surface shows for the Album artist row is what Apply writes.
    assert written == after, (before, after, written)


@pytest.mark.parametrize(
    ("artist", "researched", "expected"),
    [
        ("Northern Lights", "Various Artists", "Various Artists"),
        ("Northern Lights", "Northern Lights & Western Skies", "Northern Lights & Western Skies"),
        ("Winter Benefit", None, "Various Artists"),
    ],
    ids=["various-artists-original", "joint-credit", "charity-ensemble"],
)
def test_keeping_an_artist_preserves_the_credited_release_album_artist(
    tmp_path: Path, artist: str, researched: str | None, expected: str
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-album-artist")
    service = AutomationService.open(seeded.app_paths)
    song = seeded.source_path
    try:
        service.update_settings({"album_choice_charity_ensemble_names": "Winter Benefit"})
        _retag(service, song, artist=artist, album_artist=artist, album="Small Hours")
        with service.session_factory.begin() as session:
            candidate = session.get(IdentificationCandidateModel, seeded.candidate_id)
            assert candidate is not None
            candidate.album = "Small Hours"
            candidate.album_artist = researched
            # This synthetic release has no conflicting artist-album catalog evidence.
            candidate.provider_release_id = None
        service.approve(song, seeded.candidate_id, lock_artist=True, lock_filename=True)
        approved = service._review_queue_item(song)
        assert approved is not None
        shown = dict((name, after) for name, _before, after in review_field_pairs(approved))
        preview = service.preview_review_apply(song, seeded.candidate_id)
    finally:
        service.close()
    assert shown["album_artist"] == expected
    assert preview["manifest"]["managed_values"]["album_artist"] == expected
