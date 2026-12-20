from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from scripts.build_original_release_correction_selection import (
    _arguments,
    _collection_or_soundtrack_risks,
    _current_original_release_risks,
    _full_auto_windows,
    _has_committed_path_successor,
    _has_current_original_release_authority,
    _historical_changes,
    _is_capacity_safe_stop,
    _manual_review_protection,
    _provider_release_type_risks,
    _release_type_risks,
    _was_automatic,
)

from beatneat.application.release_policy import ORIGINAL_ALBUM_VERIFICATION_MARKER
from beatneat.db.models import (
    ProviderResultModel,
    ReviewDecisionModel,
    WorkflowActivityEventModel,
)


def test_default_audit_globs_include_every_mp3_cleaner_production_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "sys.argv",
        [
            "build_original_release_correction_selection.py",
            "--output",
            "selection.json",
            "--exclude-prefix",
            r"D:\Music\Unfiled",
        ],
    )

    arguments = _arguments()

    assert arguments.summary_glob == [r"C:\Temp\mp3-cleaner-*-summary.json"]
    assert arguments.events_glob == [r"C:\Temp\mp3-cleaner-*-events.jsonl"]
    # No hard-coded local folder: only the folder named on the command line is excluded.
    assert arguments.exclude_prefix == [Path(r"D:\Music\Unfiled")]


def test_exclude_prefix_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "sys.argv",
        ["build_original_release_correction_selection.py", "--output", "selection.json"],
    )

    with pytest.raises(SystemExit):
        _arguments()


def test_capacity_safe_stop_requires_exact_pending_recovery_ceiling_failure() -> None:
    assert _is_capacity_safe_stop(
        {
            "outcome": "pending",
            "error": "ValueError: Recovery location limit reached: 15.0 GiB allowed.",
        }
    )
    assert not _is_capacity_safe_stop(
        {"outcome": "applied", "error": "Recovery location limit reached"}
    )
    assert not _is_capacity_safe_stop({"outcome": "pending", "error": "Provider timeout"})


def test_historical_changes_keeps_latest_audited_plex_snapshot(tmp_path: Path) -> None:
    first = tmp_path / "first-summary.json"
    second = tmp_path / "second-summary.json"
    first.write_text(
        json.dumps(
            {
                "finished_at": "2026-01-01T00:00:00+00:00",
                "details": [
                    {
                        "inventory_id": 42,
                        "media_changes": {"album": ["Original", "Collection"]},
                        "plex_before": {"rating_key": "old"},
                    },
                    {
                        "inventory_id": 99,
                        "media_changes": {},
                        "plex_before": {"rating_key": "unchanged"},
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    second.write_text(
        json.dumps(
            {
                "finished_at": "2026-01-02T00:00:00+00:00",
                "details": [
                    {
                        "inventory_id": 42,
                        "media_changes": {"genre": [None, "Rock"]},
                        "plex_after": {"rating_key": "new"},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    second_result = tmp_path / "second-result.json"
    second_result.write_text(
        json.dumps(
            {
                "full_auto": {
                    "items": [
                        {
                            "path": r"M:\Music\artwork-only.mp3",
                            "proposed": {"album": "Billboard Top Dance Hits"},
                            "outcome": "applied",
                            "artwork_operation_ids": ["operation"],
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    second_payload = json.loads(second.read_text(encoding="utf-8"))
    second_payload["details"].append(
        {
            "inventory_id": 77,
            "path_before": r"M:\Music\artwork-only.mp3",
            "path_after": r"M:\Music\artwork-only.mp3",
            "media_changes": {},
            "plex_after": {"rating_key": "artwork"},
        }
    )
    second.write_text(json.dumps(second_payload), encoding="utf-8")

    interrupted_selection = tmp_path / "interrupted-selection.json"
    interrupted_events = tmp_path / "interrupted-events.jsonl"
    interrupted_selection.write_text(
        json.dumps(
            {
                "selected": [
                    {
                        "inventory_before": {
                            "inventory_id": 88,
                            "path": r"M:\Music\interrupted.mp3",
                        },
                        "plex_before": {"rating_key": "interrupted"},
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    interrupted_events.write_text(
        json.dumps(
            {
                "event": "decision_proposed",
                "path": r"M:\Music\interrupted.mp3",
                "proposed": {"album": "Ultimate 80s"},
                "observed_at": "2026-01-03T00:00:00+00:00",
            }
        )
        + "\n"
        + json.dumps(
            {
                "event": "track_completed",
                "path": r"M:\Music\interrupted.mp3",
                "outcome": "applied",
                "metadata_operation_id": "operation",
                "observed_at": "2026-01-03T00:00:00+00:00",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    changes, summaries = _historical_changes(
        [str(tmp_path / "*-summary.json")],
        [str(tmp_path / "*-events.jsonl")],
    )

    assert summaries == [first, second]
    assert set(changes) == {42, 77, 88, 99}
    assert changes[42].summary_path == second
    assert changes[42].result_path == second_result
    assert changes[42].plex_snapshot == {"rating_key": "new"}
    assert changes[88].summary_path == interrupted_selection
    assert changes[88].result_path == interrupted_events
    assert changes[77].risky_proposed_albums == ("Billboard Top Dance Hits",)
    assert changes[88].risky_proposed_albums == ("Ultimate 80s",)


def test_historical_changes_retains_capacity_safe_stop_after_later_success(
    tmp_path: Path,
) -> None:
    source = r"M:\Music\capacity.mp3"
    first = tmp_path / "first-summary.json"
    first.write_text(
        json.dumps(
            {
                "finished_at": "2026-01-01T00:00:00+00:00",
                "details": [
                    {
                        "inventory_id": 42,
                        "path_before": source,
                        "path_after": source,
                        "media_changes": {},
                        "plex_before": {"rating_key": "42"},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "first-result.json").write_text(
        json.dumps(
            {
                "full_auto": {
                    "items": [
                        {
                            "path": source,
                            "outcome": "pending",
                            "error": "Recovery location limit reached: capacity ceiling.",
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    second = tmp_path / "second-summary.json"
    second.write_text(
        json.dumps(
            {
                "finished_at": "2026-01-02T00:00:00+00:00",
                "details": [
                    {
                        "inventory_id": 42,
                        "path_before": source,
                        "path_after": source,
                        "media_changes": {"album": ["Collection", "Original Album"]},
                        "plex_after": {"rating_key": "42"},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "second-result.json").write_text(
        json.dumps({"full_auto": {"items": [{"path": source, "outcome": "applied"}]}}),
        encoding="utf-8",
    )

    changes, _summaries = _historical_changes([str(tmp_path / "*-summary.json")])

    assert changes[42].summary_path == second
    assert changes[42].capacity_safe_stop is True


def test_full_auto_windows_bound_interrupted_runs_and_classify_decisions() -> None:
    started = datetime(2026, 1, 1, tzinfo=UTC)
    next_started = started + timedelta(hours=3)
    events = [
        WorkflowActivityEventModel(
            operation_id="a" * 32,
            event_index=0,
            operation_kind="full_auto",
            event_type="STARTED",
            source_path="2 tracks",
            message="started",
            occurred_at=started,
        ),
        WorkflowActivityEventModel(
            operation_id="b" * 32,
            event_index=0,
            operation_kind="full_auto",
            event_type="STARTED",
            source_path="1 track",
            message="started",
            occurred_at=next_started,
        ),
        WorkflowActivityEventModel(
            operation_id="b" * 32,
            event_index=1,
            operation_kind="full_auto",
            event_type="COMPLETED",
            source_path="1 track",
            message="completed",
            occurred_at=next_started + timedelta(minutes=10),
        ),
    ]
    windows = _full_auto_windows(events)
    decision = ReviewDecisionModel(
        id="00000000-0000-4000-8000-000000000001",
        batch_id="00000000-0000-4000-8000-000000000002",
        inventory_record_id=1,
        candidate_id="candidate",
        path=r"M:\Music\track.mp3",
        decision="approved",
        reason=None,
        provider="musicbrainz-deep-research",
        provider_recording_id=None,
        provider_release_id=None,
        proposed_title="Track",
        proposed_artist="Artist",
        proposed_album="Album",
        proposed_date="2000",
        proposed_genre=None,
        proposed_composer=None,
        proposed_producer=None,
        proposed_publisher=None,
        keep_current_filename=False,
        confidence_score=0.99,
        decided_at=started + timedelta(hours=1),
    )

    assert windows[0] == (started, next_started)
    assert _was_automatic(decision, windows)
    decision.decided_at = next_started + timedelta(hours=1)
    assert not _was_automatic(decision, windows)


def test_current_original_release_authority_requires_structured_matching_album() -> None:
    inventory = SimpleNamespace(album="Original Artist Album")
    candidate = SimpleNamespace(
        album="Original Artist Album",
        recording_confidence_score=0.99,
        confidence_score=0.99,
        release_confidence_score=0.49,
        provider_recording_id="recording-id",
        release_group_id="release-group-id",
        provider_release_id="release-id",
        provider="musicbrainz-deep-research",
        query_summary=(
            f"{ORIGINAL_ALBUM_VERIFICATION_MARKER} plus independent structured catalog evidence."
        ),
    )

    assert _has_current_original_release_authority(inventory, candidate)  # type: ignore[arg-type]
    candidate.album = "Soundtrack Compilation"
    assert not _has_current_original_release_authority(  # type: ignore[arg-type]
        inventory, candidate
    )
    candidate.album = inventory.album
    candidate.provider = "acoustid+musicbrainz"
    candidate.query_summary = "Legacy exact fingerprint without current release proof."
    assert not _has_current_original_release_authority(  # type: ignore[arg-type]
        inventory, candidate
    )
    candidate.query_summary = (
        f"Canonical primary Album release context ({ORIGINAL_ALBUM_VERIFICATION_MARKER})."
    )
    assert _has_current_original_release_authority(inventory, candidate)  # type: ignore[arg-type]


def test_correction_risks_require_current_collection_or_various_artists_context() -> None:
    assert _collection_or_soundtrack_risks(  # type: ignore[arg-type]
        SimpleNamespace(album="Clueless: Original Motion Picture Soundtrack", album_artist="VA")
    ) == ["collection_or_soundtrack_title"]
    assert _collection_or_soundtrack_risks(  # type: ignore[arg-type]
        SimpleNamespace(album="Unknown Disc", album_artist="Various Artists")
    ) == ["various_artists_album_credit"]
    assert _collection_or_soundtrack_risks(  # type: ignore[arg-type]
        SimpleNamespace(album="Gold", album_artist="Earth, Wind & Fire")
    ) == ["ambiguous_catalog_title_requires_structured_verification"]
    assert not _collection_or_soundtrack_risks(  # type: ignore[arg-type]
        SimpleNamespace(album="The Long Run", album_artist="Eagles")
    )


def test_historical_change_without_current_structured_authority_is_rechecked() -> None:
    inventory = SimpleNamespace(album="Opaque Movie Title", album_artist="Artist")
    legacy = SimpleNamespace(
        album="Opaque Movie Title",
        recording_confidence_score=0.99,
        confidence_score=0.99,
        release_confidence_score=0.99,
        provider_recording_id="recording-id",
        release_group_id="release-group-id",
        provider_release_id="release-id",
        provider="musicbrainz-deep-research",
        query_summary="Legacy result without current original-release proof.",
        identification_run_id="run-id",
    )

    assert _current_original_release_risks(  # type: ignore[arg-type]
        inventory,
        legacy,
        {},
    ) == ["unverified_original_release"]
    legacy.query_summary = (
        f"{ORIGINAL_ALBUM_VERIFICATION_MARKER}, canonical primary Album release context."
    )
    assert not _current_original_release_risks(  # type: ignore[arg-type]
        inventory,
        legacy,
        {},
    )


def test_saved_structured_soundtrack_type_finds_an_opaque_movie_album_title() -> None:
    run_id = "00000000-0000-4000-8000-000000000701"
    group_id = "00000000-0000-4000-8000-000000000702"
    result = ProviderResultModel(
        id="00000000-0000-4000-8000-000000000703",
        identification_run_id=run_id,
        provider_lookup_job_id=None,
        provider="musicbrainz",
        result_kind="recording",
        external_id="00000000-0000-4000-8000-000000000704",
        payload=json.dumps(
            {
                "releases": [
                    {
                        "release_group_id": group_id,
                        "title": "The Waterboy",
                        "secondary_types": ["Soundtrack", "Compilation"],
                    }
                ]
            }
        ),
        from_cache=False,
        retrieved_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    risks = _release_type_risks([result])
    candidate = SimpleNamespace(identification_run_id=run_id, release_group_id=group_id)

    assert _provider_release_type_risks(candidate, risks) == [  # type: ignore[arg-type]
        "structured_release_type_compilation",
        "structured_release_type_soundtrack",
    ]


def test_automatic_keep_current_is_revisitable_but_manual_keep_current_is_protected() -> None:
    started = datetime(2026, 1, 1, tzinfo=UTC)
    decision = SimpleNamespace(
        decided_at=started + timedelta(minutes=5),
        proposed_album="Soundtrack",
    )
    candidate = SimpleNamespace(album="Original Album")
    windows = ((started, started + timedelta(minutes=10)),)

    assert _manual_review_protection(decision, candidate, windows) is None  # type: ignore[arg-type]
    decision.decided_at = started + timedelta(hours=1)
    assert (  # type: ignore[arg-type]
        _manual_review_protection(decision, candidate, windows) == "protected_keep_current_album"
    )
    decision.origin = "full_auto"
    assert _manual_review_protection(decision, candidate, windows) is None  # type: ignore[arg-type]
    decision.origin = "manual"
    decision.decided_at = started + timedelta(minutes=5)
    assert (  # type: ignore[arg-type]
        _manual_review_protection(decision, candidate, windows) == "protected_keep_current_album"
    )


def test_committed_path_successor_excludes_stale_inventory_path() -> None:
    original = r"M:\Music\Artist\Compilation\Track.mp3"
    renamed = r"M:\Music\Artist\Original Album\01 - Track.mp3"

    assert _has_committed_path_successor(original, {original.casefold(): renamed.casefold()})
    assert not _has_committed_path_successor(renamed, {original.casefold(): renamed.casefold()})
