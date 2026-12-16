from __future__ import annotations

import json
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace

import pytest
from scripts.run_various_artists_batch import (
    _arguments,
    _assert_fresh_execution_artifacts,
    _batch_execution_order,
    _BatchEtaEstimator,
    _checkpoint_full_auto_run,
    _checkpoint_then_verify,
    _combine_full_auto_results,
    _committed_path_targets,
    _excluded_inventory_ids,
    _excluded_paths,
    _exclusion_artifact_audit,
    _field_audit,
    _is_under_excluded_prefix,
    _plex_identity_field_counts,
    _ProviderRetrySweep,
    _reusable_selection,
    _seeded_plex_tracks,
)

from beatneat.application.plex_integration import PlexTrack


@pytest.mark.parametrize("error", [RuntimeError("HTTP 503"), ValueError("connection failed")])
def test_processing_checkpoint_survives_final_verification_failure(tmp_path, error):
    path = tmp_path / "batch-processing-result.json"
    document = {
        "full_auto_runs": [
            {"items": [{"path": "renamed.mp3", "metadata_operation_id": "committed"}]}
        ]
    }

    def verify():
        assert json.loads(path.read_text(encoding="utf-8")) == document
        raise error

    with pytest.raises(type(error), match=str(error)):
        _checkpoint_then_verify(path, document, verify)
    assert json.loads(path.read_text(encoding="utf-8")) == document


def test_checkpoint_refuses_reused_prefix_before_verification(tmp_path):
    path = tmp_path / "batch-processing-result.json"
    path.write_text("old evidence", encoding="utf-8")

    def forbidden():
        pytest.fail("Verification must not run after checkpoint collision")

    with pytest.raises(RuntimeError, match="already has audit artifacts"):
        _checkpoint_then_verify(path, {}, forbidden)
    assert path.read_text(encoding="utf-8") == "old evidence"


def test_checkpoint_persists_without_changing_success_result(tmp_path):
    path = tmp_path / "batch-processing-result.json"
    result = {"items": [{"status": "synchronized"}]}
    assert _checkpoint_then_verify(path, {"completed": True}, lambda: result) is result
    assert json.loads(path.read_text(encoding="utf-8")) == {"completed": True}


def test_primary_and_retry_run_checkpoints_are_independent_immutable_artifacts(tmp_path):
    prefix = tmp_path / "batch"
    primary = {
        "batch_run_kind": "primary",
        "items": [{"path": "old.mp3", "target_path": "new.mp3"}],
    }
    retry = {"batch_run_kind": "provider_retry_replay", "items": [{"path": "retry.mp3"}]}
    first = _checkpoint_full_auto_run(prefix, 1, primary)
    second = _checkpoint_full_auto_run(prefix, 2, retry)
    assert first != second
    assert json.loads(first.read_text(encoding="utf-8"))["full_auto_run"] == primary
    assert json.loads(second.read_text(encoding="utf-8"))["full_auto_run"] == retry
    with pytest.raises(RuntimeError, match="already has audit artifacts"):
        _checkpoint_full_auto_run(prefix, 1, retry)


def test_checkpoint_io_failure_never_enters_verification(tmp_path, monkeypatch):
    import scripts.run_various_artists_batch as runner

    def fail_write(*args):
        raise OSError("disk full")

    monkeypatch.setattr(runner, "_write_json", fail_write)
    with pytest.raises(OSError, match="disk full"):
        _checkpoint_then_verify(
            tmp_path / "checkpoint.json", {}, lambda: pytest.fail("unexpected verification")
        )


def test_batch_position_attention_deduplicates_retry_and_uses_committed_target():
    item = {
        "path": "C:/music/source.mp3",
        "target_path": "C:/music/renamed.mp3",
        "applied": True,
        "outcome": "applied",
        "requires_attention": True,
        "release_position_review_required": True,
        "release_position_review": {"positions": {"track_number": 24}},
    }
    result = _combine_full_auto_results(
        [
            {"items": [{"path": item["path"], "outcome": "provider_retry_queued"}]},
            {"items": [item], "batch_run_kind": "provider_retry_replay"},
            {"items": [item]},
        ]
    )
    assert result["release_position_review_required_count"] == 1
    assert result["release_position_review_paths"] == [item["target_path"]]
    assert result["attention_count"] == 1 and result["applied_count"] == 1
    assert result["items"][0]["release_position_review"] == item["release_position_review"]


def test_batch_applied_plex_attention_deduplicates_committed_targets():
    item = {
        "path": "C:/Music/Old.mp3",
        "target_path": "C:/Music/New.mp3",
        "applied": True,
        "outcome": "applied",
        "requires_attention": True,
        "plex_review_required": True,
    }
    result = _combine_full_auto_results([{"items": [item]}, {"items": [item]}])
    assert result["applied_count"] == 1
    assert result["plex_review_required_count"] == 1
    assert result["plex_review_paths"] == [item["target_path"]]


def test_batch_preserves_unique_merge_operations_across_primary_and_retry_results():
    operation = {"operation_id": "merge-a", "album_container_merge_count": 2}
    combined = _combine_full_auto_results(
        [
            {"items": [], "plex_sync": {"lanes": {"first": operation}}},
            {
                "items": [],
                "batch_run_kind": "provider_retry_replay",
                "plex_sync": {
                    "lanes": {
                        "repeat": operation,
                        "second": {"operation_id": "merge-b", "album_container_merge_count": 1},
                    }
                },
            },
        ]
    )
    assert combined["plex_sync"]["album_container_merge_count"] == 3
    missing = _combine_full_auto_results(
        [{"items": [], "plex_sync": {"lanes": {"legacy": {"operation_id": "legacy"}}}}]
    )
    assert missing["plex_sync"]["album_container_merge_count"] is None


def test_plex_identity_counts_do_not_call_blank_or_unknown_artists_repaired():
    pairs = [
        ("Various Artists", "Various Artists"),
        (None, None),
        ("", " "),
        (None, "Audioslave"),
        ("Various Artists", "AC/DC"),
        ("Adele", "Adele"),
        ("Artist", "Changed Artist"),
    ]
    details = [
        {"plex_before": {"artist": before}, "plex_after": {"artist": after}}
        for before, after in pairs
    ]
    details.append({"plex_before": {"artist": "Artist"}, "plex_after": None})
    assert _plex_identity_field_counts(details, "artist") == {
        "repaired": 3,
        "named": 4,
        "various_artists": 1,
        "blank": 2,
        "unverified": 1,
    }


def test_execute_prefix_refuses_to_overwrite_interrupted_audit_evidence(tmp_path: Path) -> None:
    events = tmp_path / "proof-events.jsonl"
    events.write_text('{"event":"track_completed"}\n', encoding="utf-8")

    with pytest.raises(RuntimeError, match="fresh prefix"):
        _assert_fresh_execution_artifacts(
            events,
            tmp_path / "proof-result.json",
            tmp_path / "proof-summary.json",
        )


def test_execute_prefix_allows_a_fresh_audit_target(tmp_path: Path) -> None:
    _assert_fresh_execution_artifacts(
        tmp_path / "proof-events.jsonl",
        tmp_path / "proof-result.json",
        tmp_path / "proof-summary.json",
    )


def test_exclusion_artifacts_are_fail_closed_and_hash_bound(tmp_path: Path) -> None:
    artifact = tmp_path / "prior-selection.json"
    artifact.write_text(
        json.dumps({"selected": [{"path": r"M:\Music\Prior.mp3"}]}),
        encoding="utf-8",
    )

    assert _excluded_paths([artifact]) == {r"m:\music\prior.mp3"}
    assert _exclusion_artifact_audit([artifact, artifact]) == [
        {
            "path": str(artifact.absolute()),
            "sha256": "499b3d2be0b60f0c4b191b354255b2e0586f0e293f059905ee8f4e01c333f193",
        }
    ]

    with pytest.raises(RuntimeError, match="does not exist"):
        _excluded_paths([tmp_path / "missing.json"])
    invalid = tmp_path / "invalid.json"
    invalid.write_text("{not-json}", encoding="utf-8")
    with pytest.raises(RuntimeError, match="unreadable"):
        _excluded_paths([invalid])


def test_legacy_bom_exclusion_artifact_remains_valid_and_hash_bound(tmp_path: Path) -> None:
    artifact = tmp_path / "legacy-summary.json"
    artifact.write_text(
        json.dumps({"path": r"M:\Music\Legacy.mp3"}),
        encoding="utf-8-sig",
    )

    assert _excluded_paths([artifact]) == {r"m:\music\legacy.mp3"}
    assert _exclusion_artifact_audit([artifact])[0]["sha256"] == (
        "b4559789c65494066e893b9df46dd52f8393428e4573998965872a36a2c975df"
    )


def test_exclusion_uses_durable_inventory_identity_after_a_filename_change(
    tmp_path: Path,
) -> None:
    artifact = tmp_path / "prior-selection.json"
    artifact.write_text(
        json.dumps(
            {
                "selected": [
                    {
                        "inventory_before": {
                            "inventory_id": 42,
                            "path": r"M:\Music\Old Name.mp3",
                        }
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    assert _excluded_inventory_ids([artifact]) == {42}


def test_hash_bound_artifact_reference_can_bind_a_reusable_selection(tmp_path: Path) -> None:
    selection = tmp_path / "preview-selection.json"
    selection.write_text('{"selected":[]}', encoding="utf-8")

    assert _exclusion_artifact_audit([selection]) == [
        {
            "path": str(selection.absolute()),
            "sha256": "f32a24289ff811c29b3b7476059e82957706230bb55afa4e88bcddc74202af0e",
        }
    ]


def test_more_than_ten_thousand_tracks_requires_an_exact_reusable_selection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("sys.argv", ["runner", "--count", "12718"])
    with pytest.raises(SystemExit):
        _arguments()

    monkeypatch.setattr(
        "sys.argv",
        ["runner", "--count", "12718", "--selection", "exact-selection.json"],
    )
    assert _arguments().count == 12718


def test_large_batch_combines_independently_confirmed_full_auto_chunks() -> None:
    combined = _combine_full_auto_results(
        [
            {
                "items": [
                    {
                        "path": "one.mp3",
                        "processed": True,
                        "approved": True,
                        "applied": True,
                        "artwork_embedded": False,
                        "artwork_retry_required": False,
                        "preparation_mode": "trusted_local_plex_fast_path",
                        "outcome": "recovery_capacity_required",
                    }
                ],
                "count": 1,
                "processed_count": 1,
                "trusted_local_plex_fast_path_count": 1,
                "applied_count": 1,
                "recovery_capacity_required_count": 1,
                "recovery_capacity_block": {"message": "first capacity stop"},
                "cancelled": False,
                "operation_id": "operation-one",
                "timing": {
                    "total_seconds": 3.0,
                    "preparation_wait_seconds": 0.75,
                    "preparation_overlap_seconds": 2.0,
                    "plex_seconds": 0.5,
                },
                "plex_sync": {"lanes": {"repair_first": {"track_count": 1}}},
            },
            {
                "items": [
                    {
                        "path": "two.mp3",
                        "processed": True,
                        "approved": False,
                        "applied": False,
                        "artwork_embedded": False,
                        "artwork_retry_required": False,
                        "outcome": "no_changes_plex_synchronized",
                    }
                ],
                "count": 1,
                "processed_count": 1,
                "no_change_count": 1,
                "recovery_capacity_block": {"message": "latest capacity stop"},
                "cancelled": True,
                "stop_reason": "recovery_capacity_blocked",
                "operation_id": "operation-two",
                "timing": {
                    "total_seconds": 4.0,
                    "preparation_wait_seconds": 0.25,
                    "preparation_overlap_seconds": 1.5,
                    "plex_seconds": 0.25,
                },
                "plex_sync": {"lanes": {"repair_first": {"track_count": 1}}},
            },
        ]
    )

    assert combined["count"] == 2
    assert combined["processed_count"] == 2
    assert combined["trusted_local_plex_fast_path_count"] == 1
    assert combined["applied_count"] == 1
    assert combined["no_change_count"] == 1
    assert combined["recovery_capacity_required_count"] == 1
    assert combined["recovery_capacity_block"] == {"message": "latest capacity stop"}
    assert combined["cancelled"] is True
    assert combined["stop_reason"] == "recovery_capacity_blocked"
    assert combined["chunk_count"] == 2
    assert combined["timing"]["total_seconds"] == 7.0
    assert combined["timing"]["preparation_wait_seconds"] == 1.0
    assert combined["timing"]["preparation_overlap_seconds"] == 3.5
    assert combined["timing"]["plex_seconds"] == 0.75
    assert set(combined["plex_sync"]["lanes"]) == {
        "chunk_1_repair_first",
        "chunk_2_repair_first",
    }


def test_provider_retry_replay_replaces_stale_path_outcome_without_inflating_totals() -> None:
    common = {
        "processed": True,
        "approved": False,
        "artwork_embedded": False,
        "artwork_retry_required": False,
    }
    combined = _combine_full_auto_results(
        [
            {
                "items": [
                    {
                        **common,
                        "path": "same.mp3",
                        "applied": False,
                        "outcome": "provider_retry_queued",
                    }
                ],
                "operation_id": "primary",
            },
            {
                "items": [
                    {
                        **common,
                        "path": "same.mp3",
                        "approved": True,
                        "applied": True,
                        "outcome": "applied",
                    }
                ],
                "operation_id": "replay",
                "batch_run_kind": "provider_retry_replay",
            },
        ]
    )

    assert combined["count"] == 1
    assert combined["processed_count"] == 1
    assert combined["applied_count"] == 1
    assert combined["provider_retry_queued_count"] == 0
    assert combined["provider_retry_replay_count"] == 1
    assert combined["provider_retry_replay_attempt_count"] == 1
    assert combined["provider_retry_replayed_path_count"] == 1
    assert combined["provider_retry_repeated_path_count"] == 0
    assert combined["provider_retry_max_path_replays"] == 1
    assert combined["provider_retry_never_replayed_path_count"] == 0


def test_provider_retry_sweep_prioritizes_every_deferred_path_before_repeating() -> None:
    first = Path(r"M:\Music\First.mp3")
    second = Path(r"M:\Music\Second.mp3")
    third = Path(r"M:\Music\Third.mp3")
    deferred = {
        str(first).casefold(): first,
        str(second).casefold(): second,
        str(third).casefold(): third,
    }
    sweep = _ProviderRetrySweep()

    assert sweep.scope(deferred) == [first, second, third]
    sweep.record([first, second])
    assert sweep.scope(deferred) == [third]
    assert sweep.final_wave_limit(deferred, wave_size=2) == 1

    sweep.record([third])
    assert sweep.scope(deferred) == [first, second, third]
    assert sweep.final_wave_limit(deferred, wave_size=2) == 2


def test_combined_plex_repair_counts_use_unique_physical_paths() -> None:
    combined = _combine_full_auto_results(
        [
            {
                "items": [],
                "plex_sync": {
                    "repaired_paths": ["C:/Music/One.mp3"],
                    "album_identity_repaired_paths": [],
                    "field_repaired_paths": {"artist": ["C:/Music/One.mp3"]},
                    "lanes": {},
                },
            },
            {
                "items": [],
                "plex_sync": {
                    "repaired_paths": ["c:/music/ONE.mp3", "C:/Music/Two.mp3"],
                    "album_identity_repaired_paths": ["C:/Music/Two.mp3"],
                    "field_repaired_paths": {
                        "artist": ["c:/music/ONE.mp3"],
                        "album_artist": ["C:/Music/Two.mp3"],
                        "album": ["C:/Music/Two.mp3"],
                    },
                    "lanes": {},
                },
            },
        ]
    )

    plex_sync = combined["plex_sync"]
    assert plex_sync["tracks_repaired_count"] == 2
    assert plex_sync["artist_repaired_count"] == 1
    assert plex_sync["album_identity_repaired_count"] == 1
    assert plex_sync["field_repaired_counts"] == {
        "artist": 1,
        "album_artist": 1,
        "album": 1,
    }


def test_batch_eta_expands_chunk_local_prediction_to_the_complete_remaining_scope() -> None:
    estimator = _BatchEtaEstimator(total_tracks=5_000, chunk_size=256)

    first = estimator.globalize(
        completed_offset=0,
        chunk_completed=128,
        chunk_total=256,
        chunk_eta_seconds=120,
        elapsed_seconds=120,
    )
    estimator.record_chunk(track_count=256, elapsed_seconds=480)
    later = estimator.globalize(
        completed_offset=256,
        chunk_completed=128,
        chunk_total=256,
        chunk_eta_seconds=100,
        elapsed_seconds=100,
    )

    assert first["eta_scope"] == "complete_batch"
    assert first["chunk_eta_seconds"] == 120
    assert first["eta_seconds"] > 4_000
    assert later["eta_seconds"] > 4_000
    assert later["eta_phase"] in {"current_chunk", "future_chunks"}


def test_batch_eta_does_not_dilute_current_slow_mix_with_prior_cheap_chunk():
    estimator = _BatchEtaEstimator(total_tracks=128, chunk_size=32)
    estimator.record_chunk(track_count=32, elapsed_seconds=0.32)
    estimate = estimator.globalize(
        completed_offset=32,
        chunk_completed=16,
        chunk_total=32,
        chunk_eta_seconds=160,
        elapsed_seconds=160,
    )
    assert estimate["future_chunk_eta_seconds"] == 640
    assert estimate["eta_confidence"] == "provisional"
    assert "future_provider_retries" in estimate["eta_excludes"]


def test_saved_selection_seeds_exact_plex_path_identities_without_catalog_reload() -> None:
    track = PlexTrack(
        rating_key="42",
        file_path="/music/Artist - Track.mp3",
        title="Track",
        artist="Various Artists",
        album="Compilation",
        date="1999",
        has_artwork=True,
    )
    model = SimpleNamespace(path=r"M:\Music\Artist - Track.mp3")
    mapper = SimpleNamespace(to_plex=lambda path: "/music/" + PureWindowsPath(path).name)

    seeded = _seeded_plex_tracks([(track, model)], mapper=mapper)  # type: ignore[arg-type]

    assert seeded == [
        PlexTrack(
            rating_key="42",
            file_path="/music/Artist - Track.mp3",
            title="Track",
            artist="Various Artists",
            album="Compilation",
            date="1999",
            has_artwork=True,
            matched_path="/music/Artist - Track.mp3",
            match_strategy="batch_selection_exact_path",
        )
    ]


def test_fixed_batch_members_can_be_execution_ordered_by_artist_album_cohort() -> None:
    pairs = [
        (
            SimpleNamespace(artist="Various Artists", album="Compilation"),
            SimpleNamespace(
                artist="Zed",
                album="Second",
                normalized_path="z-second.mp3",
            ),
        ),
        (
            SimpleNamespace(artist="Various Artists", album="Compilation"),
            SimpleNamespace(
                artist="Alpha",
                album="First",
                normalized_path="alpha-first.mp3",
            ),
        ),
        (
            SimpleNamespace(artist="Various Artists", album="Compilation"),
            SimpleNamespace(
                artist="Zed",
                album="First",
                normalized_path="zed-first.mp3",
            ),
        ),
    ]

    ordered = sorted(pairs, key=_batch_execution_order)  # type: ignore[arg-type]

    assert [pair[1].normalized_path for pair in ordered] == [
        "alpha-first.mp3",
        "zed-first.mp3",
        "z-second.mp3",
    ]


def test_committed_managed_apply_target_can_resume_an_immutable_selection() -> None:
    event = SimpleNamespace(
        operation_id="a" * 32,
        parent_operation_id=None,
        transaction_kind="file_apply",
        event_type="COMMITTED",
        payload_document=json.dumps(
            {
                "before": {"path": r"M:\Music\Old Name.mp3"},
                "after": {"path": r"M:\Music\Artist - Title.mp3"},
            }
        ),
    )

    assert _committed_path_targets([event]) == {  # type: ignore[list-item]
        r"m:\music\old name.mp3": r"m:\music\artist - title.mp3"
    }


def test_reusable_selection_revalidates_exact_inventory_identity(tmp_path: Path) -> None:
    source = tmp_path / "Artist - Track.mp3"
    source.write_bytes(b"media")
    selection_path = tmp_path / "selection.json"
    selection_path.write_text(
        json.dumps(
            {
                "selected": [
                    {
                        "inventory_before": {"inventory_id": 42, "path": str(source)},
                        "plex_before": {"rating_key": "plex-42", "artist": "Various Artists"},
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    model = SimpleNamespace(id=42, path=str(source), status="ok", metadata_state="read")

    selected = _reusable_selection(
        selection_path,
        inventory_by_id={42: model},  # type: ignore[arg-type]
        requested_count=1,
    )

    assert selected == [({"rating_key": "plex-42", "artist": "Various Artists"}, model)]


def test_reusable_selection_rejects_a_moved_or_missing_exact_source(tmp_path: Path) -> None:
    original = tmp_path / "Original.mp3"
    current = tmp_path / "Renamed.mp3"
    current.write_bytes(b"media")
    selection_path = tmp_path / "selection.json"
    selection_path.write_text(
        json.dumps(
            {
                "selected": [
                    {
                        "inventory_before": {"inventory_id": 7, "path": str(original)},
                        "plex_before": {"rating_key": "plex-7", "artist": "Various Artists"},
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    model = SimpleNamespace(id=7, path=str(current), status="ok", metadata_state="read")

    with pytest.raises(RuntimeError, match="no longer an exact readable"):
        _reusable_selection(
            selection_path,
            inventory_by_id={7: model},  # type: ignore[arg-type]
            requested_count=1,
        )


def test_reusable_selection_follows_an_exact_committed_filename_target(tmp_path: Path) -> None:
    original = tmp_path / "Original.mp3"
    current = tmp_path / "Artist - Track.mp3"
    current.write_bytes(b"media")
    selection_path = tmp_path / "selection.json"
    selection_path.write_text(
        json.dumps(
            {
                "selected": [
                    {
                        "inventory_before": {"inventory_id": 7, "path": str(original)},
                        "plex_before": {"rating_key": "plex-7", "artist": "Various Artists"},
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    model = SimpleNamespace(id=7, path=str(current), status="ok", metadata_state="read")

    selected = _reusable_selection(
        selection_path,
        inventory_by_id={7: model},  # type: ignore[arg-type]
        requested_count=1,
        committed_filename_targets={
            str(original).casefold(): str(current).casefold(),
        },
    )

    assert selected == [({"rating_key": "plex-7", "artist": "Various Artists"}, model)]


def test_reusable_selection_resolves_a_committed_filename_cycle_to_current_inventory(
    tmp_path: Path,
) -> None:
    original = tmp_path / "Artist - Mony Mony.mp3"
    alternate = tmp_path / "Artist - Mony, Mony.mp3"
    original.write_bytes(b"media")
    selection_path = tmp_path / "selection.json"
    selection_path.write_text(
        json.dumps(
            {
                "selected": [
                    {
                        "inventory_before": {"inventory_id": 7, "path": str(original)},
                        "plex_before": {"rating_key": "plex-7", "artist": "Various Artists"},
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    model = SimpleNamespace(id=7, path=str(original), status="ok", metadata_state="read")

    selected = _reusable_selection(
        selection_path,
        inventory_by_id={7: model},  # type: ignore[arg-type]
        requested_count=1,
        committed_filename_targets={
            str(original).casefold(): str(alternate).casefold(),
            str(alternate).casefold(): str(original).casefold(),
        },
    )

    assert selected == [({"rating_key": "plex-7", "artist": "Various Artists"}, model)]


def test_folder_exclusion_uses_path_boundaries() -> None:
    excluded = (Path(r"M:\Music\Unfiled"),)

    assert _is_under_excluded_prefix(Path(r"M:\Music\Unfiled\A\Track.mp3"), excluded)
    assert _is_under_excluded_prefix(Path(r"M:\Music\Unfiled"), excluded)
    assert not _is_under_excluded_prefix(Path(r"M:\Music\Unfiled Archive\Track.mp3"), excluded)
    assert not _is_under_excluded_prefix(
        Path(r"M:\Music\Device Copies\Electronica\Track.mp3"), excluded
    )


def test_reusable_selection_rejects_an_excluded_folder_member(tmp_path: Path) -> None:
    excluded_root = tmp_path / "Unfiled"
    excluded_root.mkdir()
    source = excluded_root / "Artist - Track.mp3"
    source.write_bytes(b"media")
    selection_path = tmp_path / "selection.json"
    selection_path.write_text(
        json.dumps(
            {
                "selected": [
                    {
                        "inventory_before": {"inventory_id": 42, "path": str(source)},
                        "plex_before": {"rating_key": "plex-42", "artist": "Various Artists"},
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    model = SimpleNamespace(id=42, path=str(source), status="ok", metadata_state="read")

    with pytest.raises(RuntimeError, match="no longer an exact readable"):
        _reusable_selection(
            selection_path,
            inventory_by_id={42: model},  # type: ignore[arg-type]
            requested_count=1,
            excluded_prefixes=(excluded_root,),
        )


def test_field_audit_reports_every_managed_tag_and_plex_subset() -> None:
    audit = _field_audit(
        [
            {
                "media_changes": {"genre": [None, "Rock"], "publisher": [None, "Label"]},
                "media_after": {
                    "title": "Track",
                    "artist": "Artist",
                    "album_artist": "Artist",
                    "album": "Album",
                    "date": "1971",
                    "genre": "Rock",
                    "composer": "Writer",
                    "producer": "Producer",
                    "publisher": "Label",
                    "artwork_count": 1,
                },
            }
        ],
        [
            {
                "proposed": {
                    "title": "Track",
                    "artist": "Artist",
                    "album_artist": "Artist",
                    "album": "Album",
                    "date": "1971",
                    "genre": "Rock",
                    "composer": "Writer",
                    "producer": "Producer",
                    "publisher": "Label",
                    "artwork": {"provider": "coverartarchive"},
                }
            }
        ],
    )

    assert audit["actual_media_change_counts"]["genre"] == 1
    assert audit["actual_media_change_counts"]["publisher"] == 1
    assert audit["actual_media_change_counts"]["producer"] == 0
    assert audit["final_media_population_counts"]["composer"] == 1
    assert audit["confident_proposal_population_counts"]["artwork"] == 1
    assert audit["plex_direct_fields"] == [
        "title",
        "artist",
        "album_artist",
        "album",
        "date",
        "artwork",
    ]
