"""Unverified positions must not masquerade as complete release metadata."""

from dataclasses import replace
from pathlib import Path

import pytest
from mutagen.id3 import ID3

import beatneat.automation.service as module
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService


@pytest.mark.parametrize("mode", ["automatic", "manual", "keep_album", "failed"])
def test_committed_album_change_exposes_retained_positions(tmp_path, monkeypatch, mode):
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-position-attention")
    service = AutomationService.open(seeded.app_paths)
    events = []
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
                "path_update_mode": "standardized",
                # Retained numbers are flagged only when the setting keeps them (0.7.8).
                "album_change_track_numbers": "release_or_keep",
            }
        )
        if mode in {"manual", "keep_album"}:
            service.approve(
                seeded.source_path,
                seeded.candidate_id,
                decision_origin="manual",
                lock_album=mode == "keep_album",
            )
        row = service._review_queue_item(seeded.source_path)
        assert row is not None
        eligible = replace(row, reason="Supported canonical fixture release.")
        monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {"requested": 1})
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _: (eligible, False))
        monkeypatch.setattr(module, "_full_auto_integrity_audit_is_current", lambda _: True)
        monkeypatch.setattr(
            service, "discover_artwork", lambda *_a, **_k: {"recommended_candidate": None}
        )
        before = ID3(seeded.source_path)
        positions_before = (str(before.get("TRCK")), str(before.get("TPOS")))
        if mode == "failed":

            def fail(*_a, **_k):
                raise ValueError("Synthetic apply failure before mutation")

            monkeypatch.setattr(service, "execute_review_apply", fail)
        preview = service.preview_full_auto([seeded.source_path])
        result = service.execute_full_auto(
            [seeded.source_path],
            confirmation_id=preview["confirmation_id"],
            event_callback=events.append,
        )
        item = result["items"][0]
        expected = mode in {"automatic", "manual"}
        assert result["release_position_review_required_count"] == int(expected)
        assert item.get("release_position_review_required", False) is expected
        if expected:
            assert item["outcome"] == "applied" and item["requires_attention"]
            assert result["applied_count"] == 1 and result["failed_count"] == 0
            target = Path(item["target_path"])
            assert result["release_position_review_paths"] == [str(target)]
            after = ID3(target)
            assert str(after["TALB"]) == row.proposed_album
            assert (str(after.get("TRCK")), str(after.get("TPOS"))) == positions_before
            detail = item["release_position_review"]
            assert detail["album_before"] == row.current_album
            assert detail["album_after"] == row.proposed_album
            assert detail["positions"]["track_number"] == row.current_track_number
            for kind in ("metadata_applied", "track_completed"):
                event = next(event for event in events if event["event"] == kind)
                assert event["release_position_review"] == detail
                assert event["requires_attention"]
            assert "verify" in detail["message"].casefold()
        else:
            assert result["release_position_review_paths"] == []
    finally:
        service.close()


def test_album_change_clears_unresearched_positions_by_default(tmp_path, monkeypatch):
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-position-clear")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
                "path_update_mode": "standardized",
            }
        )
        row = service._review_queue_item(seeded.source_path)
        assert row is not None
        assert row.current_track_number is not None
        eligible = replace(row, reason="Supported canonical fixture release.")
        monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {"requested": 1})
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _: (eligible, False))
        monkeypatch.setattr(module, "_full_auto_integrity_audit_is_current", lambda _: True)
        monkeypatch.setattr(
            service, "discover_artwork", lambda *_a, **_k: {"recommended_candidate": None}
        )
        preview = service.preview_full_auto([seeded.source_path])
        result = service.execute_full_auto(
            [seeded.source_path], confirmation_id=preview["confirmation_id"]
        )

        item = result["items"][0]
        assert item["outcome"] == "applied"
        assert result["release_position_review_required_count"] == 0
        after = ID3(Path(item["target_path"]))
        assert str(after["TALB"]) == row.proposed_album
        # The compilation's numbers do not belong to the new album and research found none.
        assert after.get("TRCK") is None and after.get("TPOS") is None
    finally:
        service.close()


@pytest.mark.parametrize(
    ("old", "new", "positions", "expected"),
    [
        ("Collection", "Studio Album", {"track_number": 24, "disc_total": 10}, True),
        (None, "Studio Album", {"track_number": 1, "track_total": 50}, True),
        (None, "Studio Album", {"track_total": 50}, False),
        ("Album", "New", {"track_number": True, "disc_number": 10000}, False),
        ("Album", "Album", {"track_number": 2}, False),
        (" Album ", "Album", {"track_number": 2}, False),
        ("Album", "New", {}, False),
        ("Album", "New", {"track_number": None, "disc_number": 0}, False),
        ("Album", None, {"track_number": 2}, False),
    ],
)
def test_position_review_policy_is_nonmutating(old, new, positions, expected):
    current = {"album": old, **positions}
    proposed = {"album": new, **positions}
    current_before, proposed_before = dict(current), dict(proposed)
    detail = module._full_auto_release_position_review(current, proposed)
    assert bool(detail) is expected
    assert current == current_before and proposed == proposed_before


def test_position_warning_matches_existing_manifest_normalization():
    current = {
        "album": "Old",
        "track_number": 24,
        "track_total": 2,
        "disc_number": 0,
        "disc_total": 10,
    }
    detail = module._full_auto_release_position_review(current, {**current, "album": "New"})
    assert detail["positions"] == {
        "track_number": 24,
        "track_total": None,
        "disc_number": None,
        "disc_total": None,
    }
