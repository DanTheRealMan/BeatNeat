from __future__ import annotations

import json
from pathlib import Path

import pytest
from scripts.run_plex_artist_repair import (
    _artist_items,
    _converged_artist_refresh_paths,
    _orphaned_artist_items,
    _path_key,
    _revalidated_source_stat,
    _selection_digest,
    _validated_entries,
    execute_selection,
    historical_inventory_ids,
    historical_inventory_paths,
)
from tests.retry_clock import clock_with_sleep


def test_path_key_does_not_resolve_a_mapped_network_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unstable_resolve(_path: Path, *, strict: bool = False) -> Path:
        del strict
        raise AssertionError("mapped-drive resolution must not participate in exact identity")

    monkeypatch.setattr(Path, "resolve", unstable_resolve)

    assert _path_key(r"M:\Music\Artist - Title.mp3") == _path_key(
        Path(r"m:\music\ARTIST - TITLE.mp3")
    )


def test_historical_artist_repair_scope_requires_plex_evidence_and_excludes_unfiled(
    tmp_path: Path,
) -> None:
    summary = tmp_path / "batch-summary.json"
    summary.write_text(
        json.dumps(
            {
                "details": [
                    {
                        "inventory_id": 1,
                        "path_after": r"M:\Music\Artist\one.mp3",
                        "plex_verification": {"status": "synchronized"},
                    },
                    {
                        "inventory_id": 2,
                        "path_before": r"M:\Music\Artist\two.mp3",
                        "plex_after": {"rating_key": "2"},
                    },
                    {
                        "inventory_id": 3,
                        "path_after": r"M:\Music\Unfiled\three.mp3",
                        "plex_verification": {"status": "different"},
                    },
                    {
                        "inventory_id": 4,
                        "path_after": r"M:\Music\Artist\four.mp3",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "ignored-final-summary.json").write_text(
        json.dumps(
            {
                "details": [
                    {
                        "inventory_id": 5,
                        "path_after": r"M:\Music\Artist\five.mp3",
                        "plex_after": {"rating_key": "5"},
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    inventory_ids, artifacts = historical_inventory_ids(
        [str(tmp_path / "*-summary.json")],
        exclude_prefixes=(Path(r"M:\Music\Unfiled"),),
    )

    assert inventory_ids == (1, 2)
    assert len(artifacts) == 1
    assert artifacts[0]["path"] == str(summary)
    assert artifacts[0]["eligible_detail_count"] == 2
    assert len(artifacts[0]["sha256"]) == 64


def test_historical_artist_repair_scope_includes_completed_event_only_tracks(
    tmp_path: Path,
) -> None:
    events = tmp_path / "interrupted-events.jsonl"
    events.write_text(
        "\n".join(
            json.dumps(event)
            for event in (
                {
                    "event": "track_completed",
                    "path": r"M:\Music\Artist\applied.mp3",
                    "outcome": "applied",
                },
                {
                    "event": "track_completed",
                    "path": r"M:\Music\Artist\no-change.mp3",
                    "outcome": "no_changes",
                },
                {
                    "event": "track_started",
                    "path": r"M:\Music\Artist\unfinished.mp3",
                },
                {
                    "event": "track_completed",
                    "path": r"M:\Music\Unfiled\excluded.mp3",
                },
            )
        )
        + "\n{incomplete",
        encoding="utf-8",
    )

    paths, artifacts = historical_inventory_paths(
        [str(tmp_path / "*-events.jsonl")],
        exclude_prefixes=(Path(r"M:\Music\Unfiled"),),
    )

    assert paths == (
        r"M:\Music\Artist\applied.mp3",
        r"M:\Music\Artist\no-change.mp3",
    )
    assert len(artifacts) == 1
    assert artifacts[0]["path"] == str(events)
    assert artifacts[0]["eligible_event_count"] == 2
    assert len(artifacts[0]["sha256"]) == 64


def test_artist_repair_filters_to_exact_track_artist_differences() -> None:
    comparison = {
        "items": [
            {
                "source_path": r"C:\Music\one.mp3",
                "rating_key": "1",
                "status": "different",
                "differences": {"artist": ("Right", "Wrong")},
            },
            {
                "source_path": r"C:\Music\two.mp3",
                "rating_key": "2",
                "status": "different",
                "differences": {"album_artist": ("Right", "Wrong")},
            },
            {
                "source_path": r"C:\Music\outside.mp3",
                "rating_key": "3",
                "status": "different",
                "differences": {"artist": ("Right", "Wrong")},
            },
        ]
    }

    selected = _artist_items(comparison, {r"c:\music\one.mp3", r"c:\music\two.mp3"})

    assert [item["rating_key"] for item in selected] == ["1"]


def test_artist_enrichment_refreshes_only_tracks_repaired_in_this_execution() -> None:
    comparison = {
        "items": [
            {"source_path": r"C:\Music\new.mp3", "differences": {}},
            {"source_path": r"C:\Music\historical.mp3", "differences": {}},
            {
                "source_path": r"C:\Music\residual.mp3",
                "differences": {"artist": ("Expected", "Current")},
            },
        ]
    }

    paths = _converged_artist_refresh_paths(
        comparison,
        {_path_key(r"C:\Music\new.mp3"), _path_key(r"C:\Music\residual.mp3")},
    )

    assert paths == {r"C:\Music\new.mp3"}


def test_artist_repair_classifies_orphaned_plex_album_hierarchy() -> None:
    orphaned = {
        "source_path": r"C:\Music\orphaned.mp3",
        "artist_rating_key": None,
        "artwork_rating_key": "album-42",
    }
    healthy = {
        "source_path": r"C:\Music\healthy.mp3",
        "artist_rating_key": "artist-7",
        "artwork_rating_key": "album-7",
    }

    assert _orphaned_artist_items([orphaned, healthy]) == [orphaned]


def test_artist_repair_selection_digest_rejects_member_mutation() -> None:
    entries = [{"inventory_id": 1, "path": r"C:\Music\one.mp3"}]
    selection = {
        "schema_version": 1,
        "selected": entries,
        "selection_sha256": _selection_digest(entries),
    }
    entries[0]["path"] = r"C:\Music\changed.mp3"

    with pytest.raises(RuntimeError, match="digest"):
        _validated_entries(selection)


def test_empty_artist_repair_selection_is_a_safe_noop() -> None:
    selection = {
        "schema_version": 1,
        "selected": [],
        "selection_sha256": _selection_digest([]),
    }

    result = execute_selection(object(), selection)  # type: ignore[arg-type]

    assert result["selected_count"] == 0
    assert result["metadata_update_count"] == 0
    assert result["plex_match_invoked"] is False


def test_artist_repair_retries_a_transient_network_source_stat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "track.mp3"
    source.write_bytes(b"source")
    calls = 0
    expected = source.stat()

    def transient_stat(_path: Path) -> object:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("temporary share miss")
        return expected

    monkeypatch.setattr(Path, "stat", transient_stat)
    monkeypatch.setattr("scripts.run_plex_artist_repair.time", clock_with_sleep())

    result = _revalidated_source_stat(source)

    assert result is expected
    assert calls == 2
