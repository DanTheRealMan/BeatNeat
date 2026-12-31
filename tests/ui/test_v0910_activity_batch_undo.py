"""0.9.10: Activity undoes everything that one Apply of Mood or of BPM and key wrote."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel, QPushButton
from tests.ui.test_v0859_polish_tour_empty import _callbacks
from tests.unit.application.batch_runs import Library, batch_library, operations
from tests.unit.application.journal_copies import copy_write, record_run

from beatneat.application.activity_feed import MAX_HEAD_LIMIT, ActivityEntry, read_activity_detail
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import activity_wiring
from beatneat.ui import review_messages as msg
from beatneat.ui.activity_labels import entry_words
from beatneat.ui.activity_workspace import ActivityRow, UndoState
from beatneat.ui.home_activity import HomeActivityRow, row_detail
from beatneat.ui.main_window import MainWindow
from beatneat.ui.write_confirmation import WriteConfirmationSpec


@pytest.fixture(params=["mood", "tempo_key"])
def library(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Library]:
    with batch_library(request.param, tmp_path) as opened:
        yield opened


class _Window:
    """The window over that Library, and what it asks and says."""

    def __init__(self, qtbot: Any, library: Library, patch: pytest.MonkeyPatch) -> None:
        self.main = MainWindow(library.sessions)
        qtbot.addWidget(self.main)
        self.main.show()
        self.qtbot, self.library = qtbot, library
        self.controller = self.main.activity_controller
        self.asked: list[WriteConfirmationSpec] = []
        self.warned: list[tuple[str, str]] = []
        self.told: list[tuple[str, str]] = []
        self.calls: list[tuple[str, dict[str, Any]]] = []
        patch.setattr(self.main, "_create_ui_automation_service", self._service)
        patch.setattr(activity_wiring, "confirm_write", self._confirm)
        patch.setattr(self.main, "_show_operation_warning", lambda *said: self.warned.append(said))
        patch.setattr(
            self.main.shell,
            "announce",
            lambda title, detail="", **_options: self.told.append((title, detail)),
        )

    def _confirm(self, _parent: object, spec: WriteConfirmationSpec, **_options: Any) -> bool:
        self.asked.append(spec)
        return True

    def _service(self) -> Any:
        def invoke(operation: str, arguments: dict[str, Any], **options: Any) -> Any:
            self.calls.append((operation, dict(arguments)))
            return self.library.service.invoke(operation, arguments, **options)

        return SimpleNamespace(invoke=invoke)

    def undo(self, entry: ActivityEntry) -> None:
        assert self.controller.can_undo(entry)
        self.controller.undo(entry)
        self.qtbot.waitUntil(lambda: not self.controller.busy, timeout=20_000)


@pytest.fixture
def window(qtbot: Any, library: Library, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Window]:
    opened = _Window(qtbot, library, monkeypatch)
    yield opened
    opened.main.close()


def test_one_undo_puts_back_every_file_of_the_apply(window: _Window, library: Library) -> None:
    before = [path.read_bytes() for path in library.paths]
    run = library.write()
    (entry,) = library.rows()
    assert [path.read_bytes() for path in library.paths] != before
    window.undo(entry)

    assert window.calls == [(f"library.{library.tool}.batch.undo", {"run_id": run["run_id"]})]
    (question,) = window.asked
    assert question.title == f"Undo: Wrote {library.tags} to 3 files"
    assert question.summary.startswith("The 3 files this change wrote go back")
    assert [path.read_bytes() for path in library.paths] == before
    assert window.warned == [] and window.told == [
        (
            f"Undone: Wrote {library.tags} to 3 files",
            "3 files came back from their verified backups.",
        )
    ]


def test_a_file_that_stays_is_said_and_the_rest_can_be_undone_later(
    window: _Window, library: Library
) -> None:
    run = library.write()
    library.service.undo_review_apply(operations(run)[0])
    changed = library.paths[2]
    changed.write_bytes(changed.read_bytes() + b"changed since")
    _back, entry = library.rows()
    window.undo(entry)

    # One was back already, so the question names the two that are left.
    assert window.asked[0].summary.startswith("The 2 files this change wrote go back")
    ((title, words),) = window.warned
    assert title == "Undo did not finish" and window.told == []
    assert words.startswith(
        "1 file came back from its verified backup. 1 was undone before. 1 could not be put back: "
    )
    _back, entry = library.rows()
    assert (entry.count, entry.undo_count) == (3, 1)


def test_the_row_shows_the_whole_count_and_each_songs_own_undo(
    qtbot: Any, library: Library
) -> None:
    run = library.write()
    at = datetime.now(UTC) + timedelta(seconds=5)
    copies = copy_write(library.sessions, operations(run)[0], 2 * MAX_HEAD_LIMIT, first=at)
    record_run(library.sessions, library.provider, copies, run["run_id"])
    (entry,) = library.rows()
    detail = read_activity_detail(library.sessions, entry)
    row = ActivityRow(entry, _callbacks(), UndoState(lambda _entry: True))
    qtbot.addWidget(row)
    row.show()
    assert row.action_button is not None and row.action_button.text() == "Undo all 2,003…"
    row.set_expanded(True)
    row.set_detail(detail)
    said = [label.text() for label in row.findChildren(QLabel, "activityTrack")]
    assert said[-1] == "and 1,953 more"
    assert f"{detail.step_count:,} verified" in row.journal_button.text()
    qtbot.waitUntil(lambda: bool(row.findChildren(QPushButton, "activityUndoItemButton")))

    home = HomeActivityRow(
        entry,
        first=True,
        can_undo=True,
        undo_enabled=True,
        undo_reason="",
        on_undo=lambda _entry: None,
        on_view=lambda _entry: None,
    )
    qtbot.addWidget(home)
    assert home.undo_button is not None and home.undo_button.text() == "Undo all 2,003…"
    assert home.title.text() == f"Wrote {library.tags} to 2,003 files"


def test_a_series_that_was_cut_says_so_in_every_language(library: Library) -> None:
    run = library.write(library.paths[0])
    library.without_runs()
    at = datetime.now(UTC) + timedelta(seconds=5)
    copy_write(library.sessions, operations(run)[0], MAX_HEAD_LIMIT, first=at)
    (entry,) = library.rows()
    only = "Undo takes back only these 1,000, the older ones are in All journal entries"
    title, detail = entry_words(entry)
    assert title == "Wrote at least 1,000 tracks" and only in detail
    assert only in row_detail(entry)
    with using_catalog(load_catalog("de")):
        title, detail = entry_words(entry)
        assert title.endswith(f" · {msg.ACTIVITY_SERIES_OLDER()}")
        assert msg.ACTIVITY_SERIES_UNDO(n=1000) in detail and "All journal" not in title
