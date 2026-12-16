"""v0.7.26: an artist credit that only drops the file's edge punctuation keeps the file's spelling.

Example: "12 If I'd Been the One [-].mp3" is tagged ".38 Special" written with a
one-dot leader (U+2024, the filename-safe look-alike an older tagger wrote for "."). Research
proposed "38 Special", MusicBrainz's credit on some releases, and Full Auto's identity route wrote
only the artist: the band lost its dot. Other files of the band proposed ".38 Special". The
0.7.20 look-alike repair turns U+2024 into "."; it must not drop it. Like 0.7.25's dropped
diacritics, a credit that only loses the file's leading or trailing punctuation (or its look-alike
dots) keeps the file's spelling, repaired: ".38 Special". Everything runs on the synthetic UAT
seed and never touches a provider.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TDRC, TIT2, TPE1, TPE2
from sqlalchemy import select

from beatneat.application.metadata_comparison import (
    drops_only_credit_punctuation,
    keeps_file_spelling,
    lookalike_punctuation_differs,
    metadata_change_proposed,
    with_file_spelling,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import (
    AutomationService,
    _researched_album_artist,
    _spelling_kept_note,
)
from beatneat.db.models import (
    CandidateEvidenceModel,
    IdentificationCandidateModel,
    InventoryRecordModel,
)
from beatneat.db.review_repository import (
    FILE_SPELLING_KEPT_PHRASE,
    IdentificationReviewRepository,
    file_spelling_kept_phrase,
)

_DOT = "\N{ONE DOT LEADER}"
_THIRTY_EIGHT = f"{_DOT}38 Special"
_CANONICAL = (
    "Deep Research used canonical recording data and original-release chronology "
    "(original-album verification v18; precision-guards policy v1). "
    "Human review remains required."
)


# ---- the rule --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("current", "proposed", "kept"),
    [
        # #244: the look-alike is repaired, not dropped.
        (_THIRTY_EIGHT, "38 Special", ".38 Special"),
        (".38 Special", "38 Special", ".38 Special"),
        # Other names that begin or end with punctuation.
        ("*NSYNC", "NSYNC", "*NSYNC"),
        ("'Til Tuesday", "Til Tuesday", "'Til Tuesday"),
        ("...And You Will Know Us by the Trail of Dead", "And You Will Know Us by the Trail of "
         "Dead", "...And You Will Know Us by the Trail of Dead"),
        ("Wham!", "Wham", "Wham!"),
        # A dropped look-alike dot anywhere, repaired.
        (f"Sammy Davis Jr{_DOT}", "Sammy Davis Jr", "Sammy Davis Jr."),
        (f"Dr{_DOT} Hook", "Dr Hook", "Dr. Hook"),
        # With the file's diacritics dropped too.
        ("Motörhead!", "Motorhead", "Motörhead!"),
    ],
)  # fmt: skip
def test_a_credit_that_only_drops_edge_punctuation_keeps_the_files_spelling(
    current: str, proposed: str, kept: str
) -> None:
    assert drops_only_credit_punctuation(current, proposed)
    assert keeps_file_spelling(current, proposed, credit=True)
    assert with_file_spelling(current, proposed, credit=True) == kept
    assert not metadata_change_proposed(current, proposed, credit=True)


@pytest.mark.parametrize(
    ("current", "proposed"),
    [
        # A proposal that adds punctuation is a correction and is written.
        ("38 Special", ".38 Special"),
        ("NSYNC", "*NSYNC"),
        ("Sammy Davis Jr", "Sammy Davis Jr."),
        # Padding is cleaned: dashes, underscores and separators name nothing.
        ("Eagles,", "Eagles"),
        ("- Eagles", "Eagles"),
        ("Eagles_", "Eagles"),
        ("Eagles;", "Eagles"),
        # Interior punctuation, another word, or anything else.
        ("R.E.M.", "REM"),
        (".38 Special", "38 Specials"),
        (".38 Special", "The 38 Special Band"),
    ],
)
def test_other_credit_changes_are_still_written(current: str, proposed: str) -> None:
    assert not drops_only_credit_punctuation(current, proposed)
    assert with_file_spelling(current, proposed, credit=True) == proposed
    assert metadata_change_proposed(current, proposed, credit=True)


def test_the_lookalike_repair_is_unchanged() -> None:
    """0.7.20: "Jr<U+2024>" -> "Jr." writes the real period; nothing is dropped."""

    current = f"Sammy Davis Jr{_DOT}"
    assert not drops_only_credit_punctuation(current, "Sammy Davis Jr.")
    assert with_file_spelling(current, "Sammy Davis Jr.", credit=True) == "Sammy Davis Jr."
    assert lookalike_punctuation_differs(current, "Sammy Davis Jr.")
    assert not metadata_change_proposed(current, "Sammy Davis Jr.", credit=True)
    # #244: the kept spelling is itself a look-alike repair to write.
    kept = with_file_spelling(_THIRTY_EIGHT, "38 Special", credit=True)
    assert kept == ".38 Special"
    assert lookalike_punctuation_differs(_THIRTY_EIGHT, kept)
    # A proposal that carries the look-alike itself keeps the file's text exactly.
    assert with_file_spelling(_THIRTY_EIGHT, f"{_DOT}38 Special", credit=True) == _THIRTY_EIGHT


def test_only_credits_keep_their_edge_punctuation() -> None:
    """A title's or album's trailing junk ("[-]", a stray period) is still cleaned."""

    assert not keeps_file_spelling("If I'd Been the One [-]", "If I'd Been the One")
    assert not keeps_file_spelling("Hold On Loosely.", "Hold On Loosely")
    assert with_file_spelling("Hold On Loosely.", "Hold On Loosely") == "Hold On Loosely"
    assert metadata_change_proposed("Hold On Loosely.", "Hold On Loosely")
    # The 0.7.25 diacritics rule still covers every field.
    assert keeps_file_spelling("Déjà Vu", "Deja Vu")


def test_no_change_and_missing_values_are_not_a_kept_spelling() -> None:
    assert not drops_only_credit_punctuation(".38 Special", ".38 Special")
    assert not drops_only_credit_punctuation(_THIRTY_EIGHT, ".38 Special")
    assert not drops_only_credit_punctuation(None, "38 Special")
    assert not drops_only_credit_punctuation(".38 Special", None)
    assert not drops_only_credit_punctuation("!!!", "")
    assert with_file_spelling(None, "38 Special", credit=True) == "38 Special"


def test_the_album_artist_and_the_notes_name_the_dropped_punctuation() -> None:
    assert (
        _researched_album_artist(
            current_album_artist=_THIRTY_EIGHT, artist=".38 Special", researched="38 Special"
        )
        == ".38 Special"
    )
    assert _spelling_kept_note({"artist": [".38 Special", "38 Special"]}).endswith(
        "research only drops its punctuation, so the file keeps its own spelling."
    )
    assert _spelling_kept_note({"album": ["Yael Naïm", "Yael Naim"]}).endswith(
        "research only drops its diacritics, so the file keeps its own spelling."
    )
    assert file_spelling_kept_phrase([("artist", ".38 Special", "punctuation")]) == (
        f'{FILE_SPELLING_KEPT_PHRASE} of artist ".38 Special" (research drops its punctuation).'
    )
    assert file_spelling_kept_phrase(
        [("album", "Yael Naïm", "diacritics"), ("artist", ".38 Special", "punctuation")]
    ) == (
        f'{FILE_SPELLING_KEPT_PHRASE} of album "Yael Naïm" and artist ".38 Special" (research '
        "drops its diacritics and punctuation)."
    )


# ---- Full Auto and Review on the synthetic seed ----------------------------------------------


def _retag(service: AutomationService, path: Path, **frames: str) -> None:
    tags = ID3(path)
    for frame, name in (
        (TIT2, "title"),
        (TPE1, "artist"),
        (TPE2, "album_artist"),
        (TALB, "album"),
        (TDRC, "date"),
    ):
        if name in frames:
            tags.setall(frame.__name__, [frame(encoding=3, text=[frames[name]])])
    tags.save(path)
    stat = path.stat()
    with service.session_factory.begin() as session:
        record = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
        )
        assert record is not None
        record.size_bytes = stat.st_size
        record.modified_time_ns = stat.st_mtime_ns
        for name, value in frames.items():
            setattr(record, name, value)


# The seed's file is "Synthetic Source.mp3"; a title the filename names keeps the identity safe.
_TAGS = {
    "title": "Synthetic Source",
    "artist": _THIRTY_EIGHT,
    "album_artist": "Various Artists",
    "album": "The Best of Southern Rock",
    "date": "2001",
}


def _seed(
    tmp_path: Path,
    name: str,
    *,
    tags: dict[str, str] = _TAGS,
    release_confidence: float = 0.10,
    **changes: object,
) -> tuple[Any, AutomationService]:
    """#244's shape: no release proof (the identity route) unless ``changes`` say."""

    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    service = AutomationService.open(seeded.app_paths)
    settings = service._settings().model_copy(
        update={
            "full_auto_moderate_evidence": "apply_confident_fields",
            "featured_artist_policy": "primary_only",
        }
    )
    service._settings = lambda: settings  # type: ignore[method-assign]
    _retag(service, seeded.source_path, **tags)
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        candidate = session.scalar(select(IdentificationCandidateModel))
        assert inventory is not None and candidate is not None
        candidate.provider = "musicbrainz-deep-research"
        candidate.provider_recording_id = "recording-id"
        candidate.provider_release_id = "release-id"
        candidate.release_group_id = "release-group-id"
        candidate.title = tags["title"]
        candidate.artist = "38 Special"
        candidate.album = "Tour de Force"
        candidate.album_artist = None
        candidate.release_date = "1983-11"
        candidate.original_release_date = "1983-11"
        candidate.edition = "US \N{MIDDLE DOT} Official"
        candidate.recording_confidence_score = 0.98
        candidate.release_confidence_score = release_confidence
        candidate.confidence_score = 0.98
        candidate.genre = None
        candidate.composer = None
        candidate.producer = None
        candidate.publisher = None
        candidate.query_summary = _CANONICAL
        candidate.status = "proposed"
        inventory.review_state = "required"
        inventory.current_identification_run_id = candidate.identification_run_id
        for key, value in changes.items():
            target, field = key.split("__")
            setattr(inventory if target == "inventory" else candidate, field, value)
        session.add(
            CandidateEvidenceModel(
                candidate_id=candidate.id,
                source="MusicBrainz",
                kind="release_chronology",
                supports=True,
                weight=0.9,
                summary="MusicBrainz release-group chronology names the original album.",
                source_url=None,
                retrieved_at=datetime(2026, 9, 30, tzinfo=UTC),
            )
        )
    return seeded, service


def test_the_identity_route_writes_the_repaired_dot_not_the_dropped_one(tmp_path: Path) -> None:
    """#244: the identity route writes the artist; it writes ".38 Special"."""

    seeded, service = _seed(tmp_path, "identity-38")
    try:
        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
        assert item is not None
        with service.session_factory() as session:
            decision = IdentificationReviewRepository(session).get_approved_decision(
                seeded.source_path, item.top_candidate_id
            )
        locked = service._full_auto_locked_fields(item)
        kept = service._full_auto_spelling_kept_fields(item)
    finally:
        service.close()

    assert release_preserved is True
    assert item.review_state == "approved"
    assert item.proposed_artist == ".38 Special"
    assert decision is not None and decision.proposed_artist == ".38 Special"
    # Only the look-alike changes: the file keeps its name and nothing is locked.
    assert decision.keep_current_filename is True
    assert "artist" not in locked
    assert kept == {"artist": [".38 Special", "38 Special"]}


def test_a_proposal_that_adds_the_dot_is_still_written(tmp_path: Path) -> None:
    """Review suggests the researched credit and an approval writes it. (Full Auto's identity
    route keeps any credit restyle on a compilation, as before: the artist is not "safe".)"""

    seeded, service = _seed(
        tmp_path,
        "adds-dot",
        tags={**_TAGS, "artist": "38 Special"},
        release_confidence=0.49,
        candidate__artist=".38 Special",
    )
    try:
        item = service._review_queue_item(seeded.source_path)
        assert item is not None
        suggested = item.proposed_artist
        reason = item.reason
        service.approve(seeded.source_path, item.top_candidate_id)
        approved = service._review_queue_item(seeded.source_path)
    finally:
        service.close()

    assert suggested == ".38 Special"
    assert FILE_SPELLING_KEPT_PHRASE not in reason
    assert approved is not None and approved.proposed_artist == ".38 Special"


def test_review_suggests_the_repaired_credit_and_says_so(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "review-38", release_confidence=0.49)
    try:
        item = service._review_queue_item(seeded.source_path)
    finally:
        service.close()

    assert item is not None
    assert item.proposed_artist == ".38 Special"
    assert item.reason.endswith(
        f'{FILE_SPELLING_KEPT_PHRASE} of artist ".38 Special" (research drops its punctuation).'
    )


def test_the_full_route_keeps_the_credit(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "full-38", release_confidence=0.49)
    try:
        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
    finally:
        service.close()

    assert item is not None and item.review_state == "approved"
    assert release_preserved is False
    assert item.proposed_artist == ".38 Special"
    assert item.proposed_album == "Tour de Force"


def test_manual_and_bulk_approvals_keep_the_credit(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "manual-38", release_confidence=0.49)
    try:
        item = service._review_queue_item(seeded.source_path)
        assert item is not None
        service.approve(seeded.source_path, item.top_candidate_id)
        approved = service._review_queue_item(seeded.source_path)
    finally:
        service.close()
    assert approved is not None and approved.proposed_artist == ".38 Special"

    seeded, service = _seed(tmp_path, "bulk-38", release_confidence=0.49)
    try:
        assert service.approve_all()
        approved = service._review_queue_item(seeded.source_path)
    finally:
        service.close()
    assert approved is not None and approved.proposed_artist == ".38 Special"
