"""v0.7.31 Full Auto: a title crediting the act in brackets is a cover's sign under another act.

Example (a strong-tier row; Full Auto would have written artist, album and date):
"Kenny G - Forever In Love.mp3" in "Billboard Top 100 of 1993", tagged Todd Nystrom & Spectrum
"Forever In Love (Kenny G)" on "The Look Of Love: Music For Your Wedding" (1994-02-10), proposed
Kenny G "Forever in Love" on "Breathless" (1992). The bracket names the original act; the tag
artist is the act that covered it. v0.7.28 exempted any tag title crediting the proposed act in
brackets ("Rhythm Is A Dancer (Snap!)"). Since 0.7.31 that holds only when the artist tag names no
act at all; with a real act there, the fingerprint decides. Everything runs on the synthetic UAT
seed and never touches a provider.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from beatneat.application.proposal_quality import (
    filename_names_another_act_than_tags,
    tag_artist_names_no_act,
    tags_name_another_act,
)
from beatneat.application.release_policy import FINGERPRINT_LEAD_SOURCE
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.repositories import normalize_path

_CANONICAL = (
    "Deep Research used filename, MusicBrainz indexed search, canonical recording data and "
    "original-release chronology (original-album verification v18; precision-guards policy v1). "
    "Human review remains required."
)
_FINGERPRINT_CONFIRMED = _CANONICAL.replace(
    "Deep Research used", f"Deep Research used {FINGERPRINT_LEAD_SOURCE},"
)
_KENNY_G = Path("M:/Billboard Top 100 of 1993/Kenny G - Forever In Love.mp3")
_COVER_TAGS = ("Todd Nystrom & Spectrum", "Forever In Love (Kenny G)")


def test_a_real_act_with_the_proposed_act_in_brackets_is_another_act() -> None:
    assert tags_name_another_act(*_COVER_TAGS[:1], "Kenny G", tag_title=_COVER_TAGS[1])
    assert filename_names_another_act_than_tags(
        _KENNY_G,
        tag_artist=_COVER_TAGS[0],
        tag_title=_COVER_TAGS[1],
        proposed_artist="Kenny G",
        proposed_title="Forever in Love",
    )
    # A mixtape's and a megamix's artist tags are real acts too, so the fingerprint
    # decides those as well.
    assert tags_name_another_act(
        "Navi Redd", "The Proclaimers", tag_title="I'm Gonna Be (500 Miles) (The Proclaimers)"
    )


@pytest.mark.parametrize(
    "tag_artist",
    [None, "", "Various Artists", "Unknown Artist", "[Unknown]", "DJ Upload", "www.example.com"],
)
def test_a_tag_naming_no_act_is_still_no_disagreement(tag_artist: str | None) -> None:
    assert tag_artist_names_no_act(tag_artist)
    assert not tags_name_another_act(tag_artist, "Snap!", tag_title="Rhythm Is A Dancer (Snap!)")


@pytest.mark.parametrize(
    "tag_artist", ["Todd Nystrom & Spectrum", "Navi Redd", "Dash Rip Rock", "The Free Movement"]
)
def test_real_acts_are_acts(tag_artist: str) -> None:
    assert not tag_artist_names_no_act(tag_artist)


def _seed(
    tmp_path: Path,
    name: str,
    filename: str,
    *,
    tags: tuple[str | None, str],
    proposal: tuple[str, str],
    album: str = "The Look Of Love: Music For Your Wedding",
    summary: str = _CANONICAL,
) -> tuple[Path, AutomationService]:
    """The seed's file as ``filename``, tagged ``tags`` (artist, title), proposed ``proposal``."""

    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    service = AutomationService.open(seeded.app_paths)
    settings = service._settings().model_copy(
        update={"full_auto_moderate_evidence": "apply_confident_fields"}
    )
    service._settings = lambda: settings  # type: ignore[method-assign]
    renamed = seeded.source_path.with_name(filename)
    seeded.source_path.rename(renamed)
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        candidate = session.scalar(select(IdentificationCandidateModel))
        assert inventory is not None and candidate is not None
        inventory.path = str(renamed)
        inventory.normalized_path = normalize_path(renamed)
        inventory.filename = renamed.name
        inventory.artist, inventory.title = tags
        inventory.album = album
        inventory.album_artist = None
        inventory.date = "1994-02-10"
        candidate.provider = "musicbrainz-deep-research"
        candidate.provider_recording_id = "recording-id"
        candidate.provider_release_id = "release-id"
        candidate.release_group_id = "release-group-id"
        candidate.artist, candidate.title = proposal
        candidate.album = "Canonical Original Album"
        candidate.release_date = "1992-03-17"
        candidate.original_release_date = "1992-03-17"
        candidate.edition = "US \N{MIDDLE DOT} Official"
        candidate.recording_confidence_score = 0.99
        candidate.release_confidence_score = 0.49
        candidate.confidence_score = 0.99
        candidate.composer = None
        candidate.query_summary = summary
        candidate.status = "proposed"
        inventory.review_state = "required"
        inventory.provider_lookup_state = "completed"
        inventory.current_identification_run_id = candidate.identification_run_id
    return renamed, service


def _select(path: Path, service: AutomationService) -> tuple[Any, dict[str, Any] | None]:
    try:
        item, _release_preserved = service._full_auto_review_selection(path)
        outcome = None if item is not None else service._full_auto_expected_outcome(path)
    finally:
        service.close()
    return item, outcome


def test_full_auto_holds_kenny_g_tagged_as_a_cover(tmp_path: Path) -> None:
    path, service = _seed(
        tmp_path,
        "kenny-g",
        _KENNY_G.name,
        tags=_COVER_TAGS,
        proposal=("Kenny G", "Forever in Love"),
    )

    item, outcome = _select(path, service)

    assert item is None  # left for Review: nothing written, nothing renamed
    assert outcome is not None
    assert outcome["outcome"] == "manual_release_review"
    assert outcome["classification"] == {"reason": "filename_names_another_act_than_tags"}
    assert '"Todd Nystrom & Spectrum"' in outcome["message"]


def test_the_fingerprint_decides_kenny_g(tmp_path: Path) -> None:
    path, service = _seed(
        tmp_path,
        "kenny-g-fingerprint",
        _KENNY_G.name,
        tags=_COVER_TAGS,
        proposal=("Kenny G", "Forever in Love"),
        summary=_FINGERPRINT_CONFIRMED,
    )

    item, _outcome = _select(path, service)

    assert item is not None and item.review_state == "approved"


def test_a_source_label_with_the_act_in_brackets_still_passes(tmp_path: Path) -> None:
    path, service = _seed(
        tmp_path,
        "snap",
        "Snap - Rhythm Is a Dancer.mp3",
        tags=("DJ Upload", "Rhythm Is A Dancer (Snap!)"),
        proposal=("Snap!", "Rhythm Is a Dancer"),
        album="Megamix",
    )

    item, _outcome = _select(path, service)

    assert item is not None and item.review_state == "approved"
    assert item.proposed_album == "Canonical Original Album"
