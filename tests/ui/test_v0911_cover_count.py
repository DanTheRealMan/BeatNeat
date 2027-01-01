from datetime import UTC, datetime

from beatneat.application.activity_feed import COVER_UNDO, ActivityChunk, ActivityEntry
from beatneat.ui.activity_wiring import tool_undo_spec


def test_two_covers_on_one_song_are_one_file_and_two_operations():
    now = datetime.now(UTC)
    parts = tuple(ActivityChunk(op, 1, COVER_UNDO, title="song.flac") for op in ("second", "first"))
    entry = ActivityEntry(
        "covers",
        "tool",
        (),
        "Covers",
        "",
        now,
        now,
        undo_parts=parts,
        undo_operation=COVER_UNDO,
        count=2,
    )
    question = tool_undo_spec(entry)
    assert "1 file" in question.summary
    assert "2 files" not in question.confirm_label
    assert len(entry.undo_parts) == 2
