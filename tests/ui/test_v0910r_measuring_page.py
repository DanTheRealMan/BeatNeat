"""0.9.10: the workbench that Audio leveling, BPM and key and Mood share.

A made-up tool measures the "length" of songs. Every test drives the page as a person does.
"""

from __future__ import annotations

import threading
from collections.abc import Sequence
from pathlib import Path, PureWindowsPath
from time import perf_counter
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QLabel, QVBoxLayout
from tests.ui.measuring_pages import FakeRuns, listed, settle, tick

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import measuring_page as pages
from beatneat.ui.action_availability import ReadOnlyReason
from beatneat.ui.main_window import MainWindow
from beatneat.ui.measuring_page import (
    MeasureCount,
    MeasurePlan,
    MeasureRows,
    MeasureStoppedError,
    MeasureWritten,
    MeasuringPage,
)
from beatneat.ui.measuring_parts import MeasureColumn, MeasureRow, scope_words
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tool_catalog import TOOLS_BY_KEY
from beatneat.ui.tool_changes import CHANGE_ROLE, LEFT_OUT_ROLE, CellNote
from beatneat.ui.tool_chips import CountChip
from beatneat.ui.tool_model import Change, Why
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_DONE, PAGE_REVIEW, PAGE_SCOPE
from beatneat.ui.write_confirmation import WriteConfirmationSpec

_MEASURE = "songs.measure"
_WRITE = "songs.write"


def _name(number: int) -> str:
    return rf"D:\Music\Mara Quill\{number:05} Song.mp3"


class _Songs(FakeRuns):
    """Songs with an even number can change; the others are fine as they are."""

    def __init__(self, total: int = 6) -> None:
        super().__init__(total=total)
        self.written: set[str] = set()
        self.refused: dict[str, str] = {}
        self.results[_WRITE] = self._write
        self.at_once.add(_WRITE)
        self.answers["review.undo"] = self._undo

    def rows(self, group: str, readable: int) -> list[dict[str, Any]]:
        found = []
        for number in range(readable):
            path = _name(number)
            kind = "fine" if number % 2 or path in self.written else "ready"
            if group in {"", kind}:
                found.append({"path": path, "group": kind, "length": number})
        return found

    def _write(self, arguments: dict[str, Any]) -> dict[str, Any]:
        done = [path for path in arguments["paths"] if path not in self.refused]
        self.written.update(done)
        return {
            "items": [
                {"path": path, "status": "written", "operation_id": f"op-{path}"}
                if path in done
                else {"path": path, "status": "blocked", "message": self.refused[path]}
                for path in arguments["paths"]
            ]
        }

    def _undo(self, arguments: dict[str, Any]) -> dict[str, Any]:
        path = arguments["operation_id"].removeprefix("op-")
        if path in self.refused:
            raise ValueError(self.refused[path])
        self.written.discard(path)
        return {}


class _LengthPage(MeasuringPage):
    key = "example_length"
    measure_operation = _MEASURE
    write_operation = _WRITE

    def __init__(self, service: _Songs, **options: Any) -> None:
        self.songs = service
        self.extras: list[Any] = []
        self.changed: dict[str, str] = {}
        self.hold = threading.Event()
        self.hold.set()
        self.addon = ""
        super().__init__(lambda: service, title="Song length", help_topic="tools", **options)

    def build_settings(self, column: QVBoxLayout) -> None:
        self.rounded = QCheckBox("Whole minutes")
        self.rounded.toggled.connect(self.readings_changed)
        column.addWidget(self.rounded)

    def columns(self) -> Sequence[MeasureColumn]:
        return (
            MeasureColumn("track", "Track", 220),
            MeasureColumn("length", "Length", right=True),
            MeasureColumn("change", "Change", 180, reason=True),
        )

    def chips(self) -> Sequence[CountChip]:
        return (CountChip("ready", "Ready"), CountChip("fine", "Fine"))

    def view_options(self) -> dict[str, Any]:
        return {"rounded": self.rounded.isChecked()}

    def view_facts(self) -> Sequence[str]:
        return ("Whole minutes" if self.rounded.isChecked() else "Seconds",)

    def missing_addon(self) -> str:
        return self.addon

    def count(self, service: Any, request: dict[str, Any]) -> MeasureCount:
        return MeasureCount(service.total, f"{service.total} songs to measure")

    def read_rows(
        self, service: Any, run_id: str, options: dict[str, Any], group: str, offset: int
    ) -> MeasureRows:
        done = service.runs[run_id]["progress"]["done"]
        completed = service.runs[run_id]["status"] == "completed"
        found = service.rows(group, service.total if completed else done)
        counts = {name: len(service.rows(name, service.total)) for name in ("ready", "fine")}
        rows = [
            MeasureRow(
                item["path"],
                item["group"],
                (
                    PureWindowsPath(item["path"]).name,
                    str(item["length"] // 60 if options["rounded"] else item["length"]),
                    Change("", str(item["length"])) if item["group"] == "ready" else "",
                ),
                writes=item["group"] == "ready",
                sort=(None, item["length"]),
            )
            for item in found[offset : offset + self.page_rows]
        ]
        return MeasureRows(rows, len(found), counts, extra=len(found))

    def show_extra(self, extra: Any) -> None:
        self.extras.append(extra)

    def plan(self, service: Any, run_id: str, options: Any, rows: Any, steps: Any) -> MeasurePlan:
        for done, row in enumerate(rows):
            steps.report(done, len(rows), row.key)
            self.hold.wait(10)
            steps.check()
        left_out = {row.key: self.changed[row.key] for row in rows if row.key in self.changed}
        ready = [row.key for row in rows if row.key not in left_out]
        if not ready:
            return MeasurePlan(left_out=left_out, nothing="Every song changed on disk.")
        return MeasurePlan(
            {"paths": ready},
            WriteConfirmationSpec("Write lengths", f"{len(ready)} songs", (), ()),
            left_out,
        )

    def written(self, run: dict[str, Any]) -> MeasureWritten:
        items = (run.get("result") or {}).get("items") or ()
        changes = {
            item["path"]: item["operation_id"] for item in items if item["status"] == "written"
        }
        text = f"Wrote {len(changes)} songs." if changes else ""
        left_out = {item["path"]: item["message"] for item in items if item["path"] not in changes}
        return MeasureWritten(text, changes, left_out)

    def why(self, row: MeasureRow) -> Why:
        return Why(PureWindowsPath(row.key).name, row.key, "Its length is known now.")


def _open(
    qtbot: Any, service: _Songs, *, confirm: Any = None, **options: Any
) -> tuple[_LengthPage, list[WriteConfirmationSpec]]:
    asked: list[WriteConfirmationSpec] = []

    def answer(_parent: Any, spec: WriteConfirmationSpec) -> bool:
        asked.append(spec)
        return True if confirm is None else bool(confirm(spec))

    page = _LengthPage(service, confirm=answer, **options)
    qtbot.addWidget(page)
    page.resize(1100, 760)
    page.show()
    page.open_selection([Path(_name(0))], UserSettings(), selection_count=1)
    settle(qtbot, page)
    return page, asked


def _measured(qtbot: Any, service: _Songs, **options: Any) -> tuple[_LengthPage, list[Any]]:
    page, asked = _open(qtbot, service, **options)
    page.summary.check_button.click()
    settle(qtbot, page, lambda: page.stage == "measuring" and bool(page.run))
    service.finish()
    settle(qtbot, page, lambda: page.has_readings)
    return page, asked


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pages, "_POLL_MS", 50)
    monkeypatch.setattr(pages, "_RETRY_MS", 50)


@pytest.mark.parametrize("refused", [False, True])
def test_a_folder_that_is_not_there_is_named(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, refused: bool
) -> None:
    def count(_page: Any, _service: Any, _request: dict[str, Any]) -> MeasureCount:
        if refused:
            raise ValueError("Choose a folder inside your available Library folders.")
        return MeasureCount(0, "No song to measure")

    monkeypatch.setattr(_LengthPage, "count", count)
    page, _asked = _open(qtbot, _Songs())
    page.tracks.choose("folder")
    page.tracks.folder.setText(str(tmp_path / "nope"))
    settle(qtbot, page, lambda: "nope" in page.summary.headline_label.text())
    assert page.summary.headline_label.text() == f"{tmp_path / 'nope'} isn't there."
    assert not page.summary.check_button.isEnabled()


def test_songs_with_one_name_are_sorted_and_told_apart_by_their_folder(qtbot: Any) -> None:
    page, _asked = _open(qtbot, _Songs())
    paths = ["/songs/A/Dusk.mp3", "/songs/Y/Dawn.mp3", "/songs/B/Dawn.mp3"]
    rows = [
        MeasureRow(path, "fine", (PureWindowsPath(path).name, "", ""), sort=(None, 1))
        for path in paths
    ]
    page.model.replace(rows)
    page.model.sort(1)
    assert [row.key for row in page.model.rows] == [paths[2], paths[1], paths[0]]
    # The same length: the folder decides there too, whatever the order was before.
    page.model.replace(rows)
    page.model.sort(2)
    assert [row.key for row in page.model.rows] == sorted(paths)
    # The list shows the name; its tooltip says where the song is, before any row is opened.
    page.model.sort(1)
    for row in range(3):
        index = page.model.index(row, 1)
        assert index.data() == PureWindowsPath(page.model.rows[row].key).name
        assert index.data(Qt.ItemDataRole.ToolTipRole) == page.model.rows[row].key


def test_a_read_only_window_without_a_switch_cannot_measure(qtbot: Any) -> None:
    page, _asked = _open(qtbot, _Songs())
    page.write_blocker = lambda *_: "Another window writes."
    page.refresh_write_access()
    assert page.notice.isVisible() and not page.summary.check_button.isEnabled()
    page.write_blocker = None
    page.refresh_write_access()
    assert page.summary.check_button.isEnabled()


def test_preparing_a_measurement_keeps_the_count_until_the_first_reading(qtbot: Any) -> None:
    page, _asked = _open(qtbot, _Songs())
    page.summary.check_button.click()
    assert "6" in page.run_line.progress_label.text()
    assert page.run_line.progress_bar.maximum() == 0
    settle(qtbot, page, lambda: bool(page.run))
    assert "0 of 6" in page.run_line.progress_label.text()


def test_planning_estimates_the_time_from_tracks_already_read(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page, _asked = _open(qtbot, _Songs())
    clock = iter((10.0, 40.0))
    monkeypatch.setattr(pages, "monotonic", lambda: next(clock), raising=False)
    page._show_progress("plan", 0, 8, "")
    page._show_progress("plan", 2, 8, "Rain.flac")
    assert "2 min left" in page.run_line.progress_label.text()
    assert "Rain.flac" in page.run_line.progress_label.text()


def test_a_live_measurement_names_only_the_current_file(qtbot: Any) -> None:
    page, _asked = _open(qtbot, _Songs())
    page.run = {
        "status": "running",
        "progress": {"done": 1, "total": 6, "message": r"Album\Rain.flac"},
    }
    page._update_run_line("measuring")
    assert "Rain.flac" in page.run_line.progress_label.text()
    assert "Album" not in page.run_line.progress_label.text()


def test_the_page_counts_measures_and_lists_what_it_read(qtbot: Any) -> None:
    service = _Songs()
    page, _asked = _open(qtbot, service)
    assert page.stage == "setup" and page.steps.current == PAGE_SCOPE
    assert page.summary.headline_label.text() == "6 songs to measure"
    assert page.settings_card.isVisible() and not page.why_pane.isVisible()
    assert not page.bar.apply_button.isEnabled()
    assert page.bar.why_label.text() == "Measure first to see what would change."

    page.summary.check_button.click()
    settle(qtbot, page, lambda: page.stage == "measuring" and bool(page.run))
    assert service.called(_MEASURE) == [{"scope": {"paths": [_name(0)]}}]
    assert page.steps.current == PAGE_CHECK and page.running_now()
    assert page.run_line.isVisible() and not page.summary.isVisible()
    # The readings appear while it still runs, in the order they are read.
    service.advance(3)
    qtbot.waitUntil(lambda: len(page.model.rows) == 3, timeout=5_000)
    assert "3 of 6" in page.run_line.progress_label.text()
    # Nothing can be applied yet, so nothing can be ticked.
    assert page.model.index(0, 0).data(Qt.ItemDataRole.CheckStateRole) is None
    service.advance(5)
    qtbot.waitUntil(lambda: len(page.model.rows) == 5, timeout=5_000)

    service.finish()
    settle(qtbot, page, lambda: page.stage == "review")
    assert page.steps.current == PAGE_REVIEW
    assert [row[0] for row in listed(page)] == [
        "00000 Song.mp3",
        "00002 Song.mp3",
        "00004 Song.mp3",
    ]
    assert page.group_chips.count("ready") == 3 and page.group_chips.count("fine") == 3
    # The settings fold into one line; the pane explains the selected song.
    assert not page.settings_card.isVisible() and page.why_pane.isVisible()
    assert page.model.index(0, 0).data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Unchecked
    assert page.summary.headline_label.text() == "6 tracks measured"
    assert page.summary.note_label.text() == "1 selected track · Seconds"
    assert page.why_pane.title.text() == "00000 Song.mp3"
    page.change_button.click()
    assert page.settings_card.isVisible() and page.summary.check_button.text() == "Measure again"
    page.change_button.click()
    assert not page.settings_card.isVisible()

    page.group_chips.buttons["fine"].click()
    settle(qtbot, page)
    assert [row[0] for row in listed(page)] == [
        "00001 Song.mp3",
        "00003 Song.mp3",
        "00005 Song.mp3",
    ]


def test_another_choice_lists_the_same_readings_without_measuring(qtbot: Any) -> None:
    service = _Songs(200)
    page, _asked = _measured(qtbot, service)
    tick(page, "00122 Song.mp3")
    page.table.select(_name(122))
    page.rounded.click()
    settle(qtbot, page, lambda: page.model.rows[-1].text(1) == "3")
    assert len(service.called(_MEASURE)) == 1
    selected = page.table.selected_row()
    assert selected is not None and selected.key == _name(122) and selected.text(1) == "2"
    assert [row.key for row in page.chosen] == [_name(122)]
    assert "Whole minutes" in page.summary.note_label.text()


def test_apply_writes_only_the_ticked_songs_and_undo_restores_them(qtbot: Any) -> None:
    service = _Songs()
    page, asked = _measured(qtbot, service)
    wrote: list[bool] = []
    page.wrote.connect(lambda: wrote.append(True))
    assert page.bar.why_label.text() == "Tick the changes you want first."
    tick(page, "00000 Song.mp3", "00004 Song.mp3")
    assert page.bar.apply_button.text() == "Apply to 2 files…"
    assert page.bar.selection_label.text() == "2 of 3 chosen"

    page.bar.apply_button.click()
    settle(qtbot, page, lambda: bool(page.changes))
    assert service.called(_WRITE) == [{"paths": [_name(0), _name(4)]}]
    assert [spec.summary for spec in asked] == ["2 songs"] and wrote == [True]
    assert page.steps.current == PAGE_DONE
    assert page.outcome.message_label.text() == "Wrote 2 songs."
    # The list is read again: only what is left can change now.
    assert [row.key for row in page.model.rows] == [_name(2)] and page.chosen == []
    assert page.bar.undo_button.isVisible() and page.bar.undo_button.text() == "Undo 2 changes…"

    # One song from its pane, then the other one.
    page.group_chips.buttons["fine"].click()
    settle(qtbot, page)
    page.table.select(_name(0))
    undo = page.why_pane.buttons[-1]
    assert undo.text() == "Undo this track…"
    undo.click()
    settle(qtbot, page, lambda: len(page.changes) == 1)
    assert service.written == {_name(4)}
    service.refused[_name(4)] = "The file changed since."
    page.bar.undo_button.click()
    settle(qtbot, page, lambda: page.outcome.tone == "danger")
    assert "The file changed since." in page.outcome.message_label.text()
    assert page.changes == {_name(4): f"op-{_name(4)}"}  # its Undo stays
    assert len(service.called("review.undo")) == 2


def test_a_song_that_changed_since_is_left_out_and_says_why(qtbot: Any) -> None:
    service = _Songs()
    page, asked = _measured(qtbot, service)
    page.changed[_name(2)] = "It changed on disk."
    page.bar.all_button.click()
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: bool(page.changes))
    assert service.called(_WRITE) == [{"paths": [_name(0), _name(4)]}]
    # It is still listed, dimmed, with the reason in its change column.
    place = page.model.index(0, 0)
    assert page.model.rows[0].key == _name(2) and place.data(LEFT_OUT_ROLE) is True
    assert page.chosen == []  # the person ticks it again
    assert page.model.index(0, 3).data(CHANGE_ROLE) == CellNote("left_out", "It changed on disk.")

    page.changed = {_name(2): "It changed on disk."}
    tick(page, "00002 Song.mp3")
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: page.outcome.tone == "danger")
    assert page.outcome.message_label.text() == "Every song changed on disk."
    assert len(asked) == 1 and len(service.called(_WRITE)) == 1


def test_the_question_and_the_plan_can_be_cancelled(qtbot: Any) -> None:
    service = _Songs()
    page, asked = _measured(qtbot, service, confirm=lambda _spec: False)
    page.bar.all_button.click()
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: bool(asked))
    assert service.called(_WRITE) == [] and len(page.chosen) == 3
    assert page.outcome.message_label.text().startswith("Cancelled. Nothing was changed.")

    page.hold.clear()
    page.bar.apply_button.click()
    qtbot.waitUntil(lambda: page.stage == "planning", timeout=5_000)
    assert page.run_line.cancel_button.isEnabled() and not page.run_line.pause_button.isVisible()
    assert not page.writing
    page.run_line.cancel_button.click()
    page.hold.set()
    settle(qtbot, page, lambda: page.stage == "review")
    assert len(asked) == 1 and service.called(_WRITE) == [] and len(page.chosen) == 3


def test_a_paused_measurement_goes_on_or_starts_over_when_the_choice_changed(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _Songs()
    page, _asked = _open(qtbot, service)
    page.summary.check_button.click()
    settle(qtbot, page, lambda: bool(page.run))
    service.advance(2)
    page.run_line.pause_button.click()
    settle(qtbot, page, lambda: page.stage == "paused")
    assert page.run_line.continue_button.isVisible() and not page.bar.apply_button.isEnabled()
    assert page.run_line.title_label.text() == "Measuring is paused"
    page.run_line.continue_button.click()
    settle(qtbot, page, lambda: page.stage == "measuring")
    assert service.called("resume") == [{"run_id": "run-1"}]

    page.run_line.pause_button.click()
    settle(qtbot, page, lambda: page.stage == "paused")
    offered: list[Any] = []
    monkeypatch.setattr(
        pages, "run_start_choice", lambda *args, **_options: offered.append(args) or None
    )
    page.summary.check_button.click()
    assert len(offered) == 1 and len(service.called(_MEASURE)) == 1
    # Another scope: the paused run is no longer what was asked for.
    page.tracks.choose("library")
    settle(qtbot, page)
    page.summary.check_button.click()
    settle(qtbot, page, lambda: page.stage == "measuring")
    assert len(offered) == 1 and service.called("cancel") == [{"run_id": "run-1"}]
    assert service.called(_MEASURE)[-1] == {"scope": {"library": True}}


def test_cancelling_a_measurement_asks_and_keeps_nothing(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _Songs()
    page, _asked = _open(qtbot, service)
    page.summary.check_button.click()
    settle(qtbot, page, lambda: bool(page.run))
    monkeypatch.setattr(pages, "confirm_run_cancel", lambda *_args, **_options: False)
    page.run_line.cancel_button.click()
    assert service.called("cancel") == []
    monkeypatch.setattr(pages, "confirm_run_cancel", lambda *_args, **_options: True)
    page.run_line.cancel_button.click()
    settle(qtbot, page, lambda: page.stage == "setup")
    assert page.outcome.message_label.text() == "Measuring was cancelled. No file changed."
    assert page.model.rows == [] and page.summary.check_button.isEnabled()


def test_a_server_that_does_not_answer_is_named_and_asked_again(qtbot: Any) -> None:
    service = _Songs()
    page, _asked = _open(qtbot, service)
    page.summary.check_button.click()
    settle(qtbot, page, lambda: bool(page.run))
    service.answering = False
    qtbot.waitUntil(
        lambda: page.run_line.note_label.text().startswith("The background server doesn't answer"),
        timeout=5_000,
    )
    assert page.stage == "measuring"
    service.answering = True
    service.finish()
    settle(qtbot, page, lambda: page.stage == "review")


def test_a_window_that_only_reads_offers_the_switch_before_measure_or_apply(qtbot: Any) -> None:
    page, _asked = _measured(qtbot, _Songs())
    switched: list[bool] = []

    def blocked(action: str, retry: Any) -> str:
        reason = ReadOnlyReason("Another window writes.", action)
        reason.ask = lambda: switched.append(True)
        return reason

    page.write_blocker = blocked
    page.refresh_write_access()
    page.bar.all_button.click()
    assert not page.bar.apply_button.isEnabled()
    page.change_button.click()
    assert not page.summary.check_button.isEnabled()
    assert not switched and page.notice.switch_button.isVisible()
    page.notice.switch_button.click()
    assert switched == [True]


def test_a_window_that_lost_writing_since_display_still_asks_at_the_click(qtbot: Any) -> None:
    service = _Songs()
    page, _asked = _measured(qtbot, service)
    wanted: list[tuple[str, Any]] = []

    def blocked(action: str, retry: Any) -> str:
        reason = ReadOnlyReason("Another window writes.", action)
        reason.ask = lambda: wanted.append((action, retry))
        return reason

    page.write_blocker = blocked
    page.bar.all_button.click()
    page.bar.apply_button.click()
    page.change_button.click()
    page.summary.check_button.click()
    assert [action for action, _retry in wanted] == ["write tags", "measure songs"]
    assert service.called(_WRITE) == [] and len(service.called(_MEASURE)) == 1
    # The rows that Apply was clicked on are what the switch goes on with.
    assert wanted[0][1].targets()[2] == {_name(0), _name(2), _name(4)}


def test_the_last_readings_open_without_measuring(qtbot: Any) -> None:
    service = _Songs()
    page, _asked = _open(qtbot, service)
    page.latest_button.click()
    settle(qtbot, page)
    assert page.outcome.message_label.text() == "Nothing was measured yet."
    service.operation_runs.background = True
    run = service.submit_operation_run(
        _MEASURE, {"scope": {"album": "Paper Moons"}}, transport="desktop"
    )
    service.finish()
    page.latest_button.click()
    settle(qtbot, page, lambda: page.stage == "review")
    assert page.scope_text() == "Album Paper Moons" and len(page.model.rows) == 3
    # Home opens a certain measurement; the selection it was opened for stays out of it.
    page.open_run(run["run_id"])
    settle(qtbot, page, lambda: page.stage == "review")
    # The last run measured an album, not the original Library selection.
    page.open_selection([Path(_name(0))], UserSettings(), selection_count=1)
    settle(qtbot, page)
    assert page.stage == "setup" and page.model.rows == []
    assert page.tracks.scope() == {"paths": [_name(0)]}


def test_reopen_keeps_only_readings_for_the_requested_selection(qtbot: Any) -> None:
    page, _asked = _measured(qtbot, _Songs(total=1))
    page.open_selection([Path(_name(0))], UserSettings(), selection_count=1)
    settle(qtbot, page)
    assert page.stage == "review"
    page.open_selection([Path(_name(1))], UserSettings(), selection_count=1)
    settle(qtbot, page)
    assert page.stage == "setup" and page.model.rows == []


def test_reopen_drops_extra_readings_even_with_the_same_request(qtbot: Any) -> None:
    page, _asked = _measured(qtbot, _Songs(total=6))
    page.open_selection([Path(_name(0))], UserSettings(), selection_count=1)
    settle(qtbot, page)
    assert page.stage == "setup" and page.model.rows == []


def test_measuring_waits_for_its_addon_but_saved_readings_open(qtbot: Any) -> None:
    service = _Songs()
    page, _asked = _open(qtbot, service)
    page.addon = "Measuring needs the audio analysis add-on."
    page._update()
    assert not page.summary.check_button.isEnabled()
    assert page.summary.note_label.text() == page.addon
    assert page.latest_button.isEnabled()


def test_the_pilot_writes_a_few_songs_and_keeps_the_others_ticked(qtbot: Any) -> None:
    class _Pilot(_LengthPage):
        pilot_from, pilot_size = 3, 2

    service = _Songs(20)
    page = _Pilot(service, confirm=lambda *_args: True)
    qtbot.addWidget(page)
    page.resize(1100, 760)
    page.show()
    page.open_selection([Path(_name(0))], UserSettings(), selection_count=1)
    settle(qtbot, page)
    page.summary.check_button.click()
    settle(qtbot, page, lambda: bool(page.run))
    service.finish()
    settle(qtbot, page, lambda: page.stage == "review")
    assert not page.pilot_box.isVisible()
    page.bar.all_button.click()
    assert page.pilot_box.isVisible() and page.bar.apply_button.text() == "Apply to 2 files…"
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: bool(page.changes))
    assert service.called(_WRITE) == [{"paths": [_name(0), _name(2)]}]
    assert len(page.chosen) == 8 and not page.pilot_box.isVisible()
    assert page.bar.apply_button.text() == "Apply to 8 files…"


def test_a_list_that_starts_ticked_keeps_what_the_person_unticked(qtbot: Any) -> None:
    class _Ticked(_LengthPage):
        starts_ticked = True

    service = _Songs(10)
    page = _Ticked(service, confirm=lambda *_args: True)
    qtbot.addWidget(page)
    page.show()
    page.open_selection([Path(_name(0))], UserSettings(), selection_count=1)
    settle(qtbot, page)
    page.summary.check_button.click()
    settle(qtbot, page, lambda: bool(page.run))
    service.finish()
    settle(qtbot, page, lambda: page.stage == "review")
    assert len(page.chosen) == 5
    page.table.select(_name(4))
    page.table.setFocus()
    QTest.keyClick(page.table, Qt.Key.Key_Space)
    assert _name(4) not in {row.key for row in page.chosen}
    page.rounded.click()
    settle(qtbot, page)
    assert len(page.chosen) == 4 and _name(4) not in {row.key for row in page.chosen}


def test_more_readings_do_not_rebuild_the_sort_values_already_loaded(monkeypatch):
    from beatneat.ui.measuring_parts import MeasureModel

    calls = []
    order = MeasureRow.order

    def counted(row, column):
        calls.append(row.key)
        return order(row, column)

    monkeypatch.setattr(MeasureRow, "order", counted)
    model = MeasureModel([MeasureColumn("mood", "Mood")])
    model.replace([MeasureRow("z", "", ("Calm",)), MeasureRow("a", "", ("",))])
    model.sort(1)
    calls.clear()
    model.extend([MeasureRow("b", "", ("calm",)), MeasureRow("c", "", ("Soft",))])
    assert [row.key for row in model.rows] == ["b", "z", "c", "a"]
    model.sort(1, Qt.SortOrder.DescendingOrder)
    assert [row.key for row in model.rows] == ["c", "b", "z", "a"]
    assert calls == ["b", "c"]
    model.replace([MeasureRow("b", "", ("Soft",)), MeasureRow("c", "", ("Calm",))])
    assert [row.key for row in model.rows] == ["b", "c"]


def test_a_column_sorts_by_its_numbers_and_empty_values_stay_last(qtbot: Any) -> None:
    service = _Songs(30)
    page, _asked = _measured(qtbot, service)
    page.table.sortByColumn(2, Qt.SortOrder.DescendingOrder)
    assert [row.text(1) for row in page.model.rows[:3]] == ["28", "26", "24"]
    page.model.extend([MeasureRow("x", "ready", ("Unread", "", ""), sort=(None, None))])
    page.table.sortByColumn(2, Qt.SortOrder.AscendingOrder)
    assert page.model.rows[0].text(1) == "0" and page.model.rows[-1].key == "x"
    page.table.sortByColumn(2, Qt.SortOrder.DescendingOrder)
    assert page.model.rows[-1].key == "x"


def test_the_window_waits_for_a_write_and_not_for_a_measurement(qtbot: Any) -> None:
    service = _Songs()
    service.at_once.clear()
    page, _asked = _open(qtbot, service)
    page.summary.check_button.click()
    settle(qtbot, page, lambda: bool(page.run))
    assert page.running_now() and not page.writing and page.job.active()
    service.finish()
    settle(qtbot, page, lambda: page.stage == "review")
    page.bar.all_button.click()
    page.bar.apply_button.click()
    qtbot.waitUntil(lambda: bool(page.write_run), timeout=5_000)
    assert page.writing and page.job.controls.writes_files
    assert not page.bar.apply_button.isEnabled() and page.run_line.property("writes") is True
    page.run_line.pause_button.click()
    settle(qtbot, page, lambda: page.stage == "write_paused")
    assert page.run_line.continue_button.isVisible() and not page.bar.undo_button.isVisible()
    page.run_line.continue_button.click()
    settle(qtbot, page, lambda: page.stage == "writing")
    service.finish(status="cancelled")
    settle(qtbot, page, lambda: page.stage == "review")
    assert page.outcome.message_label.text().startswith("Cancelled. The changes already made")
    assert len(page.changes) == 3


def test_ten_thousand_readings_list_quickly_and_all_can_be_ticked(
    qtbot: Any, tmp_path: Path
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    service = _Songs(20_000)
    page, _asked = _open(qtbot, service, session_factory=factory)
    page.page_rows = 1_000
    page.summary.check_button.click()
    settle(qtbot, page, lambda: bool(page.run))
    started = perf_counter()
    service.finish()
    settle(qtbot, page, lambda: len(page.model.rows) == 10_000)
    assert perf_counter() - started < 8
    started = perf_counter()
    page.bar.all_button.click()
    assert len(page.chosen) == 10_000 and perf_counter() - started < 1
    page.table.sortByColumn(2, Qt.SortOrder.DescendingOrder)
    page.table.grab()
    assert perf_counter() - started < 2


def test_a_song_that_was_measured_twice_is_listed_once(qtbot: Any, monkeypatch: Any) -> None:
    service = _Songs(total=6)
    once = service.rows
    monkeypatch.setattr(service, "rows", lambda *asked: once(*asked) * 3)
    monkeypatch.setattr(_LengthPage, "page_rows", 2)
    page, _asked = _measured(qtbot, service)
    settle(qtbot, page, lambda: len(page.ready_rows) == 3)
    assert [row.key for row in page.ready_rows] == [_name(0), _name(2), _name(4)]


def test_more_readings_than_a_list_holds_are_read_when_asked(qtbot: Any) -> None:
    class _Short(_LengthPage):
        most_rows, page_rows = 4, 2

    service = _Songs(20)
    page = _Short(service, confirm=lambda *_args: True)
    qtbot.addWidget(page)
    page.show()
    page.open_selection([Path(_name(0))], UserSettings(), selection_count=1)
    settle(qtbot, page)
    page.summary.check_button.click()
    settle(qtbot, page, lambda: bool(page.run))
    service.finish()
    settle(qtbot, page, lambda: len(page.model.rows) == 4)
    assert page.summary.load_more_button.isVisible()
    assert "Lists 4 of 10 tracks" in page.summary.note_label.text()
    page.summary.load_more_button.click()
    settle(qtbot, page, lambda: len(page.model.rows) == 8)
    page.summary.load_more_button.click()
    settle(qtbot, page, lambda: len(page.model.rows) == 10)
    assert not page.summary.load_more_button.isVisible()


def test_another_view_takes_the_place_of_the_list(qtbot: Any) -> None:
    service = _Songs()
    page, _asked = _measured(qtbot, service)
    view = QLabel("A map of the readings")
    page.set_results(view)
    assert view.isVisible() and not page.table.isVisible()
    assert len(page.model.rows) == 3  # what the map draws
    page.set_results(page.table)
    assert page.table.isVisible() and not view.isVisible()
    assert page.extras[-1] is not None


def test_a_narrow_page_puts_the_settings_above_the_readings(qtbot: Any) -> None:
    service = _Songs()
    page, _asked = _open(qtbot, service)
    letters = page.fontMetrics().averageCharWidth()
    card, readings = page.settings_card, page.table.parentWidget()
    page.resize(letters * (page.WIDE_LETTERS + 10), 760)
    qtbot.waitUntil(lambda: card.geometry().right() < readings.geometry().left(), timeout=5_000)
    assert readings.width() > card.width()
    page.resize(letters * (page.WIDE_LETTERS - 30), 760)
    qtbot.waitUntil(lambda: card.geometry().bottom() < readings.geometry().top(), timeout=5_000)


def test_a_plan_that_reads_every_file_follows_its_own_run(qtbot: Any) -> None:
    service = _Songs()
    service.operation_runs.background = True
    service.results["songs.plan"] = lambda _arguments: {"ready": 2}
    service.at_once.add("songs.plan")
    told: list[tuple[int, int]] = []
    stop = threading.Event()
    steps = pages.MeasureSteps(lambda done, total, _text: told.append((done, total)), stop)
    assert steps.follow_run(service, "songs.plan", {}) == {"ready": 2}  # type: ignore[arg-type]
    service.at_once.clear()
    stop.set()
    with pytest.raises(MeasureStoppedError):
        steps.follow_run(service, "songs.plan", {})  # type: ignore[arg-type]
    assert service.runs[service.last]["status"] == "cancelled"


def test_what_was_measured_reads_as_words() -> None:
    assert scope_words({"paths": ["a", "b"]}) == "2 selected tracks"
    assert scope_words({"album": "Paper Moons"}) == "Album Paper Moons"
    assert scope_words({"folder": r"D:\Music\Mara Quill"}) == r"D:\Music\Mara Quill"
    assert scope_words({"library": True}) == "The whole library" and scope_words({}) == ""


def test_nothing_reaches_a_closed_page(qtbot: Any) -> None:
    service = _Songs()
    page, _asked = _open(qtbot, service)
    page.summary.check_button.click()
    settle(qtbot, page, lambda: bool(page.run))
    page.shutdown()
    assert not page.writing and not page.job.active()
    page.open_selection([Path(_name(3))], UserSettings(), selection_count=1)
    page.open_latest()
    qtbot.wait(60)
    assert service.called(_WRITE) == [] and not page._runner.busy


@pytest.mark.parametrize("key", ["audio_leveling", "tempo_key"])
def test_a_tool_receives_the_whole_large_library_selection(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key: str
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory, user_settings=UserSettings(), cache_dir=tmp_path / "cache")
    qtbot.addWidget(window)
    selection = window.library_actions_controller
    monkeypatch.setattr(selection, "inventory_selection_count", lambda: 300_000)

    songs = (Path("First.mp3"),) * 299_999 + (Path("Last.mp3"),)
    monkeypatch.setattr(selection, "selected_inventory_paths", lambda: songs)
    window.navigation.setCurrentRow(Workspace.TOOLS)
    workspace = window.tools_workspace
    if key == "audio_leveling":
        workspace._finder.setText(TOOLS_BY_KEY[key].name)
        assert workspace.list_page.results.matches[0].opens == key
        workspace.rows["sound_workshop"].open_button.click()
    else:
        workspace.rows[key].open_button.click()
    page = workspace.pages.currentWidget()
    # 0.9.11: Audio leveling is a page of the Sound workshop.
    shown = {"audio_leveling": "sound_leveling"}.get(key, key)
    assert isinstance(page, MeasuringPage) and page.key == shown
    assert page.tracks.note.text() == "300,000 tracks selected in Library."
    assert page.tracks.selected == songs
    assert page.tracks.scope()["paths"][-1] == "Last.mp3"
    page.header.back_button.click()
    assert workspace.pages.currentWidget().objectName() == "toolsListPage"
    window.close()
