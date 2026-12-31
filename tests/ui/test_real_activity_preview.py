"""Undo of a file edit must explain the reverse change, even for an untagged song."""

from dataclasses import replace
from datetime import UTC, datetime

from beatneat.application.activity_feed import (
    ActivityEntry,
    ActivityTrack,
    FieldChange,
    ScanDescription,
    TagWriteDescription,
)
from beatneat.ui.activity_labels import entry_words
from beatneat.ui.activity_wiring import tool_undo_spec


def _edited(*tracks: ActivityTrack) -> ActivityEntry:
    now = datetime.now(UTC)
    return ActivityEntry(
        "edit",
        "tool",
        ("file_changes",),
        "Edited tags",
        "Verified backups",
        now,
        now,
        count=len(tracks),
        writes_files=True,
        tracks=tracks,
    )


def test_undo_names_each_file_even_if_neither_had_a_title() -> None:
    paths = ("First/Take.wav", "Second/Take.wav")
    spec = tool_undo_spec(
        _edited(
            *(
                ActivityTrack(
                    "Untitled track · Unknown artist",
                    "tags written",
                    path,
                    tag_write=TagWriteDescription(False, None, None, None),
                )
                for path in paths
            )
        )
    )
    assert len(spec.rows) == 2
    for row, path in zip(spec.rows, paths, strict=True):
        assert path in row.track
        assert row.tooltip == path
        assert row.before == "Edited tags"
        assert row.after == "Tags from the verified backup"


def test_undo_shows_the_journal_changes_in_reverse_including_removed_values() -> None:
    track = ActivityTrack(
        "First light",
        "Title and album changed",
        "Album/Dawn.flac",
        changes=(
            FieldChange("title", "Title", "First light", "Dawn"),
            FieldChange("album", "Album", "North", None),
        ),
        tag_write=TagWriteDescription(False, None, None, None),
    )
    rows = tool_undo_spec(_edited(track)).rows
    assert [(row.field, row.before, row.after) for row in rows] == [
        ("Title", "Dawn", "First light"),
        ("Album", None, "North"),
    ]
    assert all(row.file == track.path and row.tooltip == track.path for row in rows)


def test_interrupted_scan_does_not_call_files_seen_the_total() -> None:
    now = datetime.now(UTC)
    entry = ActivityEntry(
        "scan",
        "read",
        ("scans",),
        "Scan interrupted",
        "100 of 100 files read",
        now,
        now,
        count=100,
        description=ScanDescription("interrupted", 100, 0, False),
    )
    _, detail = entry_words(entry)
    assert "100 files read so far" in detail
    assert "100 of 100" not in detail


def test_scan_without_any_files_warns_to_check_the_drive_in_activity() -> None:
    now = datetime.now(UTC)
    entry = ActivityEntry(
        "scan",
        "read",
        ("scans",),
        "Scan finished",
        "0 files read",
        now,
        now,
        count=0,
        description=ScanDescription("completed", 0, 0, False),
    )
    title, detail = entry_words(entry)
    assert "No music files found" in detail
    assert "Check the folders and drives" in detail
    assert title == "Scan"
    offline = replace(entry, description=ScanDescription("completed", 0, 0, False, True))
    assert "unavailable" in entry_words(offline)[1]
    partial = replace(offline, count=3, description=ScanDescription("completed", 3, 0, False, True))
    detail = entry_words(partial)[1]
    assert "unavailable" in detail and "3 files read" in detail
    assert "so far" not in detail
