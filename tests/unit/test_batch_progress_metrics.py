import pytest

from beatneat.application.batch_progress_metrics import BatchProgressMetrics


def test_metrics_count_failed_partial_writes_and_distinct_ids_across_retries():
    metrics = BatchProgressMetrics({"C:/music/a.mp3": 1, "C:/music/b.mp3": 2})
    metrics.record(
        {
            "event": "metadata_applied",
            "path": "C:/music/a.mp3",
            "current": {"album": "Old", "genre": "Rock"},
            "proposed": {"album": "New", "genre": "Rock"},
            "target_path": "C:/music/new.mp3",
            "metadata_operation_id": "m1",
        }
    )
    metrics.record(
        {
            "event": "track_completed",
            "path": "C:/music/a.mp3",
            "outcome": "applied",
            "target_path": "C:/music/new.mp3",
        }
    )
    metrics.record(
        {
            "event": "track_completed",
            "path": "C:/music/new.mp3",
            "outcome": "no_changes",
            "progress_scope": "provider_retry_replay",
        }
    )
    metrics.record(
        {"event": "track_failed", "path": "C:/music/b.mp3", "artwork_operation_ids": ["a2"]}
    )
    result = metrics.snapshot(elapsed_seconds=1800)
    assert result["terminal_tracks"] == 2
    assert result["changed_tracks"] == 2
    assert result["metadata_fields_changed"] == {"album": 1}
    assert result["failed_tracks"] == 1
    assert result["outcomes"] == {"no_changes": 1, "failed": 1}
    assert result["plex_various_artists_departures"] is None


def test_cover_committed_with_metadata_counts_as_an_artwork_change():
    metrics = BatchProgressMetrics({"C:/music/a.mp3": 1})
    metrics.record(
        {
            "event": "artwork_applied",
            "path": "C:/music/a.mp3",
            "artwork_operation_ids": [],
            "metadata_operation_id": "m1",
            "artwork_committed_with_metadata": True,
        }
    )
    result = metrics.snapshot(elapsed_seconds=60)
    assert result["artwork_tracks"] == 1
    assert result["changed_tracks"] == 1


def test_unselected_events_cannot_expand_metrics_scope():
    metrics = BatchProgressMetrics({"C:/music/a.mp3": 1})
    metrics.record({"event": "track_completed", "path": "C:/unselected.mp3", "outcome": "applied"})
    assert metrics.snapshot(elapsed_seconds=60)["terminal_tracks"] == 0


@pytest.mark.parametrize(
    ("target", "operation", "expected"),
    [
        ("C:/music/Artist - Song.mp3", "committed", 1),
        ("C:/music/Artist - song.MP3", "committed", 1),
        ("C:/music/Artist - Song.mp3", None, 0),
        ("C:\\music\\Artist - song.mp3", "committed", 0),
        ("C:/music/Artist - song.mp3", "committed", 0),
    ],
)
def test_metadata_filename_metrics_preserve_case_but_normalize_separators(
    target, operation, expected
):
    source = "C:/music/Artist - song.mp3"
    metrics = BatchProgressMetrics({source: 1})
    event = {
        "event": "metadata_applied",
        "path": source,
        "target_path": target,
        "metadata_operation_id": operation,
        "current": {"album": "Collection"},
        "proposed": {"album": "Original Album"},
    }
    metrics.record(event)
    metrics.record(event)
    metrics.record(
        {
            "event": "track_completed",
            "path": target,
            "outcome": "no_changes",
            "progress_scope": "provider_retry_replay",
        }
    )
    result = metrics.snapshot(elapsed_seconds=60)
    assert result["selected_tracks"] == result["terminal_tracks"] == 1
    assert result["filename_tracks"] == expected
    assert result["changed_tracks"] == result["metadata_tracks"] == bool(operation)
    assert result["metadata_fields_changed"] == ({"album": 1} if operation else {})
