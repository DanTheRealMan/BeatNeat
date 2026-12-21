"""A successful narrow repair is not evidence of whole-release convergence."""

from copy import deepcopy

import pytest
from tests.unit.automation.plex_path_cases import plex_path_cases

from beatneat.automation import service


@pytest.mark.parametrize("remaining", [{"album": ["Album", "Other"]}, {"artwork": ["a", "b"]}])
def test_scoped_comparison_retains_full_residual_without_broadening_authority(remaining):
    original = {
        "items": [
            {"source_path": "C:/Music/One.mp3", "status": "different", "differences": remaining}
        ]
    }
    before = deepcopy(original)
    scoped = service._scope_plex_comparison_fields(original, allowed_fields={"artist"})
    item = scoped["items"][0]
    assert item["status"] == "synchronized"
    assert item["differences"] == {}
    assert item["verification_field_scope"] == ["artist"]
    assert item["full_comparison_status"] == "different"
    assert item["full_comparison_differences"] == remaining
    assert original == before
    repeated = service._scope_plex_comparison_fields(scoped, allowed_fields={"artist"})
    assert repeated["items"][0]["full_comparison_status"] == "different"


def test_legacy_scoped_snapshot_cannot_be_relabelled_as_full_comparison():
    scoped = service._scope_plex_comparison_fields(
        {
            "items": [
                {
                    "status": "synchronized",
                    "differences": {},
                    "verification_field_scope": ["artist"],
                }
            ]
        },
        allowed_fields={"artist"},
    )
    assert scoped["items"][0]["full_comparison_status"] == "unknown"
    assert scoped["items"][0]["full_comparison_differences"] is None


@pytest.mark.parametrize(
    "lanes,expected",
    [
        (
            {
                "a": {"operation_id": "a", "album_container_merge_count": 1},
                "b": {"operation_id": "b", "album_container_merge_count": 2},
            },
            3,
        ),
        (
            {
                "a": {"operation_id": "a", "album_container_merge_count": 2},
                "alias": {"operation_id": "a", "album_container_merge_count": 2},
            },
            2,
        ),
        (
            {
                "a": {"operation_id": "a", "album_container_merge_count": 2},
                "alias": {"operation_id": "a", "album_container_merge_count": 1},
            },
            None,
        ),
        ({"a": {"operation_id": "a", "album_container_merge_count": 0}}, 0),
        ({"a": {"operation_id": "a"}}, None),
        ({"a": {"album_container_merge_count": 1}}, None),
        ({"a": {"operation_id": "a", "album_container_merge_count": True}}, None),
        ({"a": {"operation_id": "a", "album_container_merge_count": -1}}, None),
        (
            {
                "a": {"operation_id": "a", "album_container_merge_count": 1},
                "b": {"operation_id": "b"},
            },
            None,
        ),
    ],
)
def test_combined_merge_count_requires_unique_complete_operation_evidence(lanes, expected):
    result = service._combine_plex_lane_results(lanes)
    assert result is not None
    assert result["album_container_merge_count"] == expected


@pytest.mark.parametrize(
    "scope,full_status,outcome",
    [
        (["artist"], "different", "no_changes_plex_partially_synchronized"),
        (["artist"], "unknown", "no_changes_plex_partially_synchronized"),
        (["artist"], "synchronized", "no_changes_plex_synchronized"),
        (None, None, "no_changes_plex_synchronized"),
    ],
)
@plex_path_cases
def test_no_change_outcome_distinguishes_scope_from_full_snapshot(
    scope, full_status, outcome, case_variant
):
    path = "C:/Music/One.mp3"
    entry = {"source_path": "c:/music/ONE.mp3" if case_variant else path, "status": "synchronized"}
    if scope is not None:
        entry["verification_field_scope"] = scope
    if full_status is not None:
        entry["full_comparison_status"] = full_status
    items = [
        {
            "path": path,
            "outcome": "no_changes",
            "warnings": [],
            "requires_attention": False,
        }
    ]
    service._record_full_auto_plex_verification(items, {"verification": {"items": [entry]}})
    assert items[0]["outcome"] == outcome
    assert items[0]["plex_verification_field_scope"] == scope
    assert items[0]["requires_attention"] is ("partially" in outcome)


@pytest.mark.parametrize(
    "outcome", ["manual_release_review", "provider_retry_queued", "applied", "failed"]
)
def test_plex_reporting_does_not_reclassify_other_terminal_outcomes(outcome):
    items = [{"path": "C:/Music/One.mp3", "outcome": outcome}]
    before = deepcopy(items)
    service._record_full_auto_plex_verification(items, {"verification": {"items": []}})
    assert items == before
