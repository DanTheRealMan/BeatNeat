"""0.7.46: normal writes converge to the canonical artist spelling; locks keep theirs.

Root cause: Research and Full Auto compare artist names folded, so a file
spelled "Bachman-Turner Overdrive" kept that spelling even after a full write of its album and
date. With a recorded canonical spelling (the artist-name authority), an approval writes the
canonical spelling instead; a locked artist stays exactly as it is. Synthetic fixtures only.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mutagen.id3 import ID3, TPE1, TPE2
from sqlalchemy import select

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.artist_name_operations import invalidate_artist_name_model_cache
from beatneat.automation.service import AutomationService
from beatneat.db.artist_name_repository import ArtistNameAuthorityStore
from beatneat.db.models import (
    CandidateEvidenceModel,
    IdentificationCandidateModel,
    InventoryRecordModel,
    ReviewDecisionModel,
)

EN_DASH = "\u2013"
HYPHEN = "\u2010"
BTO = f"Bachman{EN_DASH}Turner Overdrive"
_CANONICAL = (
    "MusicBrainz recording; Deep Research completed original-album verification v16; "
    "original album confirmed"
)


def _seed(tmp_path: Path, name: str, *, file_artist: str, research_artist: str) -> tuple[Any, Any]:
    """The UAT seed with the file (tags and inventory) and research naming one artist."""

    invalidate_artist_name_model_cache()
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    tags = ID3(seeded.source_path)
    tags.add(TPE1(encoding=3, text=[file_artist]))
    tags.add(TPE2(encoding=3, text=[file_artist]))
    tags.save(seeded.source_path, v2_version=3)
    stat = seeded.source_path.stat()
    service = AutomationService.open(seeded.app_paths)
    service.update_settings({"backup_directory": str(seeded.backup_directory)})
    settings = service._settings().model_copy(
        update={"full_auto_moderate_evidence": "apply_confident_fields"}
    )
    service._settings = lambda: settings  # type: ignore[method-assign]
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        candidate = session.scalar(select(IdentificationCandidateModel))
        assert inventory is not None and candidate is not None
        inventory.artist = file_artist
        inventory.album_artist = file_artist
        inventory.size_bytes = stat.st_size
        inventory.modified_time_ns = stat.st_mtime_ns
        inventory.album = "Synthetic Source Album"
        inventory.date = "2003"
        candidate.provider = "musicbrainz-deep-research"
        candidate.provider_recording_id = "recording-id"
        candidate.provider_release_id = "release-id"
        candidate.release_group_id = "release-group-id"
        candidate.title = inventory.title
        candidate.artist = research_artist
        candidate.album = "Canonical Original Album"
        candidate.release_date = "1977-10-01"
        candidate.original_release_date = "1977-10-01"
        candidate.recording_confidence_score = 0.98
        candidate.release_confidence_score = 0.49
        candidate.confidence_score = 0.98
        candidate.composer = None
        candidate.query_summary = _CANONICAL
        candidate.status = "proposed"
        inventory.review_state = "required"
        inventory.current_identification_run_id = candidate.identification_run_id
        session.add(
            CandidateEvidenceModel(
                candidate_id=candidate.id,
                source="MusicBrainz",
                kind="release_chronology",
                supports=True,
                weight=0.9,
                summary="MusicBrainz release-group chronology names the original album.",
                source_url=None,
                retrieved_at=datetime(2026, 9, 29, tzinfo=UTC),
            )
        )
    return seeded, service


def _full_auto_approval(service: Any, seeded: Any, current: str, proposed: str) -> str:
    """Full Auto's artist gate, then its approval (as every automatic route approves)."""

    safe = service._full_auto_artist_is_safe(
        current, proposed, seeded.source_path, featured_artist_policy="primary_only"
    )
    service.approve(
        seeded.source_path,
        seeded.candidate_id,
        lock_artist=not safe,
        decision_origin="full_auto",
    )
    with service.session_factory() as session:
        decision = session.scalar(
            select(ReviewDecisionModel).order_by(ReviewDecisionModel.sequence.desc())
        )
    assert decision is not None
    return str(decision.proposed_artist)


def test_full_auto_writes_the_canonical_spelling_instead_of_keeping_the_variant(
    tmp_path: Path,
) -> None:
    # The file says "Bachman-Turner Overdrive"; MusicBrainz "Bachman<U+2010>Turner Overdrive".
    research = f"Bachman{HYPHEN}Turner Overdrive"
    seeded, service = _seed(
        tmp_path, "bto", file_artist="Bachman-Turner Overdrive", research_artist=research
    )
    try:
        # The seed override (the seeded en dash) is the spelling written, not a lock.
        assert _full_auto_approval(service, seeded, "Bachman-Turner Overdrive", research) == BTO
    finally:
        service.close()


def test_without_a_recorded_spelling_the_library_spelling_is_kept_as_before(
    tmp_path: Path,
) -> None:
    research = f"Bachman{HYPHEN}Turner Overdrive"
    seeded, service = _seed(
        tmp_path,
        "bto-no-authority",
        file_artist="Bachman-Turner Overdrive",
        research_artist=research,
    )
    try:
        ArtistNameAuthorityStore(service.session_factory).remove_override("bachmanturneroverdrive")
        kept = _full_auto_approval(service, seeded, "Bachman-Turner Overdrive", research)
    finally:
        service.close()

    assert kept == "Bachman-Turner Overdrive"


def test_an_approval_converges_and_a_lock_keeps_the_files_spelling(tmp_path: Path) -> None:
    seeded, service = _seed(
        tmp_path, "approve", file_artist="The Eagles", research_artist="The Eagles"
    )
    try:
        ArtistNameAuthorityStore(service.session_factory).set_override("eagles", "Eagles")
        service.approve(seeded.source_path, seeded.candidate_id)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        converged = preview["manifest"]["managed_values"]
        receipt = service.execute_review_apply(
            seeded.source_path,
            seeded.candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=str(preview["source_removal_confirmation_id"]),
        )
        target = Path(str(receipt["target_path"]))
        written = ID3(target)
    finally:
        service.close()

    assert (converged["artist"], converged["album_artist"]) == ("Eagles", "Eagles")
    assert [str(value) for value in written["TPE1"].text] == ["Eagles"]
    assert [str(value) for value in written["TPE2"].text] == ["Eagles"]

    seeded, service = _seed(
        tmp_path, "approve-locked", file_artist="The Eagles", research_artist="Eagles"
    )
    try:
        ArtistNameAuthorityStore(service.session_factory).set_override("eagles", "Eagles")
        service.approve(seeded.source_path, seeded.candidate_id, lock_artist=True)
        locked = service.preview_review_apply(
            seeded.source_path, seeded.candidate_id, lock_artist=True
        )["manifest"]["managed_values"]
        with service.session_factory() as session:
            decision = session.scalar(
                select(ReviewDecisionModel).order_by(ReviewDecisionModel.sequence.desc())
            )
    finally:
        service.close()

    assert decision is not None and decision.proposed_artist == "The Eagles"
    assert (locked["artist"], locked["album_artist"]) == ("The Eagles", "The Eagles")


def test_the_artist_gate_accepts_a_restyle_only_toward_a_recorded_spelling(
    tmp_path: Path,
) -> None:
    seeded, service = _seed(tmp_path, "gate", file_artist="Blink-182", research_artist="Blink-182")
    path = seeded.source_path
    restyled = f"Blink{HYPHEN}182"
    try:
        before = service._full_auto_artist_is_safe(
            "Blink-182", restyled, path, featured_artist_policy="primary_only"
        )
        ArtistNameAuthorityStore(service.session_factory).set_override(
            "blink182", f"blink{HYPHEN}182"
        )
        recorded = service._full_auto_artist_is_safe(
            "Blink-182", restyled, path, featured_artist_policy="primary_only"
        )
        other_act = service._full_auto_artist_is_safe(
            "Blink-182", "Box Car Racer", path, featured_artist_policy="primary_only"
        )
        converged = service._converged_artist_spelling("BLINK 182")
        multi = service._converged_artist_spelling("Blink 182; Travis Barker")
        unknown = service._converged_artist_spelling("Box Car Racer")
    finally:
        service.close()

    assert (before, recorded, other_act) == (False, True, False)
    assert converged == f"blink{HYPHEN}182"
    assert multi == "Blink 182; Travis Barker" and unknown == "Box Car Racer"
