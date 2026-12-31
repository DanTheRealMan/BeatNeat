"""Desktop regressions using invented events and offline services."""

from datetime import UTC, datetime
from typing import Any
from unittest.mock import Mock

from beatneat.application.activity_feed import ActivityEntry, _workflow_title
from beatneat.ui.activity_workspace import ActivityCallbacks, ActivityRow, UndoState


def test_undo_is_not_itself_undone(qtbot: Any) -> None:
    now = datetime.now(UTC)
    for title, later in (("Restored the Plex artist Rain", False), ("Edited Rain", True)):
        entry = ActivityEntry("one", "plex", ("plex",), title, "Plex", now, now, "undone")
        row = ActivityRow(
            entry, ActivityCallbacks(*(Mock() for _ in range(8))), UndoState(lambda _: False)
        )
        qtbot.addWidget(row)
        assert ("undone later" in row.detail_label.text()) == later


def test_sync_partial_and_cancel_are_never_finished() -> None:
    start = "Confirmed targeted Plex synchronization started."
    for state, last, expected in (
        ("CANCELLED", "Plex synchronization cancelled.", "cancelled"),
        ("COMPLETED", "Plex accepted 2 changes. 1 request to Plex failed.", "attention"),
        (
            "COMPLETED",
            "Plex synchronization cancelled. Before that Plex accepted 2 covers.",
            "cancelled",
        ),
        ("FAILED", "Plex synchronization request failed.", "failed"),
    ):
        title = _workflow_title("plex_sync", start, last, state)[0]
        assert title.startswith("Sync to Plex") and expected in title
    assert "finished" not in _workflow_title("research", "Identify", "", "PARTIAL")[0]


def test_artist_undo_names_every_item() -> None:
    from beatneat.application.activity_feed import PLEX_ARTIST_UNDO, ActivityChunk
    from beatneat.ui.change_undo import change_undo_question

    now = datetime.now(UTC)
    parts = tuple(ActivityChunk(name, 1, PLEX_ARTIST_UNDO, title=name) for name in ("Rain", "Sun"))
    entry = ActivityEntry(
        "a",
        "plex",
        ("plex",),
        "Artists",
        "",
        now,
        now,
        undo_parts=parts,
        undo_operation=PLEX_ARTIST_UNDO,
    )
    assert [row.track for row in change_undo_question(entry, "").rows] == ["Rain", "Sun"]
