"""Committed media changes must not conceal unresolved final Plex verification."""

from copy import deepcopy

import pytest
from tests.unit.automation.plex_path_cases import plex_path_cases

from beatneat.automation.service import _record_full_auto_plex_verification


@pytest.mark.parametrize("status", ["different", "not_in_plex", "unknown", "synchronized"])
@pytest.mark.parametrize("renamed", [False, True])
@plex_path_cases
def test_applied_receipt_keeps_success_and_reports_final_plex_state(status, renamed, case_variant):
    item = {
        "path": "C:/Music/Old.mp3",
        "target_path": "C:/Music/New.mp3" if renamed else "C:/Music/Old.mp3",
        "applied": True,
        "outcome": "applied",
        "filename_operation_id": "committed-name",
        "requires_attention": False,
        "warnings": [],
    }
    target = item["target_path"]
    entry = {"source_path": target.upper() if case_variant else target, "status": status}
    sync = {"verification": {"items": [entry]}}
    before = deepcopy(sync)
    _record_full_auto_plex_verification([item], sync)
    assert item["outcome"] == "applied" and item["applied"]
    assert item["filename_operation_id"] == "committed-name"
    assert item["plex_full_comparison_status"] == status
    assert item["plex_review_required"] is (status != "synchronized")
    assert item["requires_attention"] is (status != "synchronized")
    assert sync == before


@pytest.mark.parametrize("full_status", ["different", "unknown"])
def test_applied_artist_only_success_does_not_claim_whole_release_convergence(full_status):
    item = {"path": "C:/Music/Song.mp3", "applied": True, "outcome": "applied", "warnings": []}
    _record_full_auto_plex_verification(
        [item],
        {
            "verification": {
                "items": [
                    {
                        "source_path": item["path"],
                        "status": "synchronized",
                        "verification_field_scope": ["artist"],
                        "full_comparison_status": full_status,
                    }
                ]
            }
        },
    )
    assert item["plex_review_required"] and item["requires_attention"]
    assert item["plex_verification_field_scope"] == ["artist"]
    assert "does not authorize" in item["plex_review_message"]
    assert item["outcome"] == "applied"


def test_old_path_verification_cannot_verify_a_committed_rename_target():
    item = {
        "path": "C:/Music/Old.mp3",
        "target_path": "C:/Music/New.mp3",
        "applied": True,
        "outcome": "applied",
        "warnings": [],
    }
    _record_full_auto_plex_verification(
        [item],
        {"verification": {"items": [{"source_path": item["path"], "status": "synchronized"}]}},
    )
    assert item["plex_review_required"] and item["requires_attention"]
    assert item["plex_full_comparison_status"] == "unknown"


def test_full_plex_success_does_not_clear_independent_numbering_attention():
    item = {
        "path": "C:/Music/Song.mp3",
        "applied": True,
        "outcome": "applied",
        "requires_attention": True,
        "release_position_review_required": True,
        "warnings": ["Numbering remains unverified."],
    }
    _record_full_auto_plex_verification(
        [item],
        {"verification": {"items": [{"source_path": item["path"], "status": "synchronized"}]}},
    )
    assert not item["plex_review_required"]
    assert item["requires_attention"] and item["release_position_review_required"]
    assert item["warnings"] == ["Numbering remains unverified."]


def test_missing_verification_does_not_inherit_global_success_or_repeat_warning():
    item = {"path": "C:/Music/Song.mp3", "applied": True, "outcome": "applied"}
    sync = {"status": "synchronized", "verification": {"items": []}}
    _record_full_auto_plex_verification([item], sync)
    _record_full_auto_plex_verification([item], sync)
    assert item["plex_review_required"] and item["requires_attention"]
    assert item["plex_full_comparison_status"] == "unknown"
    assert len(item["warnings"]) == 1
