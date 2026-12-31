"""A large tag edit in the desktop: the GUI thread never does per-track work, the run shows
its progress with Pause, Stop and Continue, the preview is paged and the edit is confirmed once.
"""

from __future__ import annotations

import gc
import time
from collections.abc import Iterator
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QToolButton
from pytestqt.qtbot import QtBot

from beatneat.domain.library import InventoryFilter
from beatneat.ui import gui_thread_priority
from beatneat.ui.library_actions_controller import LibraryActionsController
from beatneat.ui.library_selection import FilterSelection
from beatneat.ui.tag_editor_dialog import PAGE_SIZE, TagEditorDialog
from beatneat.ui.write_confirmation import WriteConfirmationSpec

# The GUI thread's budget for any one step of a large selection.
_GUI_BUDGET_SECONDS = 0.050
_ROWS = 50_000


def _tracks(count: int) -> tuple[tuple[int, Path], ...]:
    return tuple(
        (index + 1, Path(f"C:/Music/Album {index // 12}/{index:05d}.mp3")) for index in range(count)
    )


def _item(index: int) -> dict[str, Any]:
    return {
        "inventory_id": index + 1,
        "path": f"C:/Music/{index:05d}.mp3",
        "changes": [{"field": "title", "before": [f"t{index}"], "after": [f"T{index}"]}],
    }


class _RunService:
    """A stand-in for the automation service: a preview run, then an apply run."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.track_count = 0
        self.operation_runs = SimpleNamespace(background=False)
        self.polls = 0

    def derived_writes_allowed(self) -> bool:
        return True

    def invoke(self, operation: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(operation)
        if operation == "library.tags.batch.preview":
            self.track_count = len(args["tracks"])
            return {"run_id": "p" * 32, "status": "running", "progress": {"done": 0}}
        if operation == "library.tags.batch.apply":
            return {"run_id": "a" * 32, "status": "running", "progress": {"done": 0}}
        if operation == "operations.runs.pause":
            return {"run_id": args["run_id"], "status": "paused", "stop_reason": "paused"}
        if operation == "operations.runs.resume":
            return {"run_id": args["run_id"], "status": "running", "progress": {"done": 4}}
        if operation == "operations.runs.cancel":
            return {"run_id": args["run_id"], "status": "cancelled", "progress": {"done": 4}}
        if operation == "operations.runs.get":
            self.polls += 1
            if args["run_id"] == "p" * 32:
                return {
                    "run_id": args["run_id"],
                    "status": "completed",
                    "progress": {"done": self.track_count, "total": self.track_count},
                    "result": {
                        "status": "ready",
                        "write_count": self.track_count,
                        "left_out_count": 0,
                        "unchanged_count": 0,
                        "chunk_count": -(-self.track_count // 256),
                        "items": [_item(index) for index in range(50)],
                        "left_out": [],
                        "confirmation_id": "c" * 64,
                    },
                }
            return {
                "run_id": args["run_id"],
                "status": "completed",
                "progress": {"done": self.track_count, "total": self.track_count},
                "result": {"status": "written", "written": self.track_count, "chunks_written": 2},
            }
        if operation == "library.tags.batch.items":
            offset = int(args["offset"])
            items = [
                _item(index)
                for index in range(offset, min(offset + args["limit"], self.track_count))
            ]
            return {**args, "total": self.track_count, "items": items}
        raise AssertionError(operation)


@pytest.fixture
def desktop_collector(qapp: QApplication) -> Iterator[None]:
    """Use the same collector lifetime as the desktop application."""

    gui_thread_priority.freeze_start_up_objects()
    collector = gui_thread_priority._IdleCollection(qapp)
    try:
        yield
    finally:
        collector.stop()
        gui_thread_priority._TUNED[0] = False
        gc.unfreeze()


def _timed(call) -> float:
    """How long ``call`` kept the GUI thread busy: its wall time, or the thread's own processor
    time when that is less. 0.8.64: a loaded machine makes the thread wait for a processor, which
    adds wall time but not the thread's CPU time, while slower code adds both (see the build
    below; Windows counts thread time in 15.6 ms steps)."""

    started, started_cpu = time.perf_counter(), time.thread_time()
    call()
    return min(time.perf_counter() - started, time.thread_time() - started_cpu)


def test_the_selection_snapshot_is_taken_without_per_track_work() -> None:
    tracks = _tracks(_ROWS)
    selection = FilterSelection(
        inventory_filter=InventoryFilter(),
        sort_column=0,
        descending=False,
        model_generation=1,
        ids=tuple(track[0] for track in tracks),
        paths=tuple(track[1] for track in tracks),
        waiting_in_review=frozenset(),
        not_fingerprinted=frozenset(),
    )
    controller = SimpleNamespace(_select_all=selection, _select_all_excluded={3, 4})
    started = time.perf_counter()
    source = LibraryActionsController.tag_editor_track_source(controller)  # type: ignore[arg-type]
    assert time.perf_counter() - started < _GUI_BUDGET_SECONDS
    listed = source()
    assert len(listed) == _ROWS - 2
    assert (3, tracks[2][1]) not in listed


def test_a_large_selection_stays_within_the_gui_budget_and_confirms_once(
    qtbot: QtBot, desktop_collector: None
) -> None:
    service = _RunService()
    tracks = _tracks(_ROWS)
    confirmations: list[WriteConfirmationSpec] = []
    changed: list[object] = []

    def confirm(_dialog, spec: WriteConfirmationSpec) -> bool:
        confirmations.append(spec)
        return True

    def build() -> TagEditorDialog:
        return TagEditorDialog(
            (),
            lambda: service,
            confirm=confirm,
            track_source=lambda: tracks,
            track_count=len(tracks),
        )

    # The 50 ms budget is the window's own build. The first build in a test process
    # also pays one-time imports and Qt style set-up, and a loaded CI runner can add a scheduler
    # pause (53 ms was seen once on Linux CI): build once to warm up, then hold the fastest of
    # five builds to the budget. 0.8.64: on the laptop pool's loaded VM the fastest of three still
    # took 58 ms (12 to 16 ms on a desktop), so a build also passes when the GUI thread's own
    # processor time stays in the budget: a busy machine makes the thread wait for a processor,
    # which adds wall time but not the thread's CPU time, while slower code adds both. Windows
    # counts thread time in 15.6 ms steps, so that reading is used only as the second test. The
    # budget itself is unchanged.
    qtbot.addWidget(build())
    walls: list[float] = []
    cpus: list[float] = []
    dialog: TagEditorDialog | None = None
    for _attempt in range(5):
        started, started_cpu = time.perf_counter(), time.thread_time()
        dialog = build()
        cpus.append(time.thread_time() - started_cpu)
        walls.append(time.perf_counter() - started)
        qtbot.addWidget(dialog)
    assert dialog is not None
    dialog.changed.connect(changed.append)
    dialog.show()
    assert min(walls) < _GUI_BUDGET_SECONDS or min(cpus) < _GUI_BUDGET_SECONDS, (walls, cpus)
    assert "50,000 tracks" in dialog.status.text()
    dialog.field.setCurrentIndex(dialog.field.findData("title"))
    dialog.action.setCurrentIndex(dialog.action.findData("case"))
    dialog.add_action.click()
    # The first expose and layout of the editor can still be pending after show().
    # Measure preview work from an open editor, not the initial window paint.
    qtbot.waitExposed(dialog)
    QApplication.processEvents()
    # While the worker lists the 50,000 tracks and submits them, the window keeps ticking.
    # 0.8.64: each tick also reads the GUI thread's own processor time, so a gap counts as the
    # window's only when the thread was busy for it (a loaded runner stretched one to 69 ms with
    # the thread idle; work on the GUI thread stretches both).
    ticks: list[tuple[float, float]] = []
    heartbeat = QTimer(dialog)
    heartbeat.setInterval(2)
    heartbeat.timeout.connect(lambda: ticks.append((time.perf_counter(), time.thread_time())))
    heartbeat.start()
    assert _timed(dialog.preview.click) < _GUI_BUDGET_SECONDS

    qtbot.waitUntil(lambda: dialog.preview_box.isVisible(), timeout=10_000)
    heartbeat.stop()
    gaps = [min(later[0] - earlier[0], later[1] - earlier[1]) for earlier, later in pairwise(ticks)]
    assert gaps and max(gaps) < _GUI_BUDGET_SECONDS, max(gaps, default=None)
    qtbot.waitUntil(lambda: dialog.page_rows.rowCount() == PAGE_SIZE, timeout=10_000)
    assert service.track_count == _ROWS
    assert dialog.page_label.text() == "Tracks 1 to 100 of 50,000"
    assert dialog.apply_button.isVisible() and dialog.apply_button.isEnabled()
    next_page = dialog.pager.findChild(QToolButton, "pageControlsNext")
    assert _timed(next_page.click) < _GUI_BUDGET_SECONDS
    qtbot.waitUntil(lambda: dialog.page_label.text() == "Tracks 101 to 200 of 50,000")
    rendered = _timed(lambda: dialog.show_page(dict(dialog._page)))
    assert rendered < _GUI_BUDGET_SECONDS, rendered

    assert _timed(dialog.apply_button.click) < _GUI_BUDGET_SECONDS
    assert len(confirmations) == 1
    spec = confirmations[0]
    assert spec.title == "Apply tag changes to 50,000 tracks"
    assert len(spec.rows) == 50
    assert "One Undo" in spec.reversibility
    qtbot.waitUntil(lambda: changed == [()], timeout=10_000)
    assert "Updated 50,000 tracks" in dialog.status.text()
    assert service.calls.count("library.tags.batch.apply") == 1


def test_pause_and_continue_reach_the_run(qtbot: QtBot) -> None:
    service = _RunService()
    tracks = _tracks(300)
    dialog = TagEditorDialog(
        (), lambda: service, track_source=lambda: tracks, track_count=len(tracks)
    )
    qtbot.addWidget(dialog)
    dialog.show()
    dialog._show_run(
        {
            "run_id": "p" * 32,
            "status": "running",
            "progress": {"done": 2, "total": 300, "percent": 0.7, "eta_seconds": 90},
        }
    )
    dialog._run_kind = "preview"
    assert dialog.run_box.isVisible()
    assert dialog.pause_button.isEnabled() and not dialog.continue_button.isEnabled()
    assert "2 of 300 tracks" in dialog.run_text.text()
    assert "left" in dialog.run_text.text()
    assert not dialog.close_button.isEnabled()
    dialog._timer.stop()
    dialog.pause_button.click()
    qtbot.waitUntil(lambda: dialog._run.get("status") == "paused")
    assert dialog.continue_button.isEnabled() and not dialog.pause_button.isEnabled()
    assert "Paused" in dialog.run_text.text()
    assert dialog.close_button.isEnabled()
    dialog.continue_button.click()
    qtbot.waitUntil(lambda: "operations.runs.resume" in service.calls)
    dialog._timer.stop()


def test_cancel_asks_first_and_preview_on_a_paused_edit_asks_continue_or_start_over(
    qtbot: QtBot,
) -> None:
    """0.8.61: no Stop. Cancel asks first (an apply's written chunks stay, with Undo) and sends
    the run's cancel; Preview changes on a paused edit asks Continue or Start over."""

    from beatneat.ui.job_choices import answer_with

    service = _RunService()
    tracks = _tracks(300)
    dialog = TagEditorDialog(
        (), lambda: service, track_source=lambda: tracks, track_count=len(tracks)
    )
    qtbot.addWidget(dialog)
    dialog.show()
    assert not hasattr(dialog, "stop_button")
    dialog.field.setCurrentIndex(dialog.field.findData("title"))
    dialog.action.setCurrentIndex(dialog.action.findData("case"))
    dialog.add_action.click()
    dialog._run_kind = "apply"
    dialog._show_run(
        {"run_id": "a" * 32, "status": "running", "progress": {"done": 2, "total": 300}}
    )
    dialog._timer.stop()
    assert "2 of 300 tracks done · 1%" in dialog.run_text.text()
    assert "Working out the time" in dialog.run_text.text()
    assert dialog.cancel_button.text() == "Cancel…" and dialog.cancel_button.isEnabled()
    with answer_with(cancel=False) as asked:
        dialog.cancel_button.click()
    assert "Undo" in asked[0].detail and "operations.runs.cancel" not in service.calls
    with answer_with(cancel=True):
        dialog.cancel_button.click()
    qtbot.waitUntil(lambda: dialog._run.get("status") == "cancelled")
    assert service.calls[-1] == "operations.runs.cancel"
    assert dialog.run_text.text().startswith("Cancelled")
    assert "stay written" in dialog.run_text.text()
    # A paused preview: Preview changes asks first.
    dialog._run_kind = "preview"
    dialog._show_run(
        {"run_id": "p" * 32, "status": "paused", "progress": {"done": 4, "total": 300}}
    )
    assert dialog.preview.isEnabled()
    with answer_with(start="continue") as asked:
        dialog.preview.click()
    assert asked[0].continue_label == "Continue from 4 of 300 tracks"
    qtbot.waitUntil(lambda: service.calls[-1] == "operations.runs.resume")
    dialog._timer.stop()


def test_library_opens_a_large_edit_with_a_lazy_selection(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.config import UserSettings
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.ui import tag_editor_dialog
    from beatneat.ui.main_window import MainWindow

    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    opened: list[dict[str, Any]] = []

    class _Dialog:
        def __init__(self, tracks, _factory, **kwargs: Any) -> None:
            opened.append({"tracks": tracks, **kwargs})
            self.changed = SimpleNamespace(connect=lambda _slot: None)

        def exec(self) -> int:
            return 0

        def deleteLater(self) -> None:
            return None

    listed: list[int | None] = []
    actions = window.library_actions_controller
    monkeypatch.setattr(tag_editor_dialog, "TagEditorDialog", _Dialog)
    monkeypatch.setattr(actions, "inventory_selection_count", lambda: _ROWS)
    monkeypatch.setattr(
        actions,
        "tag_editor_track_source",
        lambda *, limit=None: lambda: listed.append(limit) or _tracks(limit or _ROWS),
    )
    window._user_settings = UserSettings(tag_editor_enabled=True, tag_editor_batch_size=1_000)
    window.library_page.open_tag_editor()
    assert opened == []
    assert "Narrow the selection to 1,000 tracks" in window.status_label.text()

    window._user_settings = UserSettings(tag_editor_enabled=True, tag_editor_batch_size=None)
    window.library_page.open_tag_editor()
    assert len(opened) == 1
    assert opened[0]["tracks"] == ()
    assert opened[0]["track_count"] == _ROWS
    assert callable(opened[0]["track_source"])
    assert listed == []  # the GUI thread never listed the selection
    assert len(opened[0]["sample_source"]()) == tag_editor_dialog.NAME_MATCH_SAMPLE
    assert listed == [tag_editor_dialog.NAME_MATCH_SAMPLE]
