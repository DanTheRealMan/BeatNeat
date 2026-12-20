"""Desktop for 0.7.65: the Full Auto panel counts and names deferred album changes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from beatneat.ui.full_auto_panel import FullAutoDecisionPanel


def test_finished_panel_counts_deferred_album_changes(qtbot: Any, tmp_path: Path) -> None:
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    path = tmp_path / "Macy Gray - I Try.mp3"
    panel.begin((path,))
    message = (
        "The album change to 'On How Life Is' was deferred because its cover could not be "
        "fetched; confident title and artist fields were written, these approved values were "
        "not: album, date (proposed.not_written). The album is retried on a later pass."
    )
    panel.apply_event(
        {
            "event": "album_change_deferred",
            "path": str(path),
            "album_deferred": True,
            "album_deferred_message": message,
            "message": message,
        }
    )
    assert panel.queue_model.item(0, 5).text() == "Attention"
    assert panel.queue_model.item(0, 3).text().startswith("Album change not written")
    panel.set_finished(
        {
            "count": 1,
            "applied_count": 1,
            "album_change_deferred_count": 1,
            "items": [
                {
                    "path": str(path),
                    "outcome": "applied",
                    "applied": True,
                    "requires_attention": True,
                    "album_deferred": True,
                    "album_deferred_message": message,
                }
            ],
        }
    )
    assert panel.state_badge.text() == "Attention"
    assert "1 album change(s) deferred, cover unavailable (not written)" in (
        panel.summary_label.text()
    )


def test_finished_panel_without_deferred_albums_is_unchanged(qtbot: Any, tmp_path: Path) -> None:
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    path = tmp_path / "song.mp3"
    panel.begin((path,))
    panel.set_finished(
        {
            "count": 1,
            "applied_count": 1,
            "album_change_deferred_count": 0,
            "items": [{"path": str(path), "outcome": "applied", "applied": True}],
        }
    )
    assert panel.state_badge.text() == "Completed"
    assert "deferred" not in panel.summary_label.text()
