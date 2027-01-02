"""Research on the redesigned page (0.9.9): which tracks, the run it follows, what it found, and
the hand-over to Review. The page alone over a job the test drives, and in the window over
synthetic records (no provider, no network, no file)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QTabBar
from tests.unit.application.test_v099l_research_outcomes import _proposal, _propose, _track

from beatneat.application.research_outcomes import (
    ResearchReport,
    ResearchScope,
    ResearchState,
    ResearchTrack,
)
from beatneat.automation.desktop_server import DesktopServer
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository
from beatneat.ui import (
    research_page,
    research_results,
    thread_lifetime,
)
from beatneat.ui.background_workers import IdentificationWorker
from beatneat.ui.job_choices import answer_with
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.research_page import (
    CHOSEN,
    FOLDER,
    NEED,
    NEW,
    SELECTED,
    ResearchPage,
    happened_text,
)
from beatneat.ui.tool_run import READ_ONLY_STEP_NAMES
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW, PAGE_SCOPE
from beatneat.ui.window_jobs import ITEM_LOOP, WindowJob

_HERE = Path("C:/Library/Mara Quill")
_NO_PRINT = ResearchTrack(_HERE / "bare.mp3", ResearchState.FINGERPRINT)
_REPORT = ResearchReport(
    (
        ResearchTrack(
            _HERE / "a.mp3",
            ResearchState.READY,
            "Mara Quill — Lantern Song",
            (("title", "Lantern song", "Lantern Song"), ("album", "", "Paper Moons")),
        ),
        ResearchTrack(
            _HERE / "b.mp3",
            ResearchState.READY,
            "Mara Quill — Paper Boat",
            (("title", "Paper boat", "Paper Boat"),),
        ),
        ResearchTrack(_HERE / "c.mp3", ResearchState.RIGHT),
        ResearchTrack(
            _HERE / "d.mp3",
            ResearchState.UNPLACED,
            "No provider-backed candidate met the evidence rules for these tags.",
        ),
        _NO_PRINT,
    )
)


def _scope(ready: int, without: int = 0, again: int = 0) -> ResearchScope:
    tracks = tuple(_HERE / f"{index}.mp3" for index in range(ready))
    bare = tuple(_HERE / f"bare {index}.mp3" for index in range(without))
    return ResearchScope(tracks, bare, frozenset(tracks[:again]))


class Run:
    """A page over a job the test moves along."""

    def __init__(self, qtbot: Any) -> None:
        self.running = False
        self.calls: list[str] = []
        self.job: WindowJob[Any] = WindowJob(
            "identification",
            label="Researching",
            controls=ITEM_LOOP,
            busy=lambda: self.running,
            on_stop=lambda: self.calls.append("pause"),
            on_continue=self._go_on,
            continue_ready=lambda: True,
        )
        self.job.unit = "tracks"
        self.page = ResearchPage(lambda: [self.job])
        qtbot.addWidget(self.page)
        self.page.resize(1000, 700)
        self.page.show()

    def _go_on(self) -> bool:
        self.calls.append("continue")
        self.running = True
        self.job.begin(3, carried=True)  # the tracks left
        return True

    def start(self, done: int, total: int) -> None:
        self.running = True
        self.job.begin(total)
        self.job.advance(done, total)
        self.page.refresh_job()

    def end(self) -> None:
        self.running = False
        self.job.release()
        self.page.refresh_job()


# ---- the page alone -------------------------------------------------------------------------


def test_the_page_counts_the_tracks_and_says_what_it_reads(qtbot: Any) -> None:
    page = Run(qtbot).page
    assert page.steps.names != READ_ONLY_STEP_NAMES
    page.set_scope(NEW, None)
    assert page.summary.headline_label.text() == "Counting the tracks…"
    assert not page.research_button.isVisible()

    page.set_scope(NEW, _scope(11, without=2), seconds_each=3.0)

    assert page.steps.current == PAGE_SCOPE
    assert page.tracks_box.currentText() == "Not identified yet · 13"
    assert page.summary.headline_label.text() == "11 tracks can be researched"
    note = page.summary.note_label.text()
    assert "2 " in note and "fingerprint" in note
    assert "less than a minute" in note and "AcoustID" in note
    assert "No file is changed" in note
    assert page.research_button.text() == "Research 11 tracks"
    assert page.research_button.property("kind") == "primary"
    # Nothing was researched: no card, no chips, no empty table.
    assert not page.card.isVisible() and not page.chips.isVisible()
    assert not page.results_table.isVisible()


@pytest.mark.parametrize(
    ("kind", "headline"),
    [
        (SELECTED, "No track is selected in Library"),
        (NEW, "Research has an answer for every track"),
        (FOLDER, "The Library has no track in this folder"),
    ],
)
def test_no_track_to_research_says_why(qtbot: Any, kind: str, headline: str) -> None:
    page = Run(qtbot).page
    page.set_scope(kind, ResearchScope(), folder=Path("C:/Library/Empty"))
    assert page.summary.headline_label.text() == headline
    assert not page.research_button.isVisible()


def test_tracks_without_any_fingerprint_offer_to_make_them(qtbot: Any) -> None:
    page = Run(qtbot).page
    asked: list[Any] = []
    page.fingerprint_requested.connect(asked.append)
    page.research_requested.connect(lambda: asked.append("research"))
    scope = _scope(0, without=3)
    page.set_scope(FOLDER, scope, folder=Path("C:/Library/New"))
    assert page.tracks_box.currentText() == "Folder New"
    assert page.summary.headline_label.text() == "3 tracks need a fingerprint first"
    assert page.research_button.text() == "Fingerprint and research 3 tracks"
    page.research_button.click()
    assert asked == [scope.without]


def test_a_folder_is_asked_for_and_a_closed_question_changes_nothing(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = Run(qtbot).page
    page.set_scope(NEW, _scope(4))
    asked: list[Any] = []
    page.scope_requested.connect(lambda kind, folder: asked.append((kind, folder)))
    answers = iter(["", "C:/Library/Mara Quill"])
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_args: next(answers))
    for _time in range(2):
        page.tracks_box.setCurrentIndex(page.tracks_box.findData(FOLDER))
        page.tracks_box.activated.emit(page.tracks_box.currentIndex())
        if not asked:
            assert page.tracks_box.currentData() == NEW
    assert asked == [(FOLDER, Path("C:/Library/Mara Quill"))]


def test_a_run_shows_how_far_it_is_and_can_pause_continue_and_cancel(qtbot: Any) -> None:
    run = Run(qtbot)
    page = run.page
    page.set_scope(CHOSEN, _scope(5))
    ended: list[bool] = []
    page.job_ended.connect(lambda: ended.append(True))
    run.start(2, 5)
    page.set_report(
        ResearchReport(
            (
                _REPORT.tracks[0],
                _REPORT.tracks[2],
                *(ResearchTrack(_HERE / f"{n}.mp3", ResearchState.WAITING) for n in range(3)),
            )
        )
    )

    assert page.steps.current == PAGE_CHECK
    assert not page.summary.isVisible() and not page.card.isVisible()
    line = page.run_line
    assert line.isVisible() and line.title_label.text() == "Researching 2 of 5 tracks"
    assert "1 proposal so far" in line.progress_label.text()
    assert (line.progress_bar.value(), line.progress_bar.maximum()) == (2, 5)
    # A track it has not reached is Waiting, never "couldn't place".
    assert page.chips.buttons["waiting"].isVisible()
    assert not page.chips.buttons["unplaced"].isVisible()
    line.pause_button.click()
    assert run.calls == ["pause"]

    run.end()
    assert ended == [True]
    assert page.steps.current == PAGE_CHECK
    assert line.title_label.text() == "Paused at 2 of 5"
    assert page.research_button.text() == "Start over…"
    assert page.research_button.property("kind") != "primary"
    line.continue_button.click()
    assert run.calls == ["pause", "continue"]
    assert line.title_label.text() == "Researching 2 of 5 tracks"
    with answer_with(cancel=False):
        line.cancel_button.click()
    assert run.running


def test_previous_proposals_do_not_make_a_failed_fingerprint_retry_researched(qtbot: Any) -> None:
    page = Run(qtbot).page
    page.set_scope(CHOSEN, _scope(5))
    page.set_report(_REPORT)
    page.set_finished(1, 2.0)
    page.set_report(_REPORT)
    assert page.card.note_label.text().startswith("Went through 1 track")
    assert page.card.title_label.text() == "2 proposals wait in Review"


def test_the_result_says_what_waits_and_lists_what_needs_the_person(qtbot: Any) -> None:
    page = Run(qtbot).page
    page.set_scope(CHOSEN, _scope(5))
    page.set_finished(4, 48.0)
    page.set_report(_REPORT)

    # One track has no fingerprint, so not every track was checked: the card names it.
    assert page.steps.current == PAGE_REVIEW and page.steps.partial == {PAGE_CHECK}
    assert page.steps.facts[PAGE_CHECK].text() == "1 not checked"
    assert page.steps.facts[PAGE_REVIEW].text() == "2 proposals"
    assert page.card.left_label.text() == "1 needs a fingerprint first and is left out."
    assert page.card.isVisible()
    assert page.card.title_label.text() == "2 proposals wait in Review"
    note = page.card.note_label.text()
    assert "4 tracks" in note and "48 s" in note and "no file changed" in note.lower()
    assert page.card.table_text()[1:] == [
        ["Titles", "2", "Lantern song → Lantern Song"],
        ["Albums", "1", "Paper Moons"],
    ]
    # The list starts with the tracks research could not finish; Review has the others.
    assert page.chips.value() == NEED
    model = page.results_model
    texts = [[model.text_for_paint(row, col) for col in (0, 2)] for row in range(model.rowCount())]
    assert texts == [["d.mp3", "Nothing sure was found"], ["bare.mp3", "No fingerprint yet"]]
    assert page.deep_button.text() == "Deep research on 1 track"
    assert page.fingerprint_button.text() == "Fingerprint and research 1 track"
    assert page.library_button.text() == "Show 2 in Library"

    asked: list[Any] = []
    page.review_requested.connect(asked.append)
    page.deep_research_requested.connect(asked.append)
    page.fingerprint_requested.connect(asked.append)
    page.library_requested.connect(asked.append)
    page.card.open_button.click()
    page.deep_button.click()
    page.fingerprint_button.click()
    page.library_button.click()
    assert asked == [
        (_HERE / "a.mp3", _HERE / "b.mp3"),
        (_HERE / "d.mp3",),
        (_HERE / "bare.mp3",),
        (_HERE / "d.mp3", _HERE / "bare.mp3"),
    ]


def test_the_buttons_act_on_the_selected_tracks(qtbot: Any) -> None:
    page = Run(qtbot).page
    page.set_report(_REPORT)
    page.results_table.selectRow(1)
    assert not page.deep_button.isVisible()
    assert page.library_button.text() == "Show 1 in Library"
    # The list follows a running research; the selection stays on its track.
    page.set_report(ResearchReport(_REPORT.tracks[2:]))
    assert page._listed() == [_NO_PRINT]


def test_a_chip_shows_the_other_tracks_and_enter_opens_one(qtbot: Any) -> None:
    page = Run(qtbot).page
    page.set_report(_REPORT)
    opened: list[Any] = []
    page.proposal_requested.connect(opened.append)
    page.library_requested.connect(opened.append)
    page.chips.buttons["ready"].click()
    assert page.results_model.rowCount() == 2
    assert page.results_model.text_for_paint(0, 2) == "Waits in Review: Mara Quill — Lantern Song"
    page.results_table.activated.emit(page.results_model.index(0, 0))
    page.chips.buttons["right"].click()
    page.results_table.activated.emit(page.results_model.index(0, 0))
    assert opened == [str(_HERE / "a.mp3"), (_HERE / "c.mp3",)]


def test_a_click_on_a_title_sorts_and_the_rows_keep_their_tracks(qtbot: Any) -> None:
    page = Run(qtbot).page
    page.set_report(_REPORT)
    page.results_model.sort(0, Qt.SortOrder.AscendingOrder)
    assert [track.path.name for track in page.results_model.tracks] == ["bare.mp3", "d.mp3"]
    index = page.results_model.index(0, 2)
    assert page.results_model.data(index, Qt.ItemDataRole.UserRole) == str(_NO_PRINT.path)
    # The selection goes along, and the list a running research refreshes keeps the order.
    page.results_table.selectRow(0)
    page.results_model.sort(0, Qt.SortOrder.DescendingOrder)
    assert page._listed() == [_NO_PRINT]
    more = ResearchTrack(_HERE / "e.mp3", ResearchState.UNPLACED)
    page.set_report(ResearchReport((*_REPORT.tracks, more)))
    names = [track.path.name for track in page.results_model.tracks]
    assert names == ["e.mp3", "d.mp3", "bare.mp3"]
    assert page._listed() == [_NO_PRINT]


@pytest.mark.parametrize(
    ("stored", "shown"),
    [
        ("No provider-backed candidate met x", "Nothing sure was found"),
        (
            "Fingerprint candidates conflicted with the explicit title",
            "The fingerprint and the file name disagree",
        ),
        ("Fingerprint candidates materially disagreed with the local song length", "length"),
        (
            "The recording identity was found, but no verified original album",
            "The recording is known, but not its original album",
        ),
        ("Something the page does not know", "Nothing sure was found"),
    ],
)
def test_reasons_are_plain_and_the_whole_one_is_the_tip(
    qtbot: Any, stored: str, shown: str
) -> None:
    track = ResearchTrack(_HERE / "d.mp3", ResearchState.UNPLACED, stored)
    assert shown in happened_text(track)
    page = Run(qtbot).page
    page.set_report(ResearchReport((track,)))
    tip = page.results_model.data(page.results_model.index(0, 2), Qt.ItemDataRole.ToolTipRole)
    assert tip


def test_other_states_have_their_own_words() -> None:
    def text(state: ResearchState, detail: str = "") -> str:
        return happened_text(ResearchTrack(_HERE / "d.mp3", state, detail))

    assert text(ResearchState.REJECTED) == "You rejected its proposal"
    assert text(ResearchState.GONE) == "No longer in the Library"
    assert text(ResearchState.NEW) == "Not researched yet"
    assert text(ResearchState.READY) == "Waits in Review"
    assert "AcoustID did not answer" in text(ResearchState.FAILED, "AcoustID did not answer.")


def test_a_window_that_only_reads_says_so_and_asks_at_the_click(qtbot: Any) -> None:
    page = Run(qtbot).page
    page.set_scope(CHOSEN, _scope(3))
    started: list[Any] = []
    page.research_requested.connect(lambda: started.append(True))
    asked: list[tuple[str, Callable[[], None]]] = []

    def blocker(action: str, retry: Callable[[], None]) -> str:
        asked.append((action, retry))
        return "This window only reads."

    page.write_blocker = blocker
    page.refresh_write_access()
    assert page.research_button.isEnabled()  # the click asks (0.9.7), it is never dead
    page.research_button.click()
    assert started == []
    assert asked and asked[-1][0] == "research tracks"
    page.write_blocker = lambda _action, _retry: None
    asked[-1][1]()
    assert started == [True]


def test_the_page_works_with_the_keyboard_alone(qtbot: Any) -> None:
    page = Run(qtbot).page
    page.set_scope(CHOSEN, _scope(3))
    page.set_report(_REPORT)
    page.activateWindow()
    qtbot.waitUntil(page.isActiveWindow)
    page.header.help_button.setFocus()
    order = []
    for _step in range(4):
        qtbot.keyClick(page.focusWidget(), Qt.Key.Key_Tab)
        order.append(page.focusWidget())
    parts = page.findChild(QTabBar, "joinedToolParts")  # 0.9.13: the other parts of the tool
    assert order == [parts, page.tracks_box, page.deep_box, page.research_button]
    started: list[Any] = []
    page.research_requested.connect(lambda: started.append("research"))
    page.review_requested.connect(lambda _paths: started.append("review"))
    page.deep_research_requested.connect(lambda _paths: started.append("deep"))
    for button in (page.research_button, page.card.open_button, page.deep_button):
        button.setFocus()
        qtbot.keyClick(button, Qt.Key.Key_Return)
    assert started == ["research", "review", "deep"]


def test_a_long_list_follows_a_running_research_every_so_often(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The counts follow every track; filling a whole library's table again each time blocked the
    window for seconds."""

    monkeypatch.setattr(research_page, "LONG_LIST", 3)
    now = [100.0]
    monkeypatch.setattr(research_page, "time", SimpleNamespace(monotonic=lambda: now[0]))
    run = Run(qtbot)
    page = run.page
    paths = tuple(_HERE / f"{index}.mp3" for index in range(6))
    page.set_pending_tracks(paths)
    assert page.report.tracks == []  # it shows once it is read
    run.start(0, 6)
    page.set_report(ResearchReport(ResearchTrack(p, ResearchState.WAITING) for p in paths))
    filled: list[bool] = []
    page.results_model.modelReset.connect(lambda: filled.append(True))
    page.results_table.selectRow(5)

    for index in range(3):
        now[0] += 1
        run.job.advance(index + 1, 6)
        page.update_tracks((ResearchTrack(paths[index], ResearchState.READY, "Mara Quill"),))
        page.refresh_job()

    assert filled == []
    assert page.chips.buttons["waiting"].text().split() == ["Waiting", "3"]
    assert "3 proposals so far" in page.run_line.progress_label.text()
    now[0] += research_page.LIST_SECONDS
    page.refresh_job()
    assert filled == [True]
    assert page.results_model.rowCount() == 3
    assert [track.path for track in page._listed()] == [paths[5]]  # still selected

    # Once it ends the list is complete at once.
    page.update_tracks(ResearchTrack(p, ResearchState.UNPLACED) for p in paths[3:])
    page.chips.buttons["unplaced"].click()
    page.update_tracks((ResearchTrack(paths[0], ResearchState.UNPLACED),))
    assert page.results_model.rowCount() == 3
    run.end()
    assert page.results_model.rowCount() == 4


def test_a_button_leaves_out_what_the_list_tried_already(qtbot: Any) -> None:
    """Deep research took the same first 256 tracks at every click."""

    page = Run(qtbot).page
    paths = tuple(_HERE / f"{index:03d}.mp3" for index in range(300))
    page.set_report(ResearchReport(ResearchTrack(p, ResearchState.UNPLACED) for p in paths))
    asked: list[Any] = []
    page.deep_research_requested.connect(asked.append)
    page.fingerprint_requested.connect(asked.append)
    assert page.deep_button.text() == "Deep research on 300 tracks"
    page.deep_button.click()
    page.deep_tried.update(asked[0])
    page.set_report(ResearchReport(page.report.tracks))
    assert asked == [paths]
    assert page.deep_button.isVisible() and not page.deep_button.isEnabled()
    assert "select them" in page.deep_button.toolTip()
    # Tracks selected by hand are tried again.
    page.results_table.selectRow(7)
    assert page.deep_button.isEnabled()
    page.deep_button.click()
    assert asked[1] == (paths[7],)

    # The same for the tracks without a fingerprint, in the list and above it.
    scope = _scope(0, without=3)
    page.print_tried.add(scope.without[0])
    page.set_scope(FOLDER, scope, folder=_HERE)
    page.set_report(
        ResearchReport(ResearchTrack(p, ResearchState.FINGERPRINT) for p in scope.without)
    )
    page.fingerprint_button.click()
    page.research_button.click()
    assert asked[2:] == [scope.without[1:], scope.without[1:]]
    page.print_tried.update(scope.without)
    page.set_scope(FOLDER, scope, folder=_HERE)
    assert page.research_button.text() == "Fingerprint and research 3 tracks"
    assert not page.research_button.isEnabled() and "above" in page.research_button.toolTip()


def test_pause_and_cancel_act_on_the_run_shown(qtbot: Any) -> None:
    calls: list[str] = []
    running = [False]

    def job(name: str, busy: Callable[[], bool]) -> WindowJob[Any]:
        made: WindowJob[Any] = WindowJob(
            name,
            label="Researching",
            controls=ITEM_LOOP,
            busy=busy,
            on_stop=lambda: calls.append(name),
            continue_ready=lambda: True,
            on_continue=lambda: True,
        )
        made.unit = "tracks"
        return made

    paused, own = job("track_server_run", lambda: False), job("identification", lambda: running[0])
    paused.begin(9)
    paused.advance(4, 9)
    paused.state = "stopped"
    page = ResearchPage(lambda: [paused, own])
    qtbot.addWidget(page)
    page.show()
    assert page.run_line.title_label.text() == "Paused at 4 of 9"
    running[0] = True
    own.begin(2)
    page.refresh_job()
    assert page.run_line.title_label.text() == "Researching 0 of 2 tracks"
    page.run_line.pause_button.click()
    assert calls == ["identification"]
    page.shutdown()


# ---- in the window --------------------------------------------------------------------------


@pytest.fixture
def factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


@pytest.fixture
def held(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """The research workers the controller starts, held: the test ends them."""

    workers: list[Any] = []
    start = thread_lifetime.start_worker

    def hold(thread: Any, worker: Any, slot: str = "run", *, asked: bool = True) -> None:
        if isinstance(worker, IdentificationWorker):
            workers.append(worker)
        else:
            start(thread, worker, slot, asked=asked)

    monkeypatch.setattr(thread_lifetime, "start_worker", hold)
    return workers


def _window(qtbot: Any, factory: SessionFactory) -> MainWindow:
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window._provider_settings_ready = lambda: True  # type: ignore[method-assign]
    window._deep_research_settings_ready = lambda: True  # type: ignore[method-assign]
    return window


def _finish(window: MainWindow, *done: Path, failed: int = 0, termination: str = "completed"):  # type: ignore[no-untyped-def]
    """The held run did ``done`` and ended."""

    controller = window.identification_controller
    total = len(controller._identification_paths)
    for index, path in enumerate(done, 1):
        controller._on_identification_progress(index, total, str(path))
    controller._on_identification_finished(0, 0, 0, 0, failed, termination)
    controller._on_identification_thread_finished()


def test_the_tools_entry_counts_the_tracks_nobody_researched(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, held: list[Any]
) -> None:
    new = _track(factory, tmp_path / "new.mp3")
    bare = _track(factory, tmp_path / "bare.mp3", fingerprint=False)
    _track(factory, tmp_path / "done.mp3", identification_state="identified")
    window = _window(qtbot, factory)
    page = window.research_workspace
    window.tools_wiring.show_research_page()
    assert page.kind == NEW
    assert page.summary.headline_label.text() == "1 track can be researched"

    # One track without a fingerprint no longer keeps the others from starting.
    page.research_button.click()

    assert [worker._paths for worker in held] == [(new,)]
    assert window._research_paths == (new, bare)
    assert page.steps.current == PAGE_CHECK
    _propose(factory, new, _proposal(1, 0.9))
    _finish(window, new)
    assert page.steps.current == PAGE_REVIEW and page.steps.partial == {PAGE_CHECK}
    states = {track.path: track.state for track in page.report.tracks}
    assert states[bare] is ResearchState.FINGERPRINT
    # Counted again: a second click would have researched the same track.
    assert page.summary.headline_label.text() == "1 track needs a fingerprint first"
    assert page.research_button.text() == "Fingerprint and research 1 track"


def test_coming_back_to_the_page_counts_again(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, held: list[Any]
) -> None:
    """Tools was left and chosen again: another part researched a track meanwhile."""

    first = _track(factory, tmp_path / "first.mp3")
    second = _track(factory, tmp_path / "second.mp3")
    window = _window(qtbot, factory)
    page = window.research_workspace
    window.tools_wiring.show_research_page()
    assert page.research_button.text() == "Research 2 tracks"
    _propose(factory, first, _proposal(1, 0.9))
    page.came_back.emit()
    page.research_button.click()
    assert held[0]._paths == (second,)


def test_a_folder_and_the_selection_are_counted(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, held: list[Any]
) -> None:
    here = _track(factory, tmp_path / "Here" / "a.mp3", identification_state="identified")
    other = _track(factory, tmp_path / "There" / "b.mp3")
    window = _window(qtbot, factory)
    page = window.research_workspace
    window.library_page.inventory_table.selectAll()
    window.tools_wiring.show_research_page()
    assert page.kind == SELECTED and page.tracks_box.currentText() == "Selected in Library · 2"
    page.scope_requested.emit(FOLDER, tmp_path / "Here")
    assert page.tracks_box.currentText() == "Folder Here"
    page.research_button.click()
    assert held[0]._paths == (here,)
    assert other not in window._research_paths


def test_the_chosen_tracks_can_be_chosen_again_after_another_choice(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, held: list[Any]
) -> None:
    first = _track(factory, tmp_path / "first.mp3", identification_state="unresolved")
    new = _track(factory, tmp_path / "new.mp3")
    window = _window(qtbot, factory)
    page = window.research_workspace
    window.identification_controller._open_with((first,))
    window.tools_wiring.show_research_page()
    assert page.tracks_box.currentText() == "1 chosen track"
    page.scope_requested.emit(NEW, None)
    page.research_button.click()
    assert held[0]._paths == (new,)
    _finish(window, new)
    # The page now lists another run's tracks; the first choice still means the first ones.
    assert page.tracks_box.itemText(page.tracks_box.findData(CHOSEN)) == "1 chosen track"
    page.scope_requested.emit(CHOSEN, None)
    page.research_button.click()
    assert held[1]._paths == (first,)


def test_deep_research_goes_on_with_what_a_run_could_not_place(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, held: list[Any]
) -> None:
    lost = _track(factory, tmp_path / "lost.mp3")
    found = _track(factory, tmp_path / "found.mp3")
    window = _window(qtbot, factory)
    page = window.research_workspace
    window.identification_controller._open_with((lost, found))
    window.tools_wiring.show_research_page()
    page.deep_box.setChecked(True)
    page.research_button.click()
    assert held[0]._paths == (lost, found)
    _track(factory, lost, identification_state="unresolved")
    _propose(factory, found, _proposal(1, 0.9))
    _finish(window, lost, found)

    qtbot.waitUntil(lambda: len(held) == 2)
    assert held[1]._paths == (lost,)
    assert window.identification_controller._identification_mode == "deep_research"
    assert page.run_line.title_label.text() == "Deep research on 0 of 1 tracks"
    _finish(window, lost)
    qtbot.wait(50)
    assert len(held) == 2  # it never starts itself again
    assert page.card.title_label.text() == "No proposal for these tracks"
    assert page.earlier_card.title_label.text() == "1 proposal waits in Review"


def test_a_paused_run_does_not_go_on_with_deep_research(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, held: list[Any]
) -> None:
    paths = tuple(_track(factory, tmp_path / f"{index}.mp3") for index in range(3))
    window = _window(qtbot, factory)
    controller = window.identification_controller
    controller._open_with(paths)
    window.tools_wiring.show_research_page()
    page = window.research_workspace
    page.deep_box.setChecked(True)
    page.research_button.click()
    _track(factory, paths[0], identification_state="unresolved")
    controller.job.pause()
    _finish(window, paths[0], termination="stopped")
    qtbot.wait(50)
    assert len(held) == 1
    assert page.steps.current == PAGE_CHECK
    # What it has not reached still waits; it is not "couldn't place".
    assert page.report.count(ResearchState.WAITING) == 2
    page.run_line.continue_button.click()
    assert held[1]._paths == paths[1:]


def test_a_source_that_is_off_says_so_once_with_the_way_to_settings(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, held: list[Any]
) -> None:
    path = _track(factory, tmp_path / "a.mp3")
    window = _window(qtbot, factory)
    window._provider_settings_ready = lambda: False  # type: ignore[method-assign]
    window.identification_controller._open_with((path,))
    window.tools_wiring.show_research_page()
    page = window.research_workspace
    page.research_button.click()
    assert held == []
    assert "Turn on online lookups" in page.outcome.message_label.text()
    assert page.outcome.buttons[0].text() == "Open Settings"

    window._provider_settings_ready = lambda: True  # type: ignore[method-assign]
    page.research_button.click()
    assert not page.outcome.isVisibleTo(page)
    _track(
        factory, path, identification_state="failed", unresolved_reason="AcoustID did not answer."
    )
    _finish(window, path, failed=1)
    assert page.outcome.message_label.text().startswith("No track got an answer.")
    assert page.steps.current == PAGE_CHECK
    assert not page.card.isVisibleTo(page)  # there is no result to hand over
    assert "AcoustID did not answer." in page.outcome.message_label.text()


def test_results_open_in_review_and_the_library(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ready = _track(factory, tmp_path / "ready.mp3")
    _propose(factory, ready, _proposal(1, 0.9))
    lost = _track(factory, tmp_path / "lost.mp3", identification_state="unresolved")
    window = _window(qtbot, factory)
    controller = window.identification_controller
    controller._open_with((ready, lost))
    window.tools_wiring.show_research_page()
    page = window.research_workspace
    shown: list[Any] = []
    monkeypatch.setattr(
        window.library_page,
        "show_tracks_in_library",
        lambda paths, label, *, source: shown.append((paths, label, source)),
    )
    page.library_button.click()
    assert shown == [((lost,), "1 track", "Research")]
    page.card.open_button.click()
    assert window.navigation.currentRow() == Workspace.REVIEW
    assert [index.row() for index in window.review_page.review_table.selectedIndexes()][:1] == [0]


def test_open_restored_approvals_reveals_only_those_tracks(
    qtbot: Any, factory: SessionFactory, tmp_path: Path
) -> None:
    from beatneat.db.review_repository import IdentificationReviewRepository
    from beatneat.ui.tool_model import review_place

    paths = [_track(factory, tmp_path / f"{n}.mp3") for n in range(3)]
    for path in paths:
        _propose(factory, path, _proposal(1, 0.98))
    with factory.begin() as session:
        review = IdentificationReviewRepository(session)
        for item in review.list_queue(limit=10, offset=0):
            review.approve_candidate(Path(item.path), item.top_candidate_id)
    window = _window(qtbot, factory)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_workspace.set_evidence_visible(True)
    window.review_page.review_search_box.setText("hidden")
    window.navigation.setCurrentRow(Workspace.TOOLS)
    wanted = tuple(map(str, paths[1:]))
    window.tools_wiring.open_place(review_place("approved", paths=wanted))
    qtbot.waitUntil(lambda: window.review_page.review_model.rowCount() == 2)
    queue = window.review_queue_controller
    assert {queue.review_item_at_row(i).path for i in range(2)} == set(wanted)
    assert not window.review_workspace.evidence_visible
    assert not window.review_workspace.queue_panel.isHidden()


@pytest.mark.parametrize("in_background", [False, True])
def test_proposals_newer_than_review_s_rows_are_opened(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, in_background: bool
) -> None:
    """Another program made the proposals after Review was read. Review said that none of the
    tracks waits there."""

    def names() -> list[str]:
        queue, table = window.review_queue_controller, window.review_page.review_table
        rows = sorted({index.row() for index in table.selectedIndexes()})
        return sorted(Path(queue.review_item_at_row(row).path).name for row in rows)

    old = _track(factory, tmp_path / "old.mp3")
    _propose(factory, old, _proposal(1, 0.9))
    new = tuple(_track(factory, tmp_path / f"{index}.mp3") for index in range(2))
    window = _window(qtbot, factory)
    model = window.review_page.review_model
    window.navigation.setCurrentRow(Workspace.REVIEW)
    try:
        window._defer_startup_work = in_background
        if in_background:
            window.review_queue_controller.reload_review_queue_in_background()
        qtbot.waitUntil(lambda: model.rowCount() == 1, timeout=20_000)
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        for path in new:
            _propose(factory, path, _proposal(1, 0.9))
        window.identification_controller._open_with(new)
        window.tools_wiring.show_research_page()
        page = window.research_workspace
        qtbot.waitUntil(lambda: page.card.isVisibleTo(page), timeout=20_000)
        assert page.card.open_button.text() == "Open 2 in Review"

        window.review_workspace.set_evidence_visible(True)
        page.card.open_button.click()

        qtbot.waitUntil(lambda: names() == ["0.mp3", "1.mp3"], timeout=20_000)
        assert not window.review_workspace.evidence_visible
        assert not window.review_workspace.queue_panel.isHidden()
        assert model.rowCount() == 2
        assert window._review_state_filter == "decide"
        window.review_page.review_filter_chip_row.chips["research"].click()
        qtbot.waitUntil(lambda: model.rowCount() == 3)
        said = window.review_page.review_action_status.text()
        assert "None of" not in said and "Reading" not in said

        # Library asks too, and says so when a track really has nothing in Review.
        bare = _track(factory, tmp_path / "bare.mp3")
        late = _track(factory, tmp_path / "late.mp3")
        _propose(factory, late, _proposal(1, 0.9))
        window.library_page.show_paths_in_review((bare, late))
        qtbot.waitUntil(lambda: names() == ["late.mp3"], timeout=20_000)
        said = window.review_page.review_action_status.text()
        assert said == "1 selected track has no proposal in Review."

        # A proposal newer than the queue can be the last song of a large selection.
        last = _track(factory, tmp_path / "last.mp3")
        _propose(factory, last, _proposal(1, 0.9))
        paths = tuple(tmp_path / f"absent-{i}.mp3" for i in range(2000))
        window.library_page.show_paths_in_review((*paths, last))
        qtbot.waitUntil(lambda: names() == ["last.mp3"], timeout=5000)
    finally:
        window._defer_startup_work = False


def test_the_background_server_s_run_is_followed_like_an_own_one(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A window that only reads: the server takes the run (at most 256 tracks), and the page
    shows its progress, keeps the tracks it has not reached waiting, and reads the results."""

    paths = tuple(_track(factory, tmp_path / f"{index:03d}.mp3") for index in range(3))
    window = _window(qtbot, factory)
    controller = window.identification_controller
    controller._open_with(paths)
    monkeypatch.setattr(MainWindow, "database_writer_state", property(lambda _window: "readonly"))
    # The server holds the writer: a click goes to it, and nothing asks to switch.
    monkeypatch.setattr(window.writer_lease_controller, "tool_server_holder", lambda: object())
    running = [False]
    job: WindowJob[Any] = WindowJob(
        "track_server_run", label="Identifying tracks", controls=ITEM_LOOP, busy=lambda: running[0]
    )
    job.unit = "tracks"
    runs = SimpleNamespace(job=job, shutdown=lambda: None, failure="", was_cancelled=False)
    sent: list[Any] = []

    def take(operation: str, tracks: tuple[Path, ...], *, action: str, retry: Any) -> bool:
        sent.append((operation, tracks))
        window.track_menu_controller._server_runs = runs  # type: ignore[assignment]
        running[0], runs.failure, runs.was_cancelled = True, "", False
        job.begin(len(tracks))
        job.advance(1, len(tracks))
        return True

    monkeypatch.setattr(window.track_menu_controller, "run_selected_on_server", take)
    window.tools_wiring.show_research_page()
    page = window.research_workspace
    page.set_scope(CHOSEN, _scope(300), limit=None)
    assert page.research_button.text() == "Research 300 tracks"
    controller._read_research_scope()
    controller.start_research_workspace()

    assert sent == [("library.identify", paths)]
    assert page.run_line.title_label.text() == "Researching 1 of 3 tracks"
    assert "server" in page.run_line.note_label.text()
    assert page.report.count(ResearchState.WAITING) == 2
    _track(factory, paths[1], identification_state="unresolved")
    job.advance(3, 3)
    running[0] = False
    job.release()
    page.refresh_job()
    assert controller.research_jobs() == [controller.job]
    # The server went through three tracks, but only one has an answer.
    assert page.steps.current == PAGE_REVIEW and page.steps.partial == {PAGE_CHECK}
    assert "Went through 3 tracks" in page.card.note_label.text()
    assert page.card.left_label.text() == "2 tracks have no answer yet; the list says why."
    assert page.report.count(ResearchState.WAITING) == 0
    assert page.report.count(ResearchState.UNPLACED) == 1

    # A server that stops or does not answer is said on the page.
    for failure, cancelled, said in (
        (
            "The connection was lost",
            False,
            "The background server did not finish the research. The connection was lost.",
        ),
        ("", True, "Research was cancelled. What it found stays saved."),
    ):
        page.research_button.click()
        assert not page.outcome.isVisibleTo(page)
        runs.failure, runs.was_cancelled = failure, cancelled
        running[0] = False
        job.release()
        page.refresh_job()
        assert page.outcome.message_label.text() == said
        assert page.steps.current == (PAGE_CHECK if failure else PAGE_REVIEW)
    assert len(sent) == 3


def test_a_paused_research_of_an_earlier_session_lists_its_tracks(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, held: list[Any]
) -> None:
    paths = tuple(_track(factory, tmp_path / f"{index}.mp3") for index in range(3))
    first = _window(qtbot, factory)
    first.identification_controller._open_with(paths)
    first.identification_controller.start_research_workspace()
    first.identification_controller.job.pause()
    _finish(first, paths[0], termination="stopped")

    again = _window(qtbot, factory)
    again.tools_wiring.show_research_page()
    page = again.research_workspace
    assert page.steps.current == PAGE_CHECK
    assert page.run_line.title_label.text() == "Paused at 1 of 3"
    assert page.report.count(ResearchState.WAITING) == 2
    page.run_line.continue_button.click()
    assert held[-1]._paths == paths[1:]


def test_the_results_after_a_restart_count_the_whole_run(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, held: list[Any]
) -> None:
    """The card counted only what Continue found; the proposals from before the restart were in
    Review, but not in "Open N"."""

    paths = tuple(_track(factory, tmp_path / f"{index}.mp3") for index in range(4))
    first = _window(qtbot, factory)
    first.identification_controller._open_with(paths)
    first.identification_controller.start_research_workspace()
    first.identification_controller.job.pause()
    for path in paths[:2]:
        _propose(factory, path, _proposal(1, 0.9))
    _finish(first, *paths[:2], termination="stopped")

    again = _window(qtbot, factory)
    again.tools_wiring.show_research_page()
    page = again.research_workspace
    assert page.run_line.title_label.text() == "Paused at 2 of 4"
    assert page.card.title_label.text() == "2 proposals wait in Review"
    page.run_line.continue_button.click()
    # Paused once more: the first part's tracks stay in the run.
    _propose(factory, paths[2], _proposal(1, 0.9))
    again.identification_controller.job.pause()
    _finish(again, paths[2], termination="stopped")

    third = _window(qtbot, factory)
    third.tools_wiring.show_research_page()
    page = third.research_workspace
    page.run_line.continue_button.click()
    _finish(third, paths[3])
    assert page.card.title_label.text() == "3 proposals wait in Review"
    assert page.report.paths(ResearchState.READY) == paths[:3]
    assert len(page.report.tracks) == 4


def test_only_the_finished_tracks_are_read_while_research_runs(
    qtbot: Any,
    factory: SessionFactory,
    tmp_path: Path,
    held: list[Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths = tuple(_track(factory, tmp_path / f"{index}.mp3") for index in range(5))
    window = _window(qtbot, factory)
    controller, page = window.identification_controller, window.research_workspace
    controller._open_with(paths)
    window.tools_wiring.show_research_page()
    page.research_button.click()
    reads: list[Any] = []
    read_tracks, read_report = research_results.read_tracks, research_results.read_report

    def finished(factory: Any, tracks: Any, **options: Any) -> Any:
        reads.append(tracks)
        return read_tracks(factory, tracks, **options)

    def whole(factory: Any, tracks: Any, waiting: Any, **options: Any) -> Any:
        reads.append("whole")
        return read_report(factory, tracks, waiting, **options)

    monkeypatch.setattr(research_results, "read_tracks", finished)
    monkeypatch.setattr(research_results, "read_report", whole)
    _propose(factory, paths[0], _proposal(1, 0.9))
    controller._on_identification_progress(1, 5, str(paths[0]))
    window._flush_live_list_refreshes()
    window._flush_live_list_refreshes()
    assert reads == [paths[:1]]
    assert page.report.count(ResearchState.READY) == 1
    assert page.report.count(ResearchState.WAITING) == 4

    # Cancelled: the tracks it had not reached wait no longer.
    controller.job.cancel()
    _finish(window, paths[0], termination="stopped")
    assert reads[1:] == ["whole"]
    assert page.report.count(ResearchState.WAITING) == 0
    assert page.report.count(ResearchState.NEW) == 4


def test_deep_research_goes_on_with_the_tracks_it_has_not_tried(
    qtbot: Any,
    factory: SessionFactory,
    tmp_path: Path,
    held: list[Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lost = {"identification_state": "unresolved"}
    paths = tuple(_track(factory, tmp_path / f"{index}.mp3", **lost) for index in range(5))
    window = _window(qtbot, factory)
    window.identification_controller._open_with(paths)
    window.tools_wiring.show_research_page()
    page = window.research_workspace
    page.deep_button.click()
    assert held[-1]._paths == paths
    _finish(window, *paths)
    assert not page.deep_button.isEnabled()
    # Plain research on them again may find what deep research needs.
    page.research_button.click()
    _finish(window, *paths)
    assert page.deep_button.isEnabled()


def test_an_own_run_is_followed_while_the_server_s_is_paused(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, held: list[Any]
) -> None:
    """The page kept showing the paused run: Pause and Cancel acted on the wrong one."""

    paths = tuple(_track(factory, tmp_path / f"{index}.mp3") for index in range(4))
    window = _window(qtbot, factory)
    controller, page = window.identification_controller, window.research_workspace
    running = [True]
    job: WindowJob[Any] = WindowJob(
        "track_server_run",
        label="Identifying tracks",
        controls=ITEM_LOOP,
        busy=lambda: running[0],
        continue_ready=lambda: True,
        on_continue=lambda: True,
    )
    job.unit = "tracks"
    controller._open_with(paths[:2])
    window.tools_wiring.show_research_page()
    job.begin(2)
    controller._follow(job, "library.identify", paths[:2])
    job.advance(1, 2)
    job.pause()
    running[0] = False
    job.release()
    page.refresh_job()
    assert page.run_line.title_label.text() == "Paused at 1 of 2"

    # Review or the Assistant starts one in this window: the page shows the one that runs.
    controller.start_identification_paths(paths[2:], window._user_settings)
    page.refresh_job()
    assert controller.research_jobs()[0] is controller.job
    assert page.run_line.title_label.text() == "Researching 0 of 2 tracks"
    _finish(window, *paths[2:])

    # Started on the page: it is about this run now.
    controller._open_with(paths[2:])
    window.tools_wiring.show_research_page()
    controller.start_research_workspace()
    assert controller.research_jobs() == [controller.job]
    assert page.run_line.title_label.text() == "Researching 0 of 2 tracks"
    assert page.report.count(ResearchState.WAITING) == 2


def test_a_busy_server_is_said_on_the_page(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _track(factory, tmp_path / "a.mp3")
    window = _window(qtbot, factory)
    monkeypatch.setattr(MainWindow, "database_writer_state", property(lambda _window: "readonly"))
    monkeypatch.setattr(window.writer_lease_controller, "tool_server_holder", lambda: object())
    monkeypatch.setattr(window.writer_lease_controller, "tool_server_connected", lambda: True)
    busy: WindowJob[Any] = WindowJob("track_server_run", label="Track job", busy=lambda: True)
    started: list[Any] = []
    window.track_menu_controller._server_runs = SimpleNamespace(  # type: ignore[assignment]
        job=busy, start=lambda *run: started.append(run), shutdown=lambda: None
    )
    window.identification_controller._open_with((path,))
    window.tools_wiring.show_research_page()
    page = window.research_workspace
    page.research_button.click()
    assert started  # its own runs decide; they only say it in the window's status line
    assert "still busy" in page.outcome.message_label.text()
    assert not page.run_line.isVisibleTo(page)


def test_no_server_call_is_made_by_the_page_itself() -> None:
    """The page asks its controller; it never talks to the background server."""

    import beatneat.ui.research_page as module

    assert not any(value is DesktopServer for value in vars(module).values())
    assert InventoryRepository.__name__ not in vars(module)


def test_before_research_you_can_fingerprint_only_the_bare_tracks(qtbot: Any) -> None:
    page = Run(qtbot).page
    scope = _scope(11, without=2)
    page.set_scope(NEW, scope)
    seen: list[Any] = []
    page.fingerprint_requested.connect(seen.append)
    button = page.scope_fingerprint
    assert button.isVisible() and "2 tracks" in button.text()
    button.click()
    assert seen == [scope.without]


def test_cancel_question_holds_the_next_lookup(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from beatneat.ui.background_workers import ScanCancellationToken

    run = Run(qtbot)
    run.start(2, 8)
    token = run.job.cancellation = ScanCancellationToken()
    held = []

    def decline(*args: Any, **kwargs: Any) -> bool:
        held.append(token.is_pause_requested())
        return False

    monkeypatch.setattr("beatneat.ui.job_choices.confirm_cancel", decline)
    run.page.run_line.cancel_button.click()
    assert held == [True]
    assert not token.is_pause_requested()


def test_earlier_proposals_stay_separate_from_a_retry(qtbot: Any) -> None:
    page = Run(qtbot).page
    page.set_report(_REPORT)
    page.begin_run((_REPORT.tracks[0].path,))
    page.set_finished(1, 2.0)
    page.set_report(_REPORT)
    assert page.earlier_heading.isVisible()
    assert page.earlier_heading.text() == "From earlier runs"
    assert page.card.open_button.text() == "Open 1 in Review"
    assert page.earlier_card.open_button.text() == "Open 1 in Review"


def test_counting_shows_progress_and_can_be_cancelled(qtbot: Any) -> None:
    page = Run(qtbot).page
    page.set_scope(NEW, None)
    page.count_progress(1200)
    assert "1,200" in page.summary.headline_label.text()
    assert page.cancel_count.isVisible()
    with qtbot.waitSignal(page.count_cancelled):
        page.cancel_count.click()


def test_research_end_names_only_the_outcomes_that_happened() -> None:
    from beatneat.ui.identification_controller import research_outcome

    assert research_outcome(52, 0, 55, 0, 0) == "52 proposals, 55 not found"
    assert research_outcome(1, 2, 0, 1, 3) == "1 proposal, 2 already right, 1 left out, 3 failed"


def test_new_run_keeps_an_unrelated_earlier_review_link(qtbot: Any) -> None:
    page = Run(qtbot).page
    page.set_report(_REPORT)
    later = Path("Another song.mp3")
    page.begin_run((later,), subset=False)
    page.set_report(ResearchReport([ResearchTrack(later, ResearchState.READY)]))
    assert page.card.open_button.text() == "Open 1 in Review"
    assert page.earlier_heading.isVisible()
    assert page.earlier_card.open_button.text() == "Open 2 in Review"
