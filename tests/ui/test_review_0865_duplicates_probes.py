"""Review probes for the 0.8.65 Duplicates redesign (codex/v08x-0865-duplicates-redesign at
abc44d9c0).

Each test states what the part must guarantee and fails on that head. Synthetic data only: temporary
databases, invented names, the fake comparison service of the released Duplicates tests.
"""

from __future__ import annotations

import dataclasses
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication, QPoint, Qt
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QProgressBar, QTableView
from sqlalchemy import event
from tests.ui.lazy_pages import build_page
from tests.ui.test_v08xl_duplicates_refresh import _groups_with_local_files, _member, _settle
from tests.ui.test_v0864_duplicates_panes import SONGS, SavedComparison, _two_copies

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.writer_lease import WriterLease
from beatneat.ui.appearance import apply_appearance
from beatneat.ui.desktop_writer import DESKTOP_WRITER_KIND, DesktopWriter
from beatneat.ui.duplicate_ranking_view import DuplicateRankingView
from beatneat.ui.duplicates_controller import PLANNING_NOTE
from beatneat.ui.duplicates_presenter import group_view
from beatneat.ui.duplicates_workspace import CopyCard
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.gui_thread_priority import track_gui_activity
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace

_WAIT_MS = 15_000


def _open_duplicates(window: MainWindow, qtbot: Any, groups: list[dict[str, Any]]) -> Any:
    """Show the Duplicates page of ``window`` on a saved synthetic comparison of ``groups``."""

    build_page(window, Workspace.DUPLICATES)
    service = SavedComparison(groups)
    controller = window.duplicates_controller
    controller._hooks = dataclasses.replace(
        controller._hooks, service_factory=lambda: service, persistent_compare=True
    )
    window.resize(1366, 768)
    window.show()
    qtbot.waitExposed(window)
    window.navigation.setCurrentRow(Workspace.DUPLICATES)
    workspace = window.duplicates_workspace
    _settle(qtbot, lambda: workspace.group_model.rowCount() == len(groups), _WAIT_MS)
    _settle(
        qtbot,
        lambda: (
            any(name == "preview" for name, _options in service.calls)
            and not controller.busy()
            and workspace.comparison.note_label.text() != PLANNING_NOTE
        ),
        _WAIT_MS,
    )
    return service


def _songs() -> list[dict[str, Any]]:
    return [_two_copies(index, title) for index, title in enumerate(SONGS)]


# -- The server writes, the desktop is read-only -------------------------------------------------


@pytest.fixture
def read_only_window(qtbot: Any, tmp_path: Path) -> Iterator[tuple[MainWindow, list[str]]]:
    """A window whose database writer lease another live process holds,
    and the write statements its own engine is asked to run."""

    database = tmp_path / "inventory.sqlite3"
    server_engine = create_database(database)
    desktop_engine = create_database(database)
    server = WriterLease(server_engine, kind="automation API server", heartbeat_seconds=3600)
    lease = WriterLease(
        desktop_engine,
        kind=DESKTOP_WRITER_KIND,
        acquire_in_background=False,
        heartbeat_seconds=3600,
    )
    attempted: list[str] = []

    def record(_connection: object, _cursor: object, statement: str, *_rest: object) -> None:
        verb = statement.lstrip()[:8].upper()
        if verb.startswith(("INSERT", "UPDATE", "DELETE", "REPLACE")) and (
            "writer_leases" not in statement
        ):
            attempted.append(statement.split("\n", 1)[0][:120])

    def no_recovery() -> int:
        raise AssertionError("a read-only desktop must not recover")

    assert server.start()
    writer = DesktopWriter(lease, recover=no_recovery)
    assert writer.start() is False
    event.listen(desktop_engine, "before_cursor_execute", record, insert=True)
    window = MainWindow(
        create_session_factory(desktop_engine),
        user_settings=UserSettings(backup_directory=str(tmp_path / "recovery")),
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    window.attach_database_writer(writer)
    try:
        yield window, attempted
    finally:
        window.close()
        QCoreApplication.processEvents()
        event.remove(desktop_engine, "before_cursor_execute", record)
        lease.stop()
        server.stop()
        server_engine.dispose()
        desktop_engine.dispose()


def test_dragging_a_divider_in_a_read_only_window_attempts_no_write_and_raises_nothing(
    read_only_window: tuple[MainWindow, list[str]],
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dragging the divider between the groups and the copies starts a 180 ms timer whose slot
    writes the layout on the window's thread. In a read-only window the writer lease refuses the
    write with ``WriterLeaseUnavailableError``, which is not an ``SQLAlchemyError``, so it leaves
    the slot: the window shows "Change refused" for a divider drag, and the position is lost.
    A fix must guarantee: no write is attempted from the window's thread, nothing is raised, and
    the position is kept for when the window can write (or the person is told it is not kept)."""

    window, attempted = read_only_window
    _open_duplicates(window, qtbot, _songs())
    workspace = window.duplicates_workspace
    assert window.windowTitle().endswith("Read-only")
    from beatneat.ui import list_layout_store, table_widgets
    from beatneat.ui.table_widgets import table_column_ids

    monkeypatch.setattr(table_widgets, "gui_tracked", lambda: True)
    thread_ids: list[int] = []
    write = list_layout_store._write_layouts

    def record_thread(path: Path, records: dict[str, object]) -> None:
        thread_ids.append(threading.get_ident())
        write(path, records)

    monkeypatch.setattr(list_layout_store, "_write_layouts", record_thread)
    replace = Path.replace
    replace_held = threading.Event()

    def replace_after_reader(source: Path, target: Path | str) -> Path:
        target = Path(target)
        if target.name == "list-layouts.json" and target.exists() and not replace_held.is_set():
            replace_held.set()
            raise PermissionError("This synthetic reader still has the layout file open.")
        return replace(source, target)

    # Exercise a brief conflict with a second reader deterministically on every platform.
    monkeypatch.setattr(Path, "replace", replace_after_reader)
    attempted.clear()
    splitter = workspace.group_splitter
    with qtbot.captureExceptions() as raised:
        splitter.moveSplitter(splitter.sizes()[0] - 40, 1)
        sizes = tuple(splitter.sizes())
        qtbot.wait(400)  # the page's own 180 ms save timer
    workspace._set_group_column_visible(3, True)
    workspace.group_preferences.set_page_size(50)
    workspace.flush_layout_preferences()

    def preferences_are_on_disk() -> bool:
        store = list_layout_store.LocalLayoutStore(tmp_path / "list-layouts.json")
        factory = workspace._session_factory
        layout = store.duplicates_view(factory, column_count=workspace.group_model.columnCount())
        table = store.list_layout(
            factory, "duplicate-compare-book", table_column_ids(workspace.group_sort)
        )
        return (
            layout.vertical == sizes
            and layout.hidden_columns is not None
            and 3 not in layout.hidden_columns
            and table is not None
            and table.page_size == 50
        )

    qtbot.waitUntil(preferences_are_on_disk, timeout=_WAIT_MS)
    assert [str(error[1]) for error in raised] == []
    assert attempted == []
    assert thread_ids and threading.get_ident() not in thread_ids
    assert replace_held.is_set()


def test_closing_a_read_only_window_right_after_a_divider_drag_still_shuts_duplicates_down(
    read_only_window: tuple[MainWindow, list[str]], qtbot: Any
) -> None:
    """The controller's shutdown first flushes the layout. With a divider's save still pending in
    a read-only window the flush raises, so the rest of the shutdown never runs: the comparison is
    not asked to pause, the timers are not stopped, and the window's own close sequence stops at
    this controller. A fix must guarantee: shutdown always completes."""

    window, _attempted = read_only_window
    _open_duplicates(window, qtbot, _songs())
    controller = window.duplicates_controller
    splitter = window.duplicates_workspace.group_splitter
    splitter.moveSplitter(splitter.sizes()[0] - 40, 1)
    raised: list[BaseException] = []
    try:
        controller.shutdown()
    except Exception as error:
        raised.append(error)
    assert raised == []
    assert controller._pause.is_set()


# -- The window's thread ---------------------------------------------------------------------------


def test_remembering_a_divider_never_waits_on_the_windows_thread_for_another_writer(
    qtbot: Any, tmp_path: Path
) -> None:
    """0.8.36 moved every table layout save off the window's thread, because the commit waited
    there for the background work's writers (3.4 s at 300,000 tracks). The Duplicates dividers and
    the Columns menu save with their own synchronous write on the window's thread again. Here
    another connection holds the database's write lock for 1.5 s (as a scan or a comparison's
    checkpoint does); the window must stay responsive meanwhile, as it does for the lists' own
    layouts once the desktop tracks its event loop."""

    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    other = create_database(database)
    window = MainWindow(
        create_session_factory(engine),
        user_settings=UserSettings(backup_directory=str(tmp_path / "recovery")),
    )
    qtbot.addWidget(window)
    _open_duplicates(window, qtbot, _songs())
    application = QCoreApplication.instance()
    assert application is not None
    stop_tracking = track_gui_activity(application)  # as the desktop application runs
    splitter = window.duplicates_workspace.group_splitter

    def seconds_the_window_takes_for_400_ms(*, drag: bool) -> float:
        """Another connection holds the write lock for 1.5 s; the window runs its events."""

        locked, let_go = threading.Event(), threading.Event()

        def hold_the_write_lock() -> None:
            with other.connect() as holder:
                holder.exec_driver_sql("BEGIN IMMEDIATE")
                locked.set()
                let_go.wait(1.5)
                holder.rollback()

        writer = threading.Thread(target=hold_the_write_lock, name="synthetic-writer")
        writer.start()
        try:
            assert locked.wait(10)
            if drag:
                splitter.moveSplitter(splitter.sizes()[0] - 40, 1)
            started = time.monotonic()
            qtbot.wait(400)  # the page's own 180 ms save timer fires in here
            return time.monotonic() - started
        finally:
            let_go.set()
            writer.join(10)

    try:
        # The control: with nothing to remember, the held lock does not slow the window.
        assert seconds_the_window_takes_for_400_ms(drag=False) < 1.0
        waited = seconds_the_window_takes_for_400_ms(drag=True)
        assert waited < 1.0, f"the window's thread stood still for {waited:.1f} s"
    finally:
        stop_tracking()
        window.close()
        QCoreApplication.processEvents()
        other.dispose()
        engine.dispose()


# -- Does the card tell the truth? -----------------------------------------------------------------

KEPT = "C:/Music/Juniper Vale/Northern Lines/01 - Coldwater.mp3"
OTHER = "C:/Music/Juniper Vale/Northern Lines (second rip)/01 - Coldwater.mp3"


def _ranked_pair(step: str, label: str, values: tuple[str, str], **facts: Any) -> dict[str, Any]:
    """Two copies that tie on bit rate; ``step`` (one of the ranking's own step ids) decides."""

    return {
        **_two_copies(1, "Coldwater"),
        "members": [
            _member(
                KEPT,
                kept=True,
                title="Coldwater",
                bitrate_kbps=320,
                decided_by=step,
                deciding_stage=step,
                **facts.get("kept", {}),
            ),
            _member(
                OTHER,
                kept=False,
                title="Coldwater",
                bitrate_kbps=320,
                successor_path=KEPT,
                **facts.get("other", {}),
            ),
        ],
        "kept_path": KEPT,
        "remove_paths": [OTHER],
        "ranking": {
            "rules": ("Keep the best copy.",),
            "rounds": [
                {
                    "paths": [KEPT, OTHER],
                    "kept": KEPT,
                    "steps": [
                        {
                            "id": "bitrate",
                            "label": "Bit rate",
                            "state": "tie",
                            "values": ["320 kbps", "320 kbps"],
                        },
                        {"id": step, "label": label, "state": "decides", "values": list(values)},
                    ],
                }
            ],
        },
    }


_DECODED = {
    "kept": {
        "format": "flac",
        "lossless": True,
        "quality": {"profile": {"decoded": {"cutoff_hz": 21_000, "decode_errors": 0}}},
    },
    "other": {
        "format": "flac",
        "lossless": True,
        "quality": {"profile": {"decoded": {"cutoff_hz": 16_000, "decode_errors": 0}}},
    },
}


@pytest.mark.parametrize(
    ("step", "label", "values", "facts"),
    [
        ("remaster", "Remaster", ("Yes", "No"), {}),
        ("fingerprint", "Fingerprint closest to the others", ("0.01", "0.07"), {}),
        ("drm", "Not copy-protected", ("No protection", "Protected"), {}),
        ("integrity", "Plays cleanly", ("Plays cleanly", "Damaged"), {}),
        ("authenticity", "Real quality, not a transcode", ("No signs", "Transcoded"), _DECODED),
    ],
)
def test_decides_never_marks_a_fact_that_reads_the_same_on_both_copies(
    step: str, label: str, values: tuple[str, str], facts: dict[str, Any]
) -> None:
    """The card's "Decides" chip is placed by a table in the page (``_DECIDING_FIELDS``) that
    sends every step it does not list to the format line, and the audit's verdict on a file's
    integrity to "Decoded audio". So when a remaster, the fingerprint, copy protection or a
    transcode decides, the chip sits on a format line that is the same on both copies; when
    "Plays cleanly" decides it sits on "Not measured". The ladder beside it names the right
    step. A fix must guarantee: the chip marks the fact that decided, or no fact at all (the
    card then says in words what decided)."""

    view = group_view(_ranked_pair(step, label, values, **facts), format_duration=str)
    keeper, removed = view.copies
    assert keeper.keep and not removed.keep
    shown = {
        "Quality": lambda copy: copy.format_line,
        "Length": lambda copy: copy.length,
        "Tags": lambda copy: copy.tags,
        "Decoded audio": lambda copy: copy.decoded,
        "Folder": lambda copy: copy.heading,
        "File": lambda copy: copy.file,
    }
    marked = keeper.deciding_field
    if marked:
        assert shown[marked](keeper) != shown[marked](removed), (
            f"{label} decided, but the chip marks {marked}: {shown[marked](keeper)!r} on both"
        )
    else:
        assert keeper.deciding_fact


def test_a_lossy_copy_never_fills_the_quality_bar_like_a_lossless_one(qtbot: Any) -> None:
    """Cards draw one shared scale: FLAC 100 %, MP3 320 kbps
    78 %, 192 kbps 50 %, 128 kbps 30 %. The page takes the group's best lossy bit rate as the
    whole scale, so the best MP3 is drawn as full as the FLAC beside it (and a 128 kbps copy
    that is the best of its group is drawn full too). A fix must guarantee: on the shared scale a
    lossy copy is always shorter than a lossless one."""

    flac = "C:/Music/Juniper Vale/Northern Lines/03 - Coldwater.flac"
    group = {
        **_two_copies(1, "Coldwater"),
        "members": [
            _member(flac, kept=True, format="flac", lossless=True, bitrate_kbps=900),
            _member(KEPT, kept=True, bitrate_kbps=320),
            _member(OTHER, kept=False, bitrate_kbps=192, successor_path=KEPT),
        ],
        "kept_path": flac,
        "remove_paths": [OTHER],
    }
    view = group_view(group, format_duration=str)
    fractions = {}
    for copy in view.copies:
        card = CopyCard(copy, cover_led=True)
        qtbot.addWidget(card)
        bar = card.findChild(QProgressBar, "duplicateCopyQualityBar")
        fractions[copy.format_line] = bar.value() / bar.maximum()
    assert fractions["FLAC lossless · 44.1 kHz"] == 1.0
    assert fractions["MP3 320 kbps · 44.1 kHz"] < 1.0, fractions


def _visible_texts(widget: Any) -> list[str]:
    return [label.text() for label in widget.findChildren(QLabel) if label.isVisible()]


def test_the_ladder_does_not_credit_the_ranking_for_a_copy_the_person_chose(
    qtbot: Any, tmp_path: Path
) -> None:
    """After Keep a different copy, the right column still reads "Why this copy is kept",
    "You chose this copy." and under it the ranking's ladder with "Bit rate: Decides, 320 kbps
    against 192 kbps", the values of the copy that is now marked Remove. Nothing says the steps
    are about another copy. A fix must guarantee: when the person chose the kept copy, the
    ladder either shows no deciding step, or names the copy the ranking would have kept."""

    group = _ranked_pair("folder_fit", "Folder fits its tags", ("Fits", "Does not fit"))
    group["members"][1]["bitrate_kbps"] = 192
    steps = group["ranking"]["rounds"][0]["steps"]
    steps[0].update(state="decides", values=["320 kbps", "192 kbps"])
    steps[1].update(state="not_needed")
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(backup_directory=str(tmp_path / "recovery")),
    )
    qtbot.addWidget(window)
    service = _open_duplicates(window, qtbot, [group])
    controller = window.duplicates_controller
    comparison = window.duplicates_workspace.comparison
    assert "Decides" in _visible_texts(comparison.ranking)

    controller.choose_keep(OTHER)
    _settle(
        qtbot,
        lambda: (
            any(name == "preview" and options.get("keep") for name, options in service.calls)
            and not controller.busy()
            and comparison.note_label.text() != PLANNING_NOTE
        ),
        _WAIT_MS,
    )
    assert comparison.why_label.text().startswith("You chose this copy")
    kept_card = comparison.cards[0]
    assert kept_card.copy.path == OTHER and kept_card.copy.keep
    reasons = _visible_texts(comparison.reasons_scroll)
    names_the_rankings_copy = any("01 - Coldwater.mp3" in words for words in reasons) and any(
        "Northern Lines" in words and "second rip" not in words for words in reasons
    )
    assert "Decides" not in reasons or names_the_rankings_copy, reasons
    window.close()


# -- Stacked cards: which copy is in front of the person -------------------------------------------


def _five_copies() -> dict[str, Any]:
    members = [_member(KEPT, kept=True, title="Coldwater", bitrate_kbps=320)]
    for index in range(1, 5):
        members.append(
            _member(
                f"C:/Music/Backups/Folder {index}/0{index} - Coldwater.mp3",
                kept=False,
                title="Coldwater",
                bitrate_kbps=128 + index,
                successor_path=KEPT,
            )
        )
    return {
        **_two_copies(1, "Coldwater"),
        "members": members,
        "kept_path": KEPT,
        "remove_paths": [member["path"] for member in members[1:]],
    }


def test_the_marked_card_stays_in_view_after_remove_this_copy_is_cleared(
    qtbot: Any, tmp_path: Path
) -> None:
    """Clearing "Remove this copy" on the last card of a stack redraws the group with that copy
    second (kept copies come first). The copies list follows it and its card is marked Selected,
    but the middle column stays scrolled where it was: the card now under the pointer, with its
    own "Remove this copy" box in the same place, is a different copy, and the marked card is out
    of sight. A fix must guarantee: after any redraw of a stack, the marked copy's card is the
    one in view (as it is when the copy is picked in the list)."""

    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(backup_directory=str(tmp_path / "recovery")),
    )
    qtbot.addWidget(window)
    _open_duplicates(window, qtbot, [_five_copies()])
    controller = window.duplicates_controller
    comparison = window.duplicates_workspace.comparison
    viewport = comparison.cards_scroll.viewport()
    assert len(comparison.cards) == 5 and all(card.isVisible() for card in comparison.cards)

    comparison.copy_table.selectRow(4)
    last = comparison.cards[4]
    path = last.copy.path
    qtbot.waitUntil(lambda: 0 <= last.mapTo(viewport, QPoint(0, 0)).y() < viewport.height())
    assert last.remove_check is not None
    last.remove_check.click()
    _settle(
        qtbot,
        lambda: not controller.busy() and comparison.note_label.text() != PLANNING_NOTE,
        _WAIT_MS,
    )
    for _ in range(5):
        QCoreApplication.processEvents()
        qtbot.wait(20)
    marked = [card for card in comparison.cards if "Selected" in card.tag_label.text()]
    assert [card.copy.path for card in marked] == [path]
    top = marked[0].mapTo(viewport, QPoint(0, 0)).y()
    assert 0 <= top < viewport.height(), (
        f"the marked card is at {top} px in a {viewport.height()} px column"
    )
    window.close()


def test_the_cards_come_before_the_remove_button_in_the_keyboard_order(
    qtbot: Any, tmp_path: Path
) -> None:
    """Cards are made after the page, so Qt puts them at the end of the window's focus order:
    from the copies list, Tab goes to the right column, Keep a different copy, Check the bytes
    match, Remove N copies…, then out of the page to the Activity strip, and only then to the
    cards' Play buttons and "Remove this copy" boxes. A fix must guarantee: left column, the
    cards in copy order, the ladder, then the actions."""

    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(backup_directory=str(tmp_path / "recovery")),
    )
    qtbot.addWidget(window)
    _open_duplicates(window, qtbot, [_five_copies()])
    comparison = window.duplicates_workspace.comparison
    order: list[str] = []
    widget = comparison.copy_table.nextInFocusChain()
    for _ in range(5_000):
        if widget is comparison.copy_table:
            break
        if (
            widget.isVisible()
            and widget.isEnabled()
            and widget.focusPolicy() & Qt.FocusPolicy.TabFocus
        ):
            order.append(widget.objectName())
        widget = widget.nextInFocusChain()
    assert "duplicateCopyRemoveCheck" in order and "duplicatesRemoveButton" in order
    assert order.index("duplicateCopyRemoveCheck") < order.index("duplicatesRemoveButton"), order[
        : order.index("duplicateCopyRemoveCheck") + 1
    ]
    window.close()


# -- Lists part findings that reach this page ------------------------------------------------------


def test_the_rows_per_page_picker_is_whole_under_the_groups_list(
    qtbot: Any, tmp_path: Path
) -> None:
    """Under the application's style the picker is 36 px tall in a pager row of 36 px that
    starts it 6 px down (the Lists review's M3). On this page the pager is the last thing in the
    groups pane, so the picker's lower edge is cut by the divider at every size and Text size.
    A fix must guarantee: the picker is whole inside the pager, measured under the real style."""

    application = QApplication.instance()
    assert isinstance(application, QApplication)
    sheet = application.styleSheet()
    register_bundled_fonts()
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(backup_directory=str(tmp_path / "recovery")),
    )
    qtbot.addWidget(window)
    try:
        _open_duplicates(window, qtbot, _songs())
        apply_appearance(application, "midnight", "medium")
        window.settings_form.apply_display_scale("medium", "compact")
        window.resize(1366, 768)
        for _ in range(5):
            QCoreApplication.processEvents()
            qtbot.wait(20)
        pager = window.duplicates_workspace.group_pager
        picker = pager.findChild(QComboBox, "pageControlsRowsPerPage")
        assert pager.isVisible() and picker is not None
        bottom = picker.mapTo(pager, QPoint(0, 0)).y() + picker.height()
        assert bottom <= pager.height(), f"picker ends at {bottom} px in a {pager.height()} px row"
    finally:
        application.setStyleSheet(sheet)
        window.close()


# -- A silent refusal left beside the one that was fixed -------------------------------------------


def test_auto_deduplicate_all_says_what_it_waits_for(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T1029 made Auto deduplicate (the selected groups) unavailable with the reason while a job
    runs. Auto deduplicate all, the button beside it, is only refreshed when the selection
    changes: it stays enabled when a job starts, and a click then returns without a word
    (``_auto_deduplicate_all_groups``). A fix must guarantee: the button is unavailable with the
    reason, or the click says what it waits for."""

    from datetime import UTC, datetime

    from beatneat.db.identification_repository import IdentificationWorkRepository
    from beatneat.db.repositories import InventoryRepository
    from beatneat.ui.home_workspace import RunningJob

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session)
        work = IdentificationWorkRepository(session)
        for name in ("first.mp3", "second.mp3"):
            path = tmp_path / name
            path.write_bytes(b"synthetic audio")
            record = inventory.upsert_discovered_file(
                path=path,
                size_bytes=path.stat().st_size,
                modified_time_ns=path.stat().st_mtime_ns,
                status="ok",
            )
            work.attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload="shared-test-fingerprint",
                duration_seconds=180.0,
                generated_at=datetime(2026, 7, 26, tzinfo=UTC),
                algorithm_version="2",
            )
        session.commit()

    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.DUPLICATES)
    window.duplicates_workspace.show_look_alikes(True)
    controller = window.look_alikes_controller
    window.findChild(QTableView, "duplicateGroupsTable").selectRow(0)
    button = controller.auto_deduplicate_all_button
    assert button.isEnabled()

    label = "Scanning folders"
    monkeypatch.setattr(window, "_has_active_job", lambda **_options: True)
    monkeypatch.setattr(window.shell, "running_jobs", lambda: (RunningJob(label, key="scan"),))
    previews: list[object] = []
    monkeypatch.setattr(
        controller, "_preview_auto_deduplicate", lambda groups, **_options: previews.append(groups)
    )
    window.job_surface_controller.strip_jobs.timer.timeout.emit()  # the shared job refresh
    before = window.status_label.text()
    if button.isEnabled():
        button.click()
    assert not previews
    said = window.status_label.text() != before and "finish" in window.status_label.text()
    assert not button.isEnabled() or said, "enabled, and the click said nothing"
    if not button.isEnabled():
        assert "finish" in button.toolTip()
        controller._auto_deduplicate_all_groups()
        assert "finish" in window.status_label.text()
    window.close()


# -- Check the bytes match: under the three columns, beside Remove ---------------------------------


def test_a_byte_check_result_is_not_shown_under_another_group(qtbot: Any, tmp_path: Path) -> None:
    """The byte check's sentence stays under the actions when another group is selected (it is
    only cleared when no group is shown). "All 2 copies are byte-identical." then stands beside
    Remove for a group that was never checked. Inherited from 0.8.64; the redesign keeps the line
    in the footer under all three columns. A fix must guarantee: the line shows only the result
    of the group in front of the person."""

    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(backup_directory=str(tmp_path / "recovery")),
    )
    qtbot.addWidget(window)
    service = _open_duplicates(window, qtbot, _groups_with_local_files(tmp_path, _songs()))
    workspace = window.duplicates_workspace
    comparison = workspace.comparison
    controller = window.duplicates_controller
    first = workspace.selected_group_id()
    comparison.byte_check_button.click()
    _settle(
        qtbot,
        lambda: (
            any(name == "verify" for name, _options in service.calls)
            and "byte-identical" in comparison.byte_result_label.text()
        ),
        _WAIT_MS,
    )
    workspace.group_list.selectRow(1)
    _settle(
        qtbot,
        lambda: (
            workspace.selected_group_id() != first
            and not controller.busy()
            and comparison.note_label.text() != PLANNING_NOTE
        ),
        _WAIT_MS,
    )
    shown = comparison.byte_result_label.text() if comparison.byte_result_label.isVisible() else ""
    assert shown == "", f"under the second group: {shown!r}"
    workspace.group_list.selectRow(0)
    _settle(
        qtbot,
        lambda: (
            workspace.selected_group_id() == first
            and "byte-identical" in comparison.byte_result_label.text()
        ),
        _WAIT_MS,
    )
    window.close()


def test_check_the_bytes_match_says_when_it_waits_for_a_running_check(
    qtbot: Any, tmp_path: Path
) -> None:
    """While one group's byte check still reads its files (minutes for large copies on a NAS),
    the button stays enabled on every other group, and a click there returns without a word:
    no check starts and nothing says why. A fix must guarantee: the button is unavailable with
    the reason, or the click says what it waits for."""

    release = threading.Event()

    class SlowBytes(SavedComparison):
        def verify_duplicates(self, **options: Any) -> dict[str, Any]:
            release.wait(30)
            return super().verify_duplicates(**options)

    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(backup_directory=str(tmp_path / "recovery")),
    )
    qtbot.addWidget(window)
    groups = _groups_with_local_files(tmp_path, _songs())
    _open_duplicates(window, qtbot, groups)
    workspace = window.duplicates_workspace
    comparison = workspace.comparison
    controller = window.duplicates_controller
    service = SlowBytes(groups)
    controller._hooks = dataclasses.replace(controller._hooks, service_factory=lambda: service)
    try:
        first = workspace.selected_group_id()
        comparison.byte_check_button.click()
        _settle(qtbot, lambda: controller._slots["bytes"].thread is not None, _WAIT_MS)
        workspace.group_list.selectRow(1)
        _settle(qtbot, lambda: workspace.selected_group_id() != first, _WAIT_MS)
        status = workspace.status_label.text()
        line = comparison.byte_result_label.text()
        button = comparison.byte_check_button
        if button.isEnabled():
            button.click()
        result = comparison.byte_result_label
        said = workspace.status_label.text() != status or result.text() != line
        assert not button.isEnabled() or said, "enabled, and the click said nothing"
        if not button.isEnabled():
            assert "finish" in button.toolTip()
            reason = comparison.footer.findChild(QLabel, "duplicatesByteCheckAvailability")
            assert reason is not None and reason.isVisible()
            assert "finish" in reason.text()
            controller.check_bytes()
            assert "finish" in workspace.status_label.text()
        release.set()
        _settle(qtbot, lambda: controller._slots["bytes"].thread is None, _WAIT_MS)
        assert "byte-identical" not in comparison.byte_result_label.text()
        workspace.group_list.selectRow(0)
        _settle(
            qtbot,
            lambda: (
                workspace.selected_group_id() == first
                and "byte-identical" in comparison.byte_result_label.text()
            ),
            _WAIT_MS,
        )
    finally:
        release.set()
        _settle(qtbot, lambda: controller._slots["bytes"].thread is None, _WAIT_MS)
        window.close()


def test_the_decides_chip_marks_what_the_ranking_says_decided_among_three_copies() -> None:
    """The removal's own ranking names what decided for the kept copy: the first step at which
    it beats the next-best copy (``decided_by``; the sentence under "Why this copy is kept" is
    built from it). The page does not read that. It takes the first step of the ladder at which
    any copy dropped out. With three copies (two at 320 kbps, one at 128 kbps) the ranking says
    the reviewed tags decided and "The copies' audio ranks equal"; the card puts "Decides" on
    "MP3 320 kbps", which the next-best copy has too. A fix must guarantee: the chip is placed
    from the ranking's own answer for the kept copy, never from a second reading in the page."""

    from dataclasses import asdict

    from beatneat.domain import duplicate_copies as rules

    second = "C:/Music/Juniper Vale/Northern Lines (second rip)/01 - Coldwater.mp3"
    third = "C:/Music/Backups/Old Phone/01 - Coldwater.mp3"
    ranked = rules.rank_copies(
        [
            rules.CopyFacts(KEPT, False, 320_000, integrity="ok", tag_status="written"),
            rules.CopyFacts(second, False, 320_000, integrity="ok", tag_status="none"),
            rules.CopyFacts(third, False, 128_000, integrity="ok", tag_status="none"),
        ]
    )
    winner = ranked[0]
    assert winner.facts.path == KEPT and winner.decided_by == "tags"
    sentence = rules.kept_because(ranked)
    assert sentence.startswith("The copies' audio ranks equal")
    group = {
        **_two_copies(1, "Coldwater"),
        "members": [
            _member(
                entry.facts.path,
                kept=entry.kept,
                title="Coldwater",
                bitrate_kbps=entry.facts.bitrate_kbps,
                tag_status=entry.facts.tag_status,
                decided_by=entry.decided_by,
                deciding_stage=entry.deciding_stage,
                successor_path=entry.successor,
            )
            for entry in ranked
        ],
        "kept_path": KEPT,
        "kept_because": sentence,
        "remove_paths": [second, third],
        "ranking": {
            "rules": [],
            "rounds": [asdict(found) for found in rules.ranking_evidence(ranked)],
        },
    }
    view = group_view(group, format_duration=str)
    keeper, next_best = view.copies[0], view.copies[1]
    assert keeper.path == KEPT and next_best.path == second
    assert keeper.format_line == next_best.format_line == "MP3 320 kbps · 44.1 kHz"
    assert keeper.deciding_field == "Tags", (
        f"the ranking says {winner.decided_by!r} decided ({view.why!r}); "
        f"the card marks {keeper.deciding_field!r}: {keeper.deciding_fact!r}"
    )


def test_the_page_still_says_on_what_proof_the_copies_are_grouped(
    qtbot: Any, tmp_path: Path
) -> None:
    """0.8.64 said under the group's title on what proof its files count as copies ("Identical
    audio · 2 copies · 6.1 MB to free"), and the card layout keeps that line ("The same
    fingerprint · 4 copies · …"). The new page writes the line and at once overwrites it with
    "Copy 1 of 2 · …", so the proof is shown nowhere. A fingerprint match is weaker than
    identical audio, and the person removes on it. A fix must guarantee: the selected group's
    proof is on the page."""

    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(backup_directory=str(tmp_path / "recovery")),
    )
    qtbot.addWidget(window)
    _open_duplicates(window, qtbot, _songs())
    workspace = window.duplicates_workspace
    assert workspace.comparison.view is not None
    proof = workspace.comparison.view.proof
    assert proof == "Identical audio"
    assert any(proof in words for words in _visible_texts(workspace)), _visible_texts(
        workspace.comparison
    )
    window.close()


def test_the_ladder_shows_the_rule_that_decided_and_not_only_in_a_tooltip(qtbot: Any) -> None:
    """When the whole-album rule decides a group, the audit says so in the ranking's rules
    ("Whole albums stay together. This rule decided which copies stay in this group."). 0.8.64
    showed those sentences above the ranking steps. The ladder puts them in a tooltip on its
    caption, so the steps (with a highlighted "Decides") stand alone under "Why this copy is
    kept" for a group the steps did not decide. A fix must guarantee: the rule sentences are
    readable on the page, by keyboard and screen reader too."""

    rule = "Whole albums stay together. This rule decided which copies stay in this group."
    ladder = DuplicateRankingView(ladder=True)
    qtbot.addWidget(ladder)
    ladder.set_ranking(
        (rule,),
        [
            {
                "paths": (KEPT, OTHER),
                "kept": OTHER,
                "steps": [
                    {
                        "id": "bitrate",
                        "label": "Bit rate",
                        "state": "decides",
                        "values": ("192 kbps", "320 kbps"),
                    }
                ],
            }
        ],
    )
    ladder.resize(320, 400)
    ladder.show()
    QCoreApplication.processEvents()
    shown = _visible_texts(ladder)
    assert "Decides" in shown
    assert any(rule in words for words in shown), shown


def test_the_first_stacked_card_is_whole_at_the_largest_text_size(
    qtbot: Any, tmp_path: Path
) -> None:
    """At 1366 x 768 a three-copy group shows the first card
    whole. That holds at Medium text (369 px in 427 px). At the largest Text size, once the
    copies have measured audio and a waveform, the first card is 415 px in a 387 px column. A
    fix must guarantee: the first card of a three-copy group fits the column at 1366 x 768 at
    every Text size."""

    measured = {
        "profile": {
            "decoded": {
                "cutoff_hz": 20_000,
                "decode_errors": 0,
                "loudness_lufs": -9.2,
                "dynamic_range_db": 8.1,
            }
        }
    }
    third = "C:/Music/Backups/Old Phone/01 - Coldwater.mp3"
    group = {
        **_two_copies(1, "Coldwater"),
        "members": [
            _member(KEPT, kept=True, title="Coldwater", bitrate_kbps=320, quality=measured),
            _member(
                OTHER,
                kept=False,
                title="Coldwater",
                bitrate_kbps=256,
                quality=measured,
                successor_path=KEPT,
            ),
            _member(
                third,
                kept=False,
                title="Coldwater",
                bitrate_kbps=128,
                quality=measured,
                successor_path=KEPT,
            ),
        ],
        "kept_path": KEPT,
        "remove_paths": [OTHER, third],
        "ranking": {
            "rules": [],
            "rounds": [
                {
                    "paths": [KEPT, OTHER, third],
                    "kept": KEPT,
                    "steps": [
                        {
                            "id": "bitrate",
                            "label": "Bit rate",
                            "state": "decides",
                            "values": ["320 kbps", "256 kbps", "128 kbps"],
                        }
                    ],
                }
            ],
        },
    }

    class WithWaveforms(SavedComparison):
        def duplicate_waveforms(self, **options: Any) -> dict[str, Any]:
            return {
                "copies": [
                    {"path": path, "peaks": (0.1, 0.4, 0.5, 0.2)} for path in options["paths"]
                ]
            }

    application = QApplication.instance()
    assert isinstance(application, QApplication)
    sheet = application.styleSheet()
    register_bundled_fonts()
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(backup_directory=str(tmp_path / "recovery")),
    )
    qtbot.addWidget(window)
    try:
        _open_duplicates(window, qtbot, [group])
        controller = window.duplicates_controller
        service = WithWaveforms([group])
        controller._hooks = dataclasses.replace(controller._hooks, service_factory=lambda: service)
        apply_appearance(application, "midnight", "large")
        window.settings_form.apply_display_scale("large", "compact")
        window.resize(1366, 768)
        comparison = window.duplicates_workspace.comparison
        comparison.waveforms_button.click()
        _settle(
            qtbot,
            lambda: (
                not controller.busy()
                and len(comparison.cards) == 3
                and comparison.cards[0].copy.waveform is not None
            ),
            _WAIT_MS,
        )
        for _ in range(5):
            QCoreApplication.processEvents()
            qtbot.wait(20)
        viewport = comparison.cards_scroll.viewport()
        first = comparison.cards[0]
        bottom = first.mapTo(viewport, QPoint(0, 0)).y() + first.height()
        assert bottom <= viewport.height(), f"{bottom} px card in a {viewport.height()} px column"
    finally:
        application.setStyleSheet(sheet)
        window.close()
