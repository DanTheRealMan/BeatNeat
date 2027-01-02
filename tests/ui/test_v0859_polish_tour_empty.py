"""0.8.59 polish (design audit follow-ups): the tour, the empty states, Activity's journal.

* The guided tour starts again from Home (Help keeps its link) and has stops for Review's
  filters rail and bulk bar; the bulk bar's stop shows an inert example.
* Kept, Your decisions, Inbox and Damaged files use the shared EmptyState, now with a title.
* Activity's "Always show the journal" opens each opened row's journal; it is interface state
  in the UI-state repository, read and written off the GUI thread in the desktop application.
* Activity offers each file of an Audio leveling or Format conversion run its tool's own Undo
  (``library.leveling.undo``, ``library.convert_formats.undo``) through Activity's Undo path
  and its one structured confirmation.
* Duplicates' Step through keys follow Review's (A, S, J, P, U; K with the K key setting).

Synthetic fixtures only.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton, QWidget

from beatneat.application.activity_feed import (
    CONVERSION_UNDO_OPERATION,
    LEVELING_UNDO_OPERATION,
    ActivityChunk,
    ActivityDetail,
    ActivityEntry,
    ActivityTrack,
    detail_document,
    format_conversion_undo_item,
    read_activity_detail,
)
from beatneat.db.activity_repository import JournalStep
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.format_conversion_repository import FORMAT_CONVERSION_SPEC
from beatneat.db.plex_repair_journal import NewJournalEvent, RepairJournal
from beatneat.db.ui_state_repository import (
    ACTIVITY_JOURNAL_KEY,
    ActivityJournalState,
    ActivityJournalStateRepository,
)
from beatneat.ui.activity_wiring import tool_undo_spec
from beatneat.ui.activity_workspace import (
    ALWAYS_SHOW_JOURNAL,
    ActivityCallbacks,
    ActivityRow,
    ActivityWorkspace,
    UndoState,
)
from beatneat.ui.design_system import EmptyState
from beatneat.ui.duplicate_step_keys import STEP_KEYS, step_sequences
from beatneat.ui.help_topics import TOPIC_KEYS
from beatneat.ui.intake_inbox import IntakeInboxView
from beatneat.ui.main_window import MainWindow
from beatneat.ui.review_kept_view import ReviewKeptView
from beatneat.ui.reviewer_decisions import STATUS_FILTERS, ReviewerDecisionsView
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.tour_steps import TOUR_STEPS

RUN = "a" * 32
LEVELED = "b" * 32
CONVERTED = "c" * 32
FAILED = "d" * 32


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


@pytest.fixture
def window(qtbot: Any, session_factory: SessionFactory) -> MainWindow:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.resize(1366, 768)
    window.show()
    qtbot.waitExposed(window)
    return window


def _callbacks(**overrides: Any) -> ActivityCallbacks:
    values: dict[str, Any] = {
        "refresh": lambda: None,
        "undo": lambda _entry: None,
        "revoke": lambda _entry: None,
        "resume_scan": lambda _entry: None,
        "load_detail": lambda _entry: None,
        "open_journal": lambda _tab: None,
        "settle_interrupted": lambda: None,
        "open_interrupted_in_review": lambda: None,
    }
    values.update(overrides)
    return ActivityCallbacks(**values)


# -- 1. The tour ----------------------------------------------------------------------------


def test_home_takes_the_tour_again_and_offers_to_resume(qtbot: Any, window: MainWindow) -> None:
    tour = window.guidance.tour
    button = window.home_workspace.findChild(QPushButton, "homeTourButton")
    assert button is not None and button.text() == "Take the tour"
    assert button.property("kind") == "quiet"

    button.click()
    assert tour.running and tour.current_step is not None
    assert tour.current_step.key == "navigation"
    assert tour.total <= 7
    tour.next()
    stopped_at = tour.current_step
    assert stopped_at is not None and stopped_at.key == "library-counts"
    tour.skip()

    # A stopped tour: Home offers to resume, as Help's Take the tour again does.
    window.navigation_controller.open_workspace_page(window.home_workspace)
    button.click()
    assert tour.offer_visible and not tour.running
    tour.offer.findChild(QPushButton, "tourResumeButton").click()
    assert tour.current_step == stopped_at
    assert tour.total <= 7
    tour.skip()


def test_the_new_review_stops_keep_two_sentences() -> None:
    stops = {step.key: step for step in TOUR_STEPS}
    assert stops["review-filters"].target == "reviewFiltersRail"
    assert stops["review-bulk"].target == "reviewBulkBar"
    assert stops["review-bulk"].sample == "review-bulk-bar"
    keys = [step.key for step in TOUR_STEPS]
    assert keys.index("review-why") < keys.index("review-filters") < keys.index("review-bulk")
    assert keys.index("review-bulk") < keys.index("review-apply-bar")
    for key in ("review-filters", "review-bulk", "review-decide"):
        sentences = [part for part in stops[key].body.split(". ") if part.strip()]
        assert len(sentences) <= 2, key


def test_the_bulk_bar_stop_shows_an_inert_example(qtbot: Any, window: MainWindow) -> None:
    tour = window.guidance.tour
    bar = window.review_page.review_bulk_bar
    pressed: list[str] = []
    for name in ("approve_requested", "keep_requested", "skip_requested", "album_requested"):
        getattr(bar, name).connect(lambda _name=name: pressed.append(_name))
    assert bar.isHidden() and not bar.sample

    assert tour.start("review-bulk")
    try:
        assert window.workspace_stack.currentWidget() is window.review_workspace
        assert bar.isVisible() and bar.sample
        # "Example: 3 selected", or "Example" alone where the list is narrow; always shown.
        assert bar.count_label.text().startswith("Example") and bar.count_label.isVisible()
        # Album mode's button is left out of the example (room for the word Example).
        assert bar.album_button.isHidden()
        buttons = (bar.approve_button, bar.keep_button, bar.skip_button, bar.clear_button)
        assert all(not button.isEnabled() for button in buttons)
        for button in buttons:
            button.click()
        assert pressed == []
        assert tour.ring.geometry().contains(bar.mapTo(window, bar.rect().center()))

        tour.next()
        assert tour.current_step is not None and tour.current_step.key == "review-apply-bar"
        assert not bar.sample and bar.isHidden()
        assert all(button.isEnabled() for button in buttons)
    finally:
        tour.skip()


# -- 2. Empty states -------------------------------------------------------------------------


def test_the_empty_state_shows_a_title_above_its_sentence(qtbot: Any) -> None:
    state = EmptyState()
    qtbot.addWidget(state)

    state.set_message("Nothing here yet.")
    assert state.title.isHidden() and state.heading() == ""
    assert state.accessibleName() == "Nothing here yet."

    state.set_message("One sentence.", "Do it", title="A title")
    assert not state.title.isHidden() and state.heading() == "A title"
    assert state.accessibleName() == "A title. One sentence."
    assert not state.action.isHidden() and state.action.property("kind") == "quiet"


def test_kept_says_nothing_is_kept_once_read(qtbot: Any, session_factory: SessionFactory) -> None:
    view = ReviewKeptView(session_factory)
    qtbot.addWidget(view)
    view.show()
    # Before the read: no empty state (a list still loading says nothing).
    assert not view.empty_state.showing()

    view.load()

    assert view.empty_state.showing()
    assert view.empty_state.state.heading() == "Nothing kept as is yet"
    assert "nothing is written" in view.empty_state.state.message()
    assert view.status_label.text() == ""


class _Decisions:
    def __init__(self) -> None:
        self.asked: list[dict[str, Any]] = []

    def list_reviewer_decisions(self, **arguments: Any) -> dict[str, Any]:
        self.asked.append(arguments)
        return {"items": [], "total": 0}


def test_your_decisions_says_why_it_is_empty(qtbot: Any) -> None:
    service = _Decisions()
    view = ReviewerDecisionsView(lambda: service)
    qtbot.addWidget(view)
    view.show()
    assert not view.empty_state.showing()

    view.load()
    qtbot.waitUntil(lambda: view.loaded and not view.busy)

    state = view.empty_state.state
    assert view.empty_state.showing() and state.heading() == "No open decisions"
    assert "Record Decision" in state.message()
    assert state.action.text() == "Show every decision" and not state.action.isHidden()
    assert view.details.toPlainText() == ""

    state.action.click()
    assert view.status_combo.currentIndex() == len(STATUS_FILTERS) - 1
    qtbot.waitUntil(lambda: not view.busy and view.empty_state.showing())
    assert state.heading() == "No decisions recorded yet" and state.action.isHidden()

    view.kind_combo.setCurrentIndex(1)
    qtbot.waitUntil(lambda: not view.busy and view.empty_state.showing())
    assert state.heading() == "No decisions match these filters"
    assert state.action.text() == "Show every decision"


def test_the_inbox_offers_to_choose_intake_folders(qtbot: Any) -> None:
    opened: list[str] = []
    view = IntakeInboxView(
        lambda _limit, offset: {"items": [], "total": 0, "offset": offset},
        open_settings=lambda: opened.append("settings"),
    )
    qtbot.addWidget(view)
    view.show()
    assert not view.empty_state.showing()

    view.reload()
    qtbot.waitUntil(view.empty_state.showing)

    state = view.empty_state.state
    assert state.heading() == "No intake results yet"
    assert "Choose intake folders in Settings" in state.message()
    assert "server" in state.message()
    assert "Refresh" in state.message()
    assert state.action.text() == "Choose intake folders"
    state.action.click()
    assert opened == ["settings"]
    assert view.status.text() == ""


def test_the_inbox_action_opens_the_intake_folders_setting(
    qtbot: Any, window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[tuple[str, str]] = []
    monkeypatch.setattr(
        window, "_open_documented_setting", lambda tab, name: opened.append((tab, name))
    )
    inbox = window.review_page.intake_inbox
    for button in (inbox.manage, inbox.first):  # the empty Inbox's own button, since 0.9.13
        opened.clear()
        button.click()
        assert opened == [("library", "intakeFoldersEdit")]


def test_damaged_files_waits_for_its_read(qtbot: Any) -> None:
    from beatneat.ui.damaged_sources_panel import DamagedSourcesPanel

    panel = DamagedSourcesPanel()
    qtbot.addWidget(panel)
    panel.show()
    assert not panel.empty_state.showing() and not panel.detail.isHidden()
    panel.set_rows([])
    assert panel.empty_state.showing() and panel.detail.isHidden()


# -- 3. Activity: the journal's sticky "always show" ----------------------------------------


def test_the_journal_choice_round_trips_and_reads_malformed_as_off(
    session_factory: SessionFactory,
) -> None:
    with session_factory() as session:
        assert ActivityJournalStateRepository(session).load() == ActivityJournalState()
    with session_factory.begin() as session:
        ActivityJournalStateRepository(session).save(ActivityJournalState(always_show=True))
    with session_factory() as session:
        assert ActivityJournalStateRepository(session).load().always_show is True
    from sqlalchemy import text

    with session_factory.begin() as session:
        session.execute(
            text("UPDATE app_settings SET value = :value WHERE key = :key"),
            {"value": '{"always_show": "yes"}', "key": ACTIVITY_JOURNAL_KEY},
        )
    with session_factory() as session:
        assert ActivityJournalStateRepository(session).load() == ActivityJournalState()


def _journal_entry() -> ActivityEntry:
    now = datetime.now(UTC)
    return ActivityEntry(
        key="file:" + "e" * 32,
        kind="write",
        filters=("file_changes",),
        title="Wrote 1 track",
        detail="From Review · backups verified",
        at=now,
        first_at=now,
        journal="file",
        operation_ids=("e" * 32,),
        writes_files=True,
    )


def _detail(entry: ActivityEntry) -> ActivityDetail:
    now = datetime.now(UTC)
    return ActivityDetail(
        entry.key,
        (ActivityTrack("Afterglow", "tags written"),),
        tuple(
            JournalStep("file", "e" * 32, index, event, now)
            for index, event in enumerate(("INTENT_RECORDED", "PREPARED", "COMMITTED"), 1)
        ),
    )


def test_always_show_the_journal_opens_each_opened_rows_journal(qtbot: Any) -> None:
    entry = _journal_entry()
    workspace = ActivityWorkspace(QWidget(), _callbacks())
    qtbot.addWidget(workspace)
    workspace.show()
    workspace.set_feed((entry,), datetime.now(UTC))
    workspace.set_detail(entry.key, _detail(entry))
    box = workspace.always_show_journal_checkbox
    assert box.text() == ALWAYS_SHOW_JOURNAL and not box.isChecked()
    row = workspace.row(entry.key)
    assert row is not None

    # Off: depth one click away.
    row.set_expanded(True)
    assert not row.journal_button.isChecked() and row.steps_box.isHidden()
    row.set_expanded(False)

    # On: an open row shows its journal at once, and so does every row opened later.
    switched: list[bool] = []
    workspace.always_show_journal_changed.connect(switched.append)
    row.set_expanded(True)
    box.setChecked(True)
    assert switched == [True]
    assert row.journal_button.isChecked() and row.steps_box.isVisibleTo(row)
    workspace.set_feed((entry,), datetime.now(UTC))
    again = workspace.row(entry.key)
    assert again is not None and again is not row
    assert again.expanded and again.journal_button.isChecked()

    # Off again: the open fold stays (as Review's evidence); the next opened row stays shut.
    box.setChecked(False)
    assert again.journal_button.isChecked()
    again.set_expanded(False)
    again.journal_button.setChecked(False)
    again.set_expanded(True)
    assert not again.journal_button.isChecked()

    # The remembered choice is reflected without being saved again.
    workspace.set_always_show_journal(True)
    assert box.isChecked() and switched == [True, False]


def test_the_choice_is_remembered_as_interface_state(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    first = MainWindow(session_factory)
    qtbot.addWidget(first)
    first.activity_workspace.always_show_journal_checkbox.setChecked(True)
    with session_factory() as session:
        assert ActivityJournalStateRepository(session).load().always_show is True
    first.close()

    second = MainWindow(session_factory)
    qtbot.addWidget(second)
    assert second.activity_workspace.always_show_journal
    # Not a setting: settings and profiles never carry it.
    assert "activity_always_show_journal" not in second._user_settings.model_dump()
    second.close()


def test_the_desktop_reads_and_writes_the_choice_off_the_gui_thread(
    qtbot: Any, session_factory: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    with session_factory.begin() as session:
        ActivityJournalStateRepository(session).save(ActivityJournalState(always_show=True))
    threads: list[str] = []
    load, save = ActivityJournalStateRepository.load, ActivityJournalStateRepository.save

    def recording_load(self: ActivityJournalStateRepository) -> ActivityJournalState:
        threads.append(
            "load-main" if threading.current_thread() is threading.main_thread() else "load"
        )
        return load(self)

    def recording_save(self: ActivityJournalStateRepository, state: ActivityJournalState) -> None:
        threads.append(
            "save-main" if threading.current_thread() is threading.main_thread() else "save"
        )
        save(self, state)

    monkeypatch.setattr(ActivityJournalStateRepository, "load", recording_load)
    monkeypatch.setattr(ActivityJournalStateRepository, "save", recording_save)
    # The desktop application defers its reads off the GUI thread.
    window = MainWindow(session_factory, defer_startup_work=True)
    qtbot.addWidget(window)
    workspace = window.activity_workspace
    qtbot.waitUntil(lambda: workspace.always_show_journal, timeout=10_000)
    assert threads == ["load"]

    workspace.always_show_journal_checkbox.setChecked(False)
    qtbot.waitUntil(lambda: "save" in threads, timeout=10_000)
    controller = window.activity_controller
    qtbot.waitUntil(lambda: not controller._journal_runner.busy, timeout=10_000)
    assert threads == ["load", "save"]
    with session_factory() as session:
        assert load(ActivityJournalStateRepository(session)).always_show is False
    window.close()


# -- Activity: one file's Undo in a leveling or conversion run ------------------------------


def _item(**values: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "entry_id": LEVELED,
        "scope": "C:\\Music\\Album\\01 Song.flac",
        "state": "COMMITTED",
        "started": {"write_kind": "audio_leveling", "target": "C:\\Music\\Album\\01 Song.flac"},
        "outcome": {},
    }
    base.update(values)
    return SimpleNamespace(**base)


def test_a_files_undo_follows_its_tools_undo_conditions() -> None:
    leveled = format_conversion_undo_item(_item())
    assert leveled == ActivityChunk(LEVELED, 1, LEVELING_UNDO_OPERATION, title="01 Song.flac")
    converted = format_conversion_undo_item(
        _item(entry_id=CONVERTED, started={"target": "C:\\Music\\Album\\01 Song.mp3"})
    )
    assert converted is not None and converted.undo_operation == CONVERSION_UNDO_OPERATION
    # A write or an Undo that stopped may be tried again (0.9.9: the write too); an undone file is
    # listed as undone.
    for state in ("UNDO_FAILED", "RECOVERY_REQUIRED"):
        assert format_conversion_undo_item(_item(state=state)) is not None
    undone = format_conversion_undo_item(_item(state="UNDONE"))
    assert undone is not None and undone.undone
    # Not offered: a stopped or running write, an album write waiting for its recovery, and a
    # write of a leveling album the app stopped in the middle of.
    for state in ("FAILED", "STARTED", "STAGED", "UNDO_STARTED"):
        assert format_conversion_undo_item(_item(state=state)) is None, state
    assert (
        format_conversion_undo_item(_item(outcome={"leveling_album_compensation": {"x": 1}}))
        is None
    )
    assert format_conversion_undo_item(_item(), held=frozenset({LEVELED})) is None
    assert format_conversion_undo_item(_item(started={"write_kind": "audio_leveling"})) is None


def _seed_run(session_factory: SessionFactory) -> None:
    journal = RepairJournal(session_factory, FORMAT_CONVERSION_SPEC)
    song = "C:\\Music\\Album\\01 Song.flac"
    other = "C:\\Music\\Album\\02 Other.flac"
    leveling = {"write_kind": "audio_leveling", "target": song}
    for entry_id, scope, details, events in (
        (LEVELED, song, leveling, ("STARTED", "STAGED", "COMMITTED")),
        (FAILED, other, {"write_kind": "audio_leveling", "target": other}, ("STARTED", "FAILED")),
    ):
        for event in events:
            journal.append(
                NewJournalEvent(
                    entry_id,
                    event,
                    RUN,
                    scope,
                    "Audio leveling stopped. The file was unreadable."
                    if event == "FAILED"
                    else f"Leveling {event.lower()}.",
                    details if event == "STARTED" else {"size": 1},
                )
            )


def _run_entry() -> ActivityEntry:
    now = datetime.now(UTC)
    return ActivityEntry(
        key=f"format_conversion:{RUN}",
        kind="tool",
        filters=("tools", "file_changes"),
        title="Leveled 1 track",
        detail="Album · by Audio leveling",
        at=now,
        first_at=now,
        journal="format_conversion",
        operation_ids=(FAILED, LEVELED),
        count=1,
        writes_files=True,
        source="audio_leveling",
    )


def test_a_leveling_runs_detail_lists_each_files_undo(session_factory: SessionFactory) -> None:
    _seed_run(session_factory)

    detail = read_activity_detail(session_factory, _run_entry())

    assert detail.undo_items == (
        ActivityChunk(LEVELED, 1, LEVELING_UNDO_OPERATION, title="01 Song.flac"),
    )
    # The file without an Undo says what happened to it.
    assert [(track.title, track.detail) for track in detail.tracks] == [
        ("02 Other.flac", "Audio leveling stopped")
    ]
    document = detail_document(detail)
    assert document["undo_items"] == [
        {
            "operation_id": LEVELED,
            "title": "01 Song.flac",
            "undo_operation": LEVELING_UNDO_OPERATION,
            "undone": False,
        }
    ]
    # Unknown ids (or an older database without the journal): no files, no error.
    now = datetime.now(UTC)
    stray = ActivityEntry(
        key="format_conversion:x",
        kind="tool",
        filters=("tools",),
        title="Leveled",
        detail="",
        at=now,
        first_at=now,
        journal="format_conversion",
        operation_ids=("not-an-id",),
    )
    assert read_activity_detail(session_factory, stray).undo_items == ()


def test_a_files_undo_button_is_amber_and_routes_to_the_chunk_undo(qtbot: Any) -> None:
    chosen: list[tuple[str, ActivityChunk]] = []
    loaded: list[str] = []
    entry = _run_entry()
    row = ActivityRow(
        entry,
        _callbacks(
            undo_chunk=lambda item, chunk: chosen.append((item.key, chunk)),
            load_detail=lambda item: loaded.append(item.key),
        ),
        UndoState(lambda _entry: False),
    )
    qtbot.addWidget(row)
    row.show()
    row.set_expanded(True)
    # A leveling or conversion run reads its details when it is first opened.
    assert loaded == [entry.key]
    item = ActivityChunk(LEVELED, 1, LEVELING_UNDO_OPERATION, title="01 Song.flac")
    done = ActivityChunk(CONVERTED, 1, CONVERSION_UNDO_OPERATION, undone=True, title="03.mp3")
    row.set_detail(ActivityDetail(entry.key, (), (), undo_items=(item, done)))

    buttons = [
        button
        for button in row.findChildren(QPushButton)
        if button.objectName() == "activityUndoItemButton"
    ]
    assert [button.text() for button in buttons] == ["Undo this track…"]
    assert buttons[0].property("kind") == "write"
    buttons[0].click()
    assert chosen == [(entry.key, item)]
    # The journal fold stays for journals with steps only.
    assert row.journal_button.isHidden()


class _UndoService:
    def __init__(self, state: str) -> None:
        self.state = state
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((operation, dict(arguments)))
        return {
            "id": arguments["operation_id"],
            "state": self.state,
            "message": "Undo could not finish. The converted file changed before Undo.",
        }


@pytest.mark.parametrize("state", ["UNDONE", "UNDO_FAILED"])
def test_one_files_undo_asks_once_and_runs_the_tools_own_undo(
    qtbot: Any, window: MainWindow, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    controller = window.activity_controller
    service = _UndoService(state)
    monkeypatch.setattr(window, "_create_ui_automation_service", lambda: service)
    questions: list[str] = []

    def answer_yes(*args: Any, **_kwargs: Any) -> QMessageBox.StandardButton:
        questions.append(str(args[1]))
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", answer_yes)
    warnings: list[str] = []
    monkeypatch.setattr(
        window, "_show_operation_warning", lambda title, _text: warnings.append(title)
    )
    announced: list[str] = []
    monkeypatch.setattr(window.shell, "announce", lambda title, *_a, **_k: announced.append(title))
    item = ActivityChunk(LEVELED, 1, LEVELING_UNDO_OPERATION, title="01 Song.flac")

    controller.undo_chunk(_run_entry(), item)

    assert questions == ["Undo: Leveled 1 track · 01 Song.flac"]
    qtbot.waitUntil(lambda: not controller.busy)
    assert service.calls == [(LEVELING_UNDO_OPERATION, {"operation_id": LEVELED})]
    if state == "UNDONE":
        assert announced == ["Undone: Leveled 1 track · 01 Song.flac"] and warnings == []
    else:
        assert warnings == ["Undo did not finish"] and announced == []
    # An undone file is never undone again from a stale detail.
    service.calls.clear()
    controller.undo_chunk(
        _run_entry(), ActivityChunk(LEVELED, 1, LEVELING_UNDO_OPERATION, undone=True)
    )
    assert service.calls == []


def test_one_files_undo_confirmation_says_what_comes_back() -> None:
    now = datetime.now(UTC)
    for source, label in (
        ("audio_leveling", "Undo leveling"),
        ("format_conversion", "Undo the conversion"),
    ):
        entry = ActivityEntry(
            key="format_conversion:x",
            kind="tool",
            filters=("tools",),
            title="Run · 01 Song.flac",
            detail="One file of this run: 01 Song.flac",
            at=now,
            first_at=now,
            count=1,
            source=source,
            tracks=(ActivityTrack("01 Song.flac", "its original"),),
        )
        spec = tool_undo_spec(entry)
        assert spec.button_label == label and spec.kind == "write"
        assert "recovery folder" in spec.summary


# -- 4. Duplicates' Step through keys -------------------------------------------------------


def test_step_through_uses_reviews_keys_for_the_same_actions() -> None:
    pairs = dict(step_sequences())
    assert pairs["A"] == pairs["Return"] == pairs["Enter"] == "keep"
    assert pairs["S"] == "skip"
    assert pairs["J"] == "next" and pairs["P"] == "previous"
    assert pairs["U"] == pairs["Ctrl+Z"] == "undo"
    assert pairs["K"] == "k_key"
    assert pairs["1"] == "1" and pairs["9"] == "9"
    # Help's Duplicates topic lists them. 0.9.10: some keys do the like in Look-alikes, too.
    listed = {(spec.keys, spec.action) for spec in TOPIC_KEYS["duplicates"]}
    assert {(key.keys, key.action) for key in STEP_KEYS} <= listed
    hints = {key.keys: key.action for key in STEP_KEYS}
    assert "next group" in hints[("J",)] and "previous group" in hints[("P",)]
    # The K key setting's informational says Step through follows it.
    assert "Step through" in SETTING_DETAILS["review_k_key"].interactions


def test_activity_detail_needs_no_gui_thread_journal_read(qtbot: Any) -> None:
    """The row asks the window for its details; it never reads the database itself."""

    called: list[str] = []
    entry = _run_entry()
    row = ActivityRow(
        entry,
        _callbacks(load_detail=lambda item: called.append(item.key)),
        UndoState(lambda _e: False),
    )
    qtbot.addWidget(row)
    row.set_expanded(True)
    row.forget_detail()
    assert called == [entry.key, entry.key]
    QApplication.processEvents()
