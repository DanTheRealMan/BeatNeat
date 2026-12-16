"""Album mode compares proposed fields and keeps individual decisions visible."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

from PySide6.QtCore import Qt

from beatneat.ui.review_album_dialog import ReviewAlbumDialog
from beatneat.ui.review_album_presentation import AlbumCovers

if TYPE_CHECKING:
    from pytestqt.qtbot import QtBot

    from beatneat.automation.service import AutomationService


def _track(path: Path, number: int, state: str, proposal: str) -> dict[str, Any]:
    return {
        "path": str(path),
        "current_title": path.stem,
        "disc": 1,
        "track": number,
        "proposal": {
            "proposed_title": path.stem,
            "reason": "The release track matches by audio fingerprint.",
            "provider": "synthetic",
        },
        "proposed_album": proposal,
        "proposed_date": "2021",
        "fields": [
            {"name": "title", "current": path.stem, "proposed": path.stem},
            {"name": "album", "current": "Harvest Songs", "proposed": proposal},
            {"name": "artist", "current": "Skylarks", "proposed": "The Skylarks"},
            {"name": "genre", "current": "Folk", "proposed": None},
        ],
        "state": state,
        "reasons": ("The proposed album differs from the other tracks.",)
        if state == "separate"
        else (),
    }


def _show(qtbot: QtBot, tmp_path: Path) -> tuple[ReviewAlbumDialog, list, list]:
    first, second, different = (tmp_path / f"{title}.mp3" for title in ("Iris", "Orchard", "Dawn"))
    calls: list[tuple[str, dict[str, Any]]] = []
    blockers: list[tuple[Path, ...]] = []

    def invoke(operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append((operation, arguments))
        state = "approved" if operation == "review.album.approve" else "ready"
        return {
            "album": "Late Harvest",
            "album_artist": "The Skylarks",
            "folder": str(tmp_path),
            "review_id": f"{state}-snapshot",
            "tracks": [
                _track(first, 1, state, "Harvest Songs"),
                _track(second, 2, state, "Harvest Songs"),
                _track(different, 3, "separate", "Dawn EP"),
            ],
        }

    def read_service() -> AutomationService:
        return cast(
            "AutomationService",
            SimpleNamespace(
                operation_runs=SimpleNamespace(background=False, stop=lambda: None), invoke=invoke
            ),
        )

    dialog = ReviewAlbumDialog(
        first,
        read_service,
        approve_blocker=blockers.append,
        write_blocker=lambda _paths: None,
        read_covers=lambda _service, _path, _rows: AlbumCovers(),
    )
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(dialog.approve_button.isEnabled)
    return dialog, calls, blockers


def _headers(dialog: ReviewAlbumDialog) -> list[str]:
    return [
        dialog.table.horizontalHeaderItem(column).text()
        for column in range(dialog.table.columnCount())
    ]


def test_album_dialog_approves_only_agreeing_tracks_and_opens_an_individual(
    qtbot: QtBot, tmp_path: Path
) -> None:
    dialog, calls, blockers = _show(qtbot, tmp_path)
    first, second, different = (tmp_path / f"{title}.mp3" for title in ("Iris", "Orchard", "Dawn"))
    assert not dialog.preview_button.isEnabled()
    state = _headers(dialog).index("State")
    reason = _headers(dialog).index("Reason")
    assert dialog.table.item(2, state).text() == "Review individually"
    assert "differs" in dialog.table.item(2, reason).text()
    dialog.table.selectRow(2)
    assert "differs" in dialog.detail.text()
    assert "audio fingerprint" in dialog.evidence.text()
    qtbot.mouseClick(dialog.approve_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(dialog.preview_button.isEnabled)
    assert blockers == [(first, second)]
    assert calls == [
        ("review.album.inspect", {"path": str(first)}),
        ("review.album.approve", {"path": str(first), "review_id": "ready-snapshot"}),
    ]
    dialog.table.selectRow(2)
    with qtbot.waitSignal(dialog.open_track) as opened:
        qtbot.mouseClick(dialog.track_button, Qt.MouseButton.LeftButton)
    assert opened.args == [different]


def test_album_table_marks_changed_cells_and_discloses_current_value(
    qtbot: QtBot, tmp_path: Path
) -> None:
    dialog, _, _ = _show(qtbot, tmp_path)
    album = _headers(dialog).index("Album")
    changed = dialog.table.item(2, album)
    unchanged = dialog.table.item(0, album)
    assert changed.text() == "→ Dawn EP"
    assert "Current: Harvest Songs" in changed.toolTip()
    assert unchanged.text() == "Harvest Songs"
    assert changed.foreground() != unchanged.foreground()
    assert changed.font().bold()


def test_album_table_hides_fields_without_proposals_but_details_keep_current_values(
    qtbot: QtBot, tmp_path: Path
) -> None:
    dialog, _, _ = _show(qtbot, tmp_path)
    assert "Artist" in _headers(dialog)
    assert "Genre" not in _headers(dialog)
    labels = [dialog.comparison.item(row, 0).text() for row in range(dialog.comparison.rowCount())]
    genre = labels.index("Genre")
    assert dialog.comparison.item(genre, 1).text() == "Folk"
    assert dialog.comparison.item(genre, 2).text() == "—"


def test_a_queued_album_apply_has_pause_continue_and_cancel_and_cancel_asks_first(
    qtbot: QtBot, tmp_path: Path
) -> None:
    """0.8.61: no Stop. The album is one all-or-restored write, so Pause and Cancel act before
    it starts; Cancel asks first and says that what was written stays, with its Undo."""

    from beatneat.ui.job_choices import answer_with

    dialog, calls, _blockers = _show(qtbot, tmp_path)
    assert not hasattr(dialog, "stop_button")
    dialog._show_run(
        {
            "run_id": "r" * 32,
            "status": "queued",
            "progress": {"percent": 0},
            "controls": {"pause": True, "cancel": True, "resume": False},
        }
    )
    dialog._timer.stop()
    dialog._update_controls()
    assert dialog.cancel_button.isVisible() and dialog.cancel_button.text() == "Cancel…"
    with answer_with(cancel=False) as asked:
        qtbot.mouseClick(dialog.cancel_button, Qt.MouseButton.LeftButton)
    assert "Undo" in asked[0].detail
    assert not any(name == "operations.runs.cancel" for name, _arguments in calls)
