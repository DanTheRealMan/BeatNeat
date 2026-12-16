"""0.7.96 part A: a values row whose only change is the track or disc numbers is
written by Full Auto (and the tranche that runs it), and its preview says so.

Example (follow-ups f and i on 0.7.95): the reviewer values row moving Eurythmics
"Sweet Dreams (Are Made of This)" from track 5 to track 6 of 10 on its kept album ended
``no_changes_plex_synchronized`` and was never written; so did follow-up f's five other
track-only rows and follow-up h's 120706. Full Auto's change check (``_approval_changes_tags``)
compared the text fields and the album artist only, so the numbers ``review.approve_values``
recorded (and Apply writes since 0.7.90 part B) never reached the writer. The fix path of
``library.track_totals.audit`` (follow-up f finding 5) depends on it. Synthetic UAT fixtures.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.id3_reader import inspect_mp3
from beatneat.automation.service import (
    AutomationService,
    _approval_changes_tags,
    _positions_change,
)
from beatneat.automation.tranche_operations import _positions_read_back
from beatneat.db.review_repository import IdentificationReviewRepository

NOTE = "The album's own tracklist: Sweet Dreams is track 6 of 10 (follow-up f)."


def test_written_numbers_are_a_change_of_their_own() -> None:
    current = {"track_number": 5, "track_total": 10, "disc_number": 1, "disc_total": 1}
    assert _positions_change(current, {**current, "track_number": 6}) is True
    assert _positions_change(current, {**current, "disc_number": 2, "disc_total": 2}) is True
    assert _positions_change(current, dict(current)) is False
    # Normalized as a write normalizes them: an impossible total is no position change.
    assert _positions_change({**current, "track_total": 0}, {**current, "track_total": None}) is (
        False
    )
    assert _positions_change({"track_number": None}, {"track_number": None}) is False


def _service(tmp_path: Path) -> tuple[Any, AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0796a-track-only")
    return seeded, AutomationService.open(seeded.app_paths)


def _quiet_full_auto(service: AutomationService, seeded: Any, monkeypatch: Any) -> None:
    service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
            "backup_directory": str(seeded.backup_directory),
        }
    )
    monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {})
    monkeypatch.setattr(
        service,
        "discover_artwork",
        lambda *_a, **_k: {"recommended_candidate": None, "candidates": []},
    )
    monkeypatch.setattr(service, "_automatic_plex_repair_first", lambda *_a, **_k: None)
    monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)


def test_a_track_only_values_row_is_written_by_full_auto(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _service(tmp_path)
    try:
        # The file as the example had it: track 5 of 10 on its album (written by a reviewer's
        # Apply, the 0.7.90 part B path).
        first = service.approve_values(
            seeded.source_path, track_number=5, track_total=10, evidence_note=NOTE
        )
        preview = service.preview_review_apply(seeded.source_path, first["candidate_id"])
        receipt = service.execute_review_apply(
            seeded.source_path,
            first["candidate_id"],
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        )
        source = Path(str(receipt.get("target_path") or seeded.source_path))
        before = inspect_mp3(source).metadata
        assert (before.track_number, before.track_total) == (5, 10)

        # The values row: track 6 of 10, nothing else.
        approved = service.approve_values(
            source, track_number=6, track_total=10, evidence_note=NOTE
        )
        assert set(approved["supplied_fields"]) == {"track_number", "track_total"}
        _quiet_full_auto(service, seeded, monkeypatch)
        monkeypatch.setattr(
            service,
            "approve",
            lambda *_a, **_k: pytest.fail("Full Auto must not re-approve a manual approval."),
        )

        # The plan (library.full_auto.plan) reports the write and expects it applied.
        planned = service.plan_full_auto([source])["items"][0]
        assert planned["expected_outcome"] == "applied", planned
        assert planned["fields"]["write"]["track_number"] == {"current": 5, "planned": 6}
        preview = service.preview_full_auto([source])
        result = service.execute_full_auto(
            [source], confirmation_id=str(preview["confirmation_id"])
        )

        item = result["items"][0]
        assert result["failed_count"] == 0, item
        assert item["outcome"] == "applied", item
        assert item["metadata_operation_id"]
        written = inspect_mp3(Path(item.get("target_path") or source)).metadata
        assert (written.track_number, written.track_total) == (6, 10)
        assert written.title == before.title and written.album == before.album
    finally:
        service.close()


def test_a_values_row_that_changes_nothing_is_still_no_change(tmp_path: Path) -> None:
    seeded, service = _service(tmp_path)
    try:
        approved = service.approve_values(
            seeded.source_path, track_number=1, track_total=1, evidence_note=NOTE
        )
        with service.session_factory() as session:
            item = IdentificationReviewRepository(session).get_queue_item(seeded.source_path)
        assert item is not None and item.top_candidate_id == approved["candidate_id"]
        values = {"track_number": 1, "track_total": 1, "disc_number": 1, "disc_total": 1}
        assert _approval_changes_tags(item, None, current=values, proposed=dict(values)) is False
        assert (
            _approval_changes_tags(
                item, None, current=values, proposed={**values, "track_number": 2}
            )
            is True
        )
    finally:
        service.close()


def test_the_tranche_reads_back_a_values_rows_numbers() -> None:
    """The pilot check had passed the unwritten row as already_as_decided: the read-back
    compared text fields only."""

    values = {"track_number": 6, "track_total": 10}
    assert _positions_read_back(values, {"track_number": 5, "track_total": 10}, set()) == [
        "read_back_track_number: the file has 5, the decision 6"
    ]
    assert _positions_read_back(values, {"track_number": 6, "track_total": 10}, set()) == []
    # A locked pair and a pair the row left out are not checked.
    assert _positions_read_back(values, {"track_number": 5}, {"track_number"}) == []
    assert _positions_read_back({"title": "Sweet Dreams"}, {"track_number": 5}, set()) == []
    assert _positions_read_back(
        {"disc_number": 2, "disc_total": 2}, {"disc_number": 1, "disc_total": 1}, set()
    ) == [
        "read_back_disc_number: the file has 1, the decision 2",
        "read_back_disc_total: the file has 1, the decision 2",
    ]
