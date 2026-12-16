"""0.7.90 (part B): a reviewer's track and disc numbers on an unchanged album.

Example: ``review.approve_values`` refused the disc numbers of MJ & BJ's two-disc
set: "Track and disc numbers are written with an album change; supply the new album too (the file
keeps its numbers otherwise)". The write path kept the file's numbers whenever the album stayed,
so the refusal guarded against numbers that would silently not be written. Now the numbers a
reviewer supplies are written with or without an album change (each pair the reviewer gave; a
pair left out keeps the file's, or is cleared with an album change under release_or_clear);
``album_change_track_numbers=keep`` still refuses them. Synthetic UAT fixtures only.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.id3_reader import inspect_mp3
from beatneat.automation.service import AutomationService, _written_positions
from beatneat.db.review_repository import CandidateReleaseContext
from beatneat.domain.identification import MANUAL_VALUES_PROVIDER
from beatneat.domain.metadata import reviewer_positions

NOTE = "The CD's own label: disc 2 of 2 (MJ & BJ, the reviewer's evidence)."


def _context(**positions: int | None) -> CandidateReleaseContext:
    return CandidateReleaseContext(
        album="Album",
        album_artist=None,
        track_number=positions.get("track"),
        track_total=positions.get("track_total"),
        disc_number=positions.get("disc"),
        disc_total=positions.get("disc_total"),
        provider=MANUAL_VALUES_PROVIDER,
    )


def test_the_supplied_pairs_are_written_and_the_others_kept_or_cleared() -> None:
    current = (7, 12, 1, 1)
    assert reviewer_positions(
        (None, None, 2, 2), current, album_changed=False, clear_unsupplied=True
    ) == (7, 12, 2, 2)
    assert reviewer_positions(
        (3, 10, None, None), current, album_changed=False, clear_unsupplied=True
    ) == (3, 10, 1, 1)
    assert reviewer_positions(
        (None, None, 2, 2), current, album_changed=True, clear_unsupplied=True
    ) == (None, None, 2, 2)
    assert reviewer_positions(
        (None, None, 2, 2), current, album_changed=True, clear_unsupplied=False
    ) == (7, 12, 2, 2)
    assert (
        reviewer_positions(
            (None, None, None, None), current, album_changed=False, clear_unsupplied=True
        )
        is None
    )
    # An impossible total is dropped, as every written position.
    assert reviewer_positions(
        (4, 2, None, None), current, album_changed=False, clear_unsupplied=True
    ) == (4, None, 1, 1)


def test_the_write_rule_takes_a_reviewers_numbers_on_a_kept_album() -> None:
    current = (7, 12, 1, 1)
    assert _written_positions(
        "release_or_clear",
        album_changed=False,
        researched=_context(disc=2, disc_total=2),
        current=current,
    ) == ((7, 12, 2, 2), True)
    # Research's own positions still need an album change.
    research = CandidateReleaseContext(
        album="Album",
        album_artist=None,
        track_number=3,
        track_total=10,
        disc_number=None,
        disc_total=None,
        provider="musicbrainz-deep-research",
    )
    assert _written_positions(
        "release_or_clear", album_changed=False, researched=research, current=current
    ) == ((7, 12, 1, 1), False)
    assert _written_positions(
        "keep", album_changed=False, researched=_context(disc=2, disc_total=2), current=current
    ) == ((7, 12, 1, 1), False)
    # A reviewer who supplied no number: the album-change rule as before.
    assert _written_positions(
        "release_or_clear", album_changed=True, researched=_context(), current=current
    ) == ((None, None, None, None), True)


def test_disc_numbers_on_an_unchanged_album_are_approved_and_written(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0790b-positions")
    service = AutomationService.open(seeded.app_paths)
    try:
        before = inspect_mp3(seeded.source_path).metadata
        approved = service.approve_values(
            seeded.source_path, disc_number=2, disc_total=2, evidence_note=NOTE
        )
        assert approved["approved"] is True
        assert set(approved["supplied_fields"]) == {"disc_number", "disc_total"}
        assert approved["values"]["album"] == before.album
        preview = service.preview_review_apply(seeded.source_path, approved["candidate_id"])
        managed = preview["manifest"]["managed_values"]
        assert managed["album"] == before.album
        assert (managed["disc_number"], managed["disc_total"]) == (2, 2)
        assert managed["track_number"] == before.track_number
        receipt = service.execute_review_apply(
            seeded.source_path,
            approved["candidate_id"],
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        )
        target = Path(str(receipt.get("target_path") or seeded.source_path))
        written = inspect_mp3(target).metadata
        assert (written.disc_number, written.disc_total) == (2, 2)
        assert written.album == before.album
        assert written.track_number == before.track_number
    finally:
        service.close()


def test_the_keep_setting_still_refuses_explicit_numbers(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0790b-positions-keep")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings({"album_change_track_numbers": "keep"})
        with pytest.raises(ValueError, match="Track numbers on album change"):
            service.approve_values(seeded.source_path, disc_number=2, evidence_note=NOTE)
        assert service.history(limit=10)["decisions"] == []
    finally:
        service.close()
