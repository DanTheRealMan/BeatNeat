"""v0.7.5 confident-field approvals: moderate evidence writes what it proves and keeps the rest."""

from pathlib import Path

import pytest
from sqlalchemy import select

import beatneat.automation.service as automation_module
from beatneat.application.release_policy import CATALOG_DATE_CONFLICT_MARKER
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import inspect_media
from beatneat.automation.service import (
    AutomationService,
    _approved_album_artist,
    _full_auto_release_proof,
)
from beatneat.config import UserSettings
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.repositories import normalize_path

_CANONICAL = (
    "Deep Research used canonical recording data and original-release chronology "
    "(original-album verification v18; precision-guards policy v1). "
    "Human review remains required."
)


def _mode(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch, mode: str, **changes: object
) -> None:
    settings = service._settings().model_copy(
        update={"full_auto_moderate_evidence": mode, **changes}
    )
    monkeypatch.setattr(service, "_settings", lambda: settings)


def _seed(tmp_path: Path, name: str, **changes: object):
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    service = AutomationService.open(seeded.app_paths)
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        candidate = session.scalar(select(IdentificationCandidateModel))
        assert inventory is not None and candidate is not None
        inventory.title = "Synthetic Verified Titel"
        inventory.date = "2003"
        candidate.provider = "musicbrainz-deep-research"
        candidate.provider_recording_id = "recording-id"
        candidate.provider_release_id = "release-id"
        candidate.release_group_id = "release-group-id"
        candidate.title = "Synthetic Verified Title"
        candidate.artist = inventory.artist
        candidate.album = "Canonical Original Album"
        candidate.release_date = "1977-10-01"
        candidate.original_release_date = "1977-10-01"
        candidate.edition = "US · Official"
        candidate.recording_confidence_score = 0.98
        candidate.release_confidence_score = 0.49
        candidate.confidence_score = 0.98
        candidate.query_summary = _CANONICAL
        candidate.status = "proposed"
        inventory.review_state = "required"
        inventory.current_identification_run_id = candidate.identification_run_id
        for key, value in changes.items():
            target, field = key.split("__")
            setattr(inventory if target == "inventory" else candidate, field, value)
    return seeded, service


@pytest.mark.parametrize("mode", ["apply_confident_fields", "hold_track"])
def test_unproven_album_on_a_compilation_writes_only_the_confident_title(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    seeded, service = _seed(
        tmp_path,
        "v075-compilation",
        inventory__album="Now That's What I Call Music! 34",
        inventory__album_artist="Various Artists",
        candidate__album="Uncertain Provider Release",
        candidate__release_confidence_score=0.31,
    )
    try:
        # 0.7.69 (roadmap 8): by default the identity route never keeps a chart series album
        # ("Now That's What I Call..."); the track is left for Review.
        _mode(service, monkeypatch, mode)
        held, _ = service._full_auto_review_selection(seeded.source_path)
        decline = service._full_auto_decline_reasons().get(normalize_path(seeded.source_path))
        # The 0.7.5 confident-fields rule itself, with the 0.7.69 guard off.
        _mode(service, monkeypatch, mode, full_auto_hold_compilation_albums=False)
        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
        locked = [] if item is None else service._full_auto_locked_fields(item)
    finally:
        service.close()

    assert held is None
    if mode == "apply_confident_fields":
        assert decline is not None and decline["reason"] == "compilation_album_automatic"
        assert decline["details"]["series"] == "Now That's What I Call..."
    if mode == "hold_track":
        assert item is None  # pre-0.7.5: a compilation with weak release proof is held whole
        return
    tags = inspect_media(seeded.source_path).metadata  # approvals keep the file's own values
    assert item is not None and release_preserved is True
    assert item.review_state == "approved"
    assert item.proposed_title == "Synthetic Verified Title"
    assert item.proposed_album == tags.album
    assert item.proposed_date == tags.date
    assert "album" in locked and "date" in locked


def test_nothing_confident_to_write_keeps_the_track_in_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(
        tmp_path,
        "v075-nothing",
        inventory__title="Synthetic Verified Title",
        inventory__album="Now That's What I Call Music! 34",
        inventory__album_artist="Various Artists",
        candidate__album="Uncertain Provider Release",
        candidate__release_confidence_score=0.31,
        candidate__composer=None,
    )
    try:
        _mode(service, monkeypatch, "apply_confident_fields")
        item, _ = service._full_auto_review_selection(seeded.source_path)
    finally:
        service.close()
    assert item is None


@pytest.mark.parametrize("mode", ["apply_confident_fields", "hold_track"])
def test_proven_album_with_a_disputed_date_is_written_with_the_current_date(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    # The same album: its current date is kept. An album change with a disputed date writes a
    # corroborated year or is held (0.7.19, test_v0719_quality_guards.py).
    seeded, service = _seed(
        tmp_path,
        "v075-date",
        inventory__album="Canonical Original Album",
        candidate__query_summary=_CANONICAL.replace(
            "Human review", f"{CATALOG_DATE_CONFLICT_MARKER}. Human review"
        ),
    )
    try:
        _mode(service, monkeypatch, mode)
        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
        locked = [] if item is None else service._full_auto_locked_fields(item)
    finally:
        service.close()

    assert item is not None and item.review_state == "approved"
    if mode == "hold_track":
        # Pre-0.7.5 identity-only fallback for a non-compilation album.
        assert release_preserved is True
        assert item.proposed_album == "Synthetic Source Album"
        return
    assert release_preserved is False
    assert item.proposed_album == "Canonical Original Album"
    assert item.proposed_date == inspect_media(seeded.source_path).metadata.date
    assert locked == ["date"]


def test_proven_album_keeps_an_unsafe_artist_credit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(
        tmp_path,
        "v075-artist",
        inventory__artist="Dr. Hook & The Medicine Show",
        inventory__album="Synthetic Source Album",
        candidate__artist="Dr. Hook",
    )
    try:
        _mode(service, monkeypatch, "apply_confident_fields")
        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
        locked = [] if item is None else service._full_auto_locked_fields(item)
    finally:
        service.close()

    assert item is not None and release_preserved is False
    assert item.proposed_artist == "; ".join(inspect_media(seeded.source_path).metadata.artists)
    assert item.proposed_artist != "Dr. Hook"
    assert item.proposed_album == "Canonical Original Album"
    assert locked == ["artist"]


def test_release_authority_hold_is_reported_when_nothing_confident_remains(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(
        tmp_path,
        "v075-bootleg",
        inventory__title="Synthetic Verified Title",
        inventory__album="Synthetic Source Album",
        candidate__edition="US · Bootleg",
        candidate__composer=None,
    )
    try:
        _mode(service, monkeypatch, "apply_confident_fields")
        with pytest.raises(automation_module._FullAutoExpectedOutcome) as held:
            service._full_auto_review_selection(seeded.source_path)
    finally:
        service.close()
    assert held.value.classification == {"reason": "non_original_release_status"}


def test_release_authority_hold_still_allows_a_confident_title_fix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(
        tmp_path,
        "v075-bootleg-title",
        inventory__album="Synthetic Source Album",
        candidate__edition="US · Bootleg",
    )
    try:
        _mode(service, monkeypatch, "apply_confident_fields")
        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
    finally:
        service.close()
    assert item is not None and release_preserved is True
    assert item.proposed_title == "Synthetic Verified Title"
    assert item.proposed_album == "Synthetic Source Album"


def test_release_proof_levels() -> None:
    from types import SimpleNamespace

    def candidate(summary: str) -> SimpleNamespace:
        return SimpleNamespace(
            provider="musicbrainz-deep-research",
            provider_recording_id="recording-1",
            provider_release_id="release-1",
            release_group_id="group-1",
            title="Only One",
            artist="Goo Goo Dolls",
            album="A Boy Named Goo",
            edition="US · Official",
            release_date="1994-03-15",
            original_release_date="1994-03-15",
            confidence_score=0.99,
            recording_confidence_score=0.99,
            release_confidence_score=0.49,
            query_summary=summary,
        )

    common = {"current_album": "Hit Explosion", "current_album_artist": "Various Artists"}
    assert _full_auto_release_proof(candidate(_CANONICAL), current_date="2003", **common) == (
        "release"
    )
    disputed = _CANONICAL.replace("Human review", f"{CATALOG_DATE_CONFLICT_MARKER}. Human review")
    assert _full_auto_release_proof(candidate(disputed), current_date="2003", **common) == "album"
    assert (
        _full_auto_release_proof(
            candidate(disputed), current_date="2003", confident_fields=False, **common
        )
        is None
    )
    unproven = disputed.replace("precision-guards policy v1", "")
    assert _full_auto_release_proof(candidate(unproven), current_date="2003", **common) is None


@pytest.mark.parametrize(
    ("current_artist", "current_album_artist", "artist", "album_locked", "written"),
    [
        ("The Meters", "Various Artists", "The Meters", True, "Various Artists"),
        ("Beatles", "Beatles", "The Beatles", True, "The Beatles"),  # mirrored: follows
        ("The Meters", None, "The Meters", True, "The Meters"),
        ("The Meters", "Various Artists", "The Meters", False, "The Meters"),
        ("The Bangles", "Various Artists", "The Bangles", False, "The Bangles"),
    ],
)
def test_album_artist_follows_the_album_decision(
    current_artist: str,
    current_album_artist: str | None,
    artist: str,
    album_locked: bool,
    written: str,
) -> None:
    assert (
        _approved_album_artist(
            current_artist=current_artist,
            current_album_artist=current_album_artist,
            artist=artist,
            album_locked=album_locked,
        )
        == written
    )


def test_confident_fields_is_the_default_setting() -> None:
    assert UserSettings().full_auto_moderate_evidence == "apply_confident_fields"
