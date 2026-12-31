"""The row of a trim of several songs in Activity: its songs, and Undo for all or one (0.9.1)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel, QPushButton
from tests.ui.test_v0859_polish_tour_empty import _callbacks

from beatneat.application.activity_feed import (
    ActivityChunk,
    ActivityDetail,
    ActivityEntry,
    ActivityTrack,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import activity_wiring
from beatneat.ui.activity_workspace import ActivityRow, UndoState
from beatneat.ui.home_activity import HomeActivityRow
from beatneat.ui.main_window import MainWindow
from beatneat.ui.write_confirmation import WriteConfirmationSpec

RUN, SONG = "a" * 32, "b" * 32
RUN_UNDO, SONG_UNDO = "audio.trim.undo", "audio.lossless_repairs.undo"


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> Iterator[MainWindow]:
    engine = create_database(tmp_path / "library.sqlite3")
    opened = MainWindow(create_session_factory(engine))
    qtbot.addWidget(opened)
    opened.show()
    yield opened
    opened.close()
    engine.dispose()


def _entry(count: int = 3, **facts: Any) -> ActivityEntry:
    now = datetime.now(UTC)
    values: dict[str, Any] = {
        "key": f"audio_trim:{RUN}",
        "kind": "tool",
        "filters": ("tools", "file_changes"),
        "title": f"Trimmed {count} songs",
        "detail": "Album · originals kept in the backup folder",
        "at": now,
        "first_at": now,
        "journal": "lossless_audio_repair",
        "operation_ids": tuple(f"{number:032x}" for number in range(count)),
        "count": count,
        "writes_files": True,
        "source": "lossless_audio_repair",
        "undo_operation": RUN_UNDO,
        "undo_operation_id": RUN,
        "tracks": tuple(
            ActivityTrack(f"{number} Song.mp3", "trimmed", f"M:/Album/{number} Song.mp3")
            for number in range(count)
        ),
    }
    return ActivityEntry(**{**values, **facts})


def _buttons(row: ActivityRow, name: str) -> list[QPushButton]:
    return [one for one in row.findChildren(QPushButton, name) if one.isVisibleTo(row)]


def test_the_row_opens_with_its_songs_and_an_undo_for_each(qtbot: Any) -> None:
    chosen: list[ActivityChunk] = []
    loaded: list[str] = []
    entry = _entry(250)
    row = ActivityRow(
        entry,
        _callbacks(
            undo_chunk=lambda _entry, chunk: chosen.append(chunk),
            load_detail=lambda item: loaded.append(item.key),
        ),
        UndoState(lambda _entry: True),
    )
    qtbot.addWidget(row)
    row.show()
    assert row.action_button is not None and row.action_button.text() == "Undo all 250…"
    row.set_expanded(True)
    assert loaded == [entry.key]
    items = tuple(
        ActivityChunk(f"{number:032x}", 1, SONG_UNDO, undone=number == 1, title=f"{number}.mp3")
        for number in range(250)
    )
    open_song = ActivityTrack("0.mp3", "The drive Z:\\ is not connected.", "Z:/0.mp3")
    row.set_detail(ActivityDetail(entry.key, (open_song,), (), undo_items=items))
    said = [label.text() for label in row.findChildren(QLabel, "activityTrack")]
    assert "0.mp3 — The drive Z:\\ is not connected.\nZ:/0.mp3" in said
    qtbot.waitUntil(lambda: len(_buttons(row, "activityUndoItemButton")) == 199)
    buttons = _buttons(row, "activityUndoItemButton")
    assert {button.text() for button in buttons} == {"Undo this song…"}
    assert "stay trimmed" in buttons[0].toolTip()
    (after,) = [one for one in row.findChildren(QPushButton) if one.text() == "Next Undo choices"]
    after.click()
    qtbot.waitUntil(lambda: len(_buttons(row, "activityUndoItemButton")) == 50)
    _buttons(row, "activityUndoItemButton")[-1].click()
    assert chosen == [items[-1]]


@pytest.mark.parametrize("home", [False, True])
def test_a_repair_that_stopped_still_offers_the_undo_it_names(
    qtbot: Any,
    window: MainWindow,
    home: bool,
) -> None:
    """An Undo that was refused can be asked again once its reason is gone, and so can an open
    trim's: the row says that it stopped and names its Undo."""

    entry = _entry(
        1,
        key=f"lossless_repair:{SONG}",
        kind="stopped",
        outcome="failed",
        title="Trim of a song stopped",
        undo_operation=SONG_UNDO,
        undo_operation_id=SONG,
    )
    can_undo = window.activity_controller.can_undo
    assert can_undo(entry)
    assert not can_undo(_entry(1, outcome="failed", undo_operation=None, undo_operation_id=None))
    assert not can_undo(_entry(1, outcome="undone"))
    row: Any
    if home:
        row = HomeActivityRow(
            entry,
            first=True,
            can_undo=can_undo(entry),
            undo_enabled=True,
            undo_reason="",
            on_undo=lambda _entry: None,
            on_view=lambda _entry: None,
        )
        qtbot.addWidget(row)
        assert row.undo_button is not None
    else:
        row = ActivityRow(entry, _callbacks(), UndoState(can_undo))
        qtbot.addWidget(row)
        assert row.action_button is not None and row.action_button.text() == "Undo…"


class _Writer:
    """The operations, here or behind the server."""

    def __init__(self, result: dict[str, Any]) -> None:
        self.result, self.calls, self.runs = result, [], []

    def invoke(
        self, operation: str, arguments: dict[str, Any], *, controls: Any = None
    ) -> dict[str, Any]:
        self.calls.append((operation, dict(arguments)))
        return self.result

    def run_operation(self, operation: str, arguments: Any, *, progress: Any, control: Any) -> Any:
        self.runs.append(operation)
        assert control() is None
        progress(1, 3, "Background server")
        return self.invoke(operation, arguments)


class _Seen:
    def __init__(self, window: MainWindow, patch: pytest.MonkeyPatch) -> None:
        self.asked: list[WriteConfirmationSpec] = []
        self.warned: list[tuple[str, str]] = []
        self.told: list[tuple[str, str]] = []
        patch.setattr(
            activity_wiring,
            "confirm_write",
            lambda _window, spec, **_options: self.asked.append(spec) or True,
        )
        patch.setattr(
            window, "_show_operation_warning", lambda title, text: self.warned.append((title, text))
        )
        patch.setattr(
            window.shell,
            "announce",
            lambda title, detail="", **_options: self.told.append((title, detail)),
        )


BACK = {"state": "UNDONE"}
LEFT = {"state": "UNDO_FAILED", "error": "The file changed after the trim."}


@pytest.mark.parametrize("routed", [False, True])
@pytest.mark.parametrize("left", [0, 1])
def test_one_undo_puts_every_song_of_the_trim_back(
    qtbot: Any,
    window: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
    left: int,
    routed: bool,
) -> None:
    seen = _Seen(window, monkeypatch)
    results = [*[BACK] * (3 - left), *[LEFT] * left]
    writer = _Writer({"results": results, "undone_count": 3 - left})
    if routed:
        lease = window.writer_lease_controller
        monkeypatch.setattr(lease, "tool_server_holder", lambda: "holder")
        monkeypatch.setattr(lease, "tool_server_connected", lambda: True)
        monkeypatch.setattr(lease, "connect_tool_server", lambda **_options: writer)
    else:
        monkeypatch.setattr(window, "_create_ui_automation_service", lambda: writer)
    controller = window.activity_controller
    controller.undo(_entry())
    qtbot.waitUntil(lambda: not controller.busy)
    (spec,) = seen.asked
    assert spec.title == "Undo: Trimmed 3 songs" and spec.button_label == "Undo 3 songs"
    assert len(spec.rows) == 3 and "original files" in spec.summary
    assert writer.calls == [(RUN_UNDO, {"run_id": RUN})]
    if routed:
        # Hundreds of songs take longer than one answer may: it is a run.
        assert writer.runs == [RUN_UNDO]
    if left:
        assert seen.told == [] and seen.warned == [
            (
                "Undo did not finish",
                "2 songs have their original files back. 1 could not be put back: The file "
                "changed after the trim.",
            )
        ]
    else:
        assert seen.warned == [] and seen.told == [
            ("Undone: Trimmed 3 songs", "3 songs have their original files back.")
        ]


def test_one_song_of_a_trim_has_its_own_undo(
    qtbot: Any,
    window: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _Seen(window, monkeypatch)
    writer = _Writer({"results": [BACK], "undone_count": 1})
    monkeypatch.setattr(window, "_create_ui_automation_service", lambda: writer)
    controller = window.activity_controller
    song = ActivityChunk(SONG, 1, SONG_UNDO, title="2 Song.mp3")
    controller.undo_chunk(_entry(), song)
    qtbot.waitUntil(lambda: not controller.busy)
    assert writer.calls == [(SONG_UNDO, {"repair_ids": [SONG]})]
    assert [spec.title for spec in seen.asked] == ["Undo: Trim of 2 Song.mp3"]
    assert [title for title, _detail in seen.told] == ["Undone: Trim of 2 Song.mp3"]
    # An undone song is never asked again from details that are old.
    controller.undo_chunk(_entry(), ActivityChunk(SONG, 1, SONG_UNDO, undone=True, title="2"))
    assert len(writer.calls) == 1
