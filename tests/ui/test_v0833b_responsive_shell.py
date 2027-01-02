"""0.8.33 part RB: a responsive desktop outside Review.

Measured on production (11.45 GB database): building Activity read the journals on the GUI
thread through the tables' remembered sort orders (9.4 s before the window answered), opening
Duplicates read the fingerprint look-alikes there through the same path (65 s, a ``realpath`` of
every member on the share), a second visit to Activity built every row's widgets again (49 s),
the rejected-key banner read the database at start (1.3 s) and Albums classified the library on
it (0.5 s). The desktop application (``defer_startup_work``) now reads all of them on background
threads, drops a read that a newer request superseded, builds Activity's rows lazily and a few at
a time, and can log every stall it still has (the responsiveness monitor). Synthetic fixtures;
the reads are wrapped to record the thread they ran on.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QLabel
from tests.ui.lazy_pages import build_page
from tests.ui.look_alikes_pages import check_look_alikes, open_look_alikes, said, seed_look_alikes
from tests.ui.progress_wait import wait_for_progress

from beatneat.application.activity_feed import ActivityEntry, ActivityTrack
from beatneat.application.duplicate_service import DuplicateAnalysisService
from beatneat.application.recovery_capacity import clear_recovery_usage_cache
from beatneat.config import UserSettings
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.ui import thread_lifetime
from beatneat.ui.activity_workspace import (
    ActivityCallbacks,
    ActivityRow,
    ActivityWorkspace,
    UndoState,
)
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.responsiveness_monitor import LOG_FILE_NAME, ResponsivenessMonitor

_WAIT_MS = 30_000
_MAIN = threading.main_thread()


@pytest.fixture(autouse=True)
def _fresh_recovery_cache() -> object:
    clear_recovery_usage_cache()
    yield
    clear_recovery_usage_cache()


@pytest.fixture(autouse=True)
def _empty_review_queue(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        IdentificationReviewRepository, "list_full_queue", lambda _self, **_filters: []
    )


def _window(
    qtbot: Any, tmp_path: Path, *, defer: bool = True, log: bool = False, **settings: Any
) -> MainWindow:
    tmp_path.mkdir(parents=True, exist_ok=True)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(
        factory,
        user_settings=UserSettings(**settings),
        defer_startup_work=defer,
        diagnostics_log_path=(tmp_path / "logs" / "beatneat.jsonl") if log else None,
    )
    qtbot.addWidget(window)
    return window


def _record_threads(
    monkeypatch: pytest.MonkeyPatch, owner: type, name: str, gate: threading.Event | None = None
) -> list[threading.Thread]:
    """Wrap ``owner.name`` to record the thread of each call (held while ``gate`` is clear)."""

    threads: list[threading.Thread] = []
    real = getattr(owner, name)

    def wrapped(self: object, *args: object, **kwargs: object) -> object:
        threads.append(threading.current_thread())
        if gate is not None and threading.current_thread() is not _MAIN:
            gate.wait(10)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(owner, name, wrapped)
    return threads


# --- start-up: building Activity's journal reads nothing on the GUI thread --------------------


def test_building_the_window_reads_the_journals_off_the_gui_thread(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    artwork = _record_threads(monkeypatch, ArtworkTransactionEventStore, "list_recent")
    removals = _record_threads(monkeypatch, DuplicateRecoveryEventStore, "list_recent")

    window = _window(qtbot, tmp_path)

    # The tables' remembered orders and the recent jobs table asked during the build; nothing
    # was read on the GUI thread while the window was built.
    assert all(thread is not _MAIN for thread in artwork + removals)
    qtbot.waitUntil(lambda: bool(artwork) and bool(removals), timeout=_WAIT_MS)
    assert all(thread is not _MAIN for thread in artwork + removals)
    qtbot.waitUntil(
        lambda: (
            window.history_controller.artwork_transaction_status.text()
            == "No artwork transactions recorded"
        ),
        timeout=_WAIT_MS,
    )


def test_tests_and_embedders_still_read_the_journals_while_building(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    artwork = _record_threads(monkeypatch, ArtworkTransactionEventStore, "list_recent")

    window = _window(qtbot, tmp_path, defer=False)

    assert artwork and all(thread is _MAIN for thread in artwork)
    assert (
        window.history_controller.artwork_transaction_status.text()
        == "No artwork transactions recorded"
    )


def test_a_sort_asked_during_a_read_drops_the_older_rows(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = threading.Event()
    window = _window(qtbot, tmp_path)
    controller = window.history_controller
    qtbot.waitUntil(lambda: not controller._history_runner.busy, timeout=_WAIT_MS)
    reads = _record_threads(monkeypatch, ArtworkTransactionEventStore, "list_recent", gate)
    renders: list[tuple[int, bool]] = []
    real_render = controller._render_artwork_transaction_history
    monkeypatch.setattr(
        controller,
        "_render_artwork_transaction_history",
        lambda events: renders.append(controller._artwork_history_sort) or real_render(events),
    )

    controller._sort_artwork_history(0, False)
    qtbot.waitUntil(lambda: bool(reads), timeout=_WAIT_MS)
    controller._sort_artwork_history(2, True)  # asked while the first read runs
    assert renders == []  # nothing read on the GUI thread
    gate.set()
    qtbot.waitUntil(
        lambda: len(reads) >= 2 and not controller._history_runner.busy, timeout=_WAIT_MS
    )
    qtbot.wait(50)

    assert all(thread is not _MAIN for thread in reads)
    assert renders == [(2, True)]  # only the newer order's rows were shown


# --- Duplicates' fingerprint look-alikes ------------------------------------------------------


def test_opening_look_alikes_reads_no_groups_until_check_and_then_off_the_gui_thread(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = _record_threads(monkeypatch, DuplicateAnalysisService, "list_look_alikes")
    window = _window(qtbot, tmp_path)
    folder = tmp_path / "Music"
    seed_look_alikes(window._session_factory, [[folder / "a.mp3", folder / "b.mp3"]])
    reads = _record_threads(monkeypatch, DuplicateAnalysisService, "read_look_alikes")

    build_page(window, Workspace.DUPLICATES)
    window.navigation_controller.go_to_workspace(int(Workspace.DUPLICATES))
    page = open_look_alikes(window)
    QApplication.processEvents()
    assert ids == reads == []

    check_look_alikes(window)
    assert page.run.kind == "check" and not page.checked
    qtbot.waitUntil(lambda: page.checked and not page.run.kind, timeout=_WAIT_MS)
    assert ids and reads and all(thread is not _MAIN for thread in ids + reads)
    assert page.model.rowCount() == 1


def test_a_check_asked_during_a_check_shows_only_the_newer_groups(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = threading.Event()
    window = _window(qtbot, tmp_path)
    folder = tmp_path / "Music"
    groups = [[folder / name / "a.mp3", folder / name / "b.mp3"] for name in ("One", "Two")]
    seed_look_alikes(window._session_factory, groups)
    controller = window.look_alikes_controller
    reads = _record_threads(monkeypatch, DuplicateAnalysisService, "list_look_alikes", gate)
    page = check_look_alikes(window)
    shown: list[int] = []
    real_show = page.show_checked
    monkeypatch.setattr(
        page,
        "show_checked",
        lambda found, *facts: shown.append(len(found)) or real_show(found, *facts),
    )
    qtbot.waitUntil(lambda: bool(reads), timeout=_WAIT_MS)
    page.cards.cards["folder"].button.click()
    page.folder_field.setText(str(folder / "Two"))
    controller.check()  # another scope while the first check runs
    gate.set()
    qtbot.waitUntil(lambda: bool(shown) and not controller._checks.busy, timeout=_WAIT_MS)
    qtbot.wait(50)

    assert shown == [1] and page.model.rowCount() == 1


def test_a_failed_look_alikes_read_says_so(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(_service: object, *_args: object) -> object:
        raise RuntimeError("synthetic read failure")

    monkeypatch.setattr(DuplicateAnalysisService, "list_look_alikes", fail)
    window = _window(qtbot, tmp_path)
    page = check_look_alikes(window)
    qtbot.waitUntil(lambda: "synthetic read failure" in said(page), timeout=_WAIT_MS)
    assert not page.checked and page.run.kind == ""


def test_a_result_shown_during_a_read_stays_over_the_groups(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = threading.Event()
    window = _window(qtbot, tmp_path)
    folder = tmp_path / "Music"
    seed_look_alikes(window._session_factory, [[folder / "a.mp3", folder / "b.mp3"]])
    controller = window.look_alikes_controller
    page = check_look_alikes(window, qtbot)
    reads = _record_threads(monkeypatch, DuplicateAnalysisService, "read_look_alikes", gate)
    controller._read_again(page.model.listed())
    qtbot.waitUntil(lambda: bool(reads), timeout=_WAIT_MS)
    controller._say("Moved 1 copy to the recovery folder", "ok")
    gate.set()
    qtbot.waitUntil(lambda: not controller._reads.busy, timeout=_WAIT_MS)
    qtbot.wait(50)

    assert said(page) == "Moved 1 copy to the recovery folder"


# --- the rejected-key banner -----------------------------------------------------------------


def test_the_key_banner_reads_off_the_gui_thread_and_shows_on_it(
    qtbot: Any, tmp_path: Path
) -> None:
    window = _window(qtbot, tmp_path)
    threads: list[threading.Thread] = []

    def read() -> dict[str, Any]:
        threads.append(threading.current_thread())
        return {
            "rejected": [
                {
                    "provider": "acoustid",
                    "label": "AcoustID",
                    "reason": "invalid API key",
                    "setting": "Settings",
                }
            ]
        }

    window.banners.follow_provider_credentials(read)
    assert window.banners.area.banner("provider-key:acoustid") is None  # not read on it
    qtbot.waitUntil(
        lambda: window.banners.area.banner("provider-key:acoustid") is not None,
        timeout=_WAIT_MS,
    )
    assert threads and all(thread is not _MAIN for thread in threads)


# --- Activity: lazy rows, incremental building, Undo state in place --------------------------


def _callbacks() -> ActivityCallbacks:
    return ActivityCallbacks(
        refresh=lambda: None,
        undo=lambda _entry: None,
        revoke=lambda _entry: None,
        resume_scan=lambda _entry: None,
        load_detail=lambda _entry: None,
        open_journal=lambda _tab: None,
        settle_interrupted=lambda: None,
        open_interrupted_in_review=lambda: None,
    )


def _entries(count: int, tracks: int = 50) -> list[ActivityEntry]:
    now = datetime.now(UTC)
    return [
        ActivityEntry(
            key=f"write:{index}",
            kind="write",
            filters=("file_changes",),
            title=f"Wrote {tracks} tracks ({index})",
            detail="From Review · backups verified",
            at=now - timedelta(minutes=index),
            first_at=now - timedelta(minutes=index),
            count=tracks,
            writes_files=True,
            journal="workflow",
            tracks=tuple(
                ActivityTrack(title=f"Track {n}", detail="tags written", path=f"C:/M/{index}/{n}")
                for n in range(tracks)
            ),
        )
        for index in range(count)
    ]


def _track_labels(row: ActivityRow) -> list[str]:
    return [
        label.text()
        for label in row.findChildren(QLabel, "activityTrack")
        if label.text() and not label.isHidden()
    ]


def test_a_row_builds_its_tracks_when_first_expanded(qtbot: Any) -> None:
    entry = _entries(1, tracks=3)[0]
    row = ActivityRow(entry, _callbacks(), UndoState(lambda _entry: False))
    qtbot.addWidget(row)

    assert row.findChildren(QLabel, "activityTrack") == []  # nothing built while folded
    row.set_expanded(True)
    assert _track_labels(row) == [
        # 0.9.10: with where the file is, because two songs can have the same name.
        "Track 0 — tags written\nC:/M/0/0",
        "Track 1 — tags written\nC:/M/0/1",
        "Track 2 — tags written\nC:/M/0/2",
    ]
    row.set_expanded(False)
    row.set_expanded(True)
    assert len(_track_labels(row)) == 3  # built once


def test_undo_state_updates_the_rows_in_place(qtbot: Any) -> None:
    workspace = ActivityWorkspace(QLabel("journal"), _callbacks())
    qtbot.addWidget(workspace)
    entries = _entries(3, tracks=1)
    workspace.set_feed(entries, datetime.now(UTC), undo=UndoState(lambda _entry: False))
    before = workspace.rows()
    assert all(row.action_button is None for row in before)

    workspace.set_undo_state(UndoState(lambda entry: entry.key == "write:1", enabled=False))

    assert workspace.rows() == before  # the same rows: nothing built again
    undo = workspace.row("write:1").action_button  # type: ignore[union-attr]
    assert undo is not None and undo.text() == "Undo…" and not undo.isEnabled()
    assert workspace.row("write:0").action_button is None  # type: ignore[union-attr]
    workspace.set_undo_state(UndoState(lambda _entry: False))
    assert workspace.row("write:1").action_button is None  # type: ignore[union-attr]


def test_incremental_rendering_builds_rows_a_few_at_a_time(qtbot: Any) -> None:
    workspace = ActivityWorkspace(QLabel("journal"), _callbacks())
    workspace.incremental = True
    qtbot.addWidget(workspace)
    workspace.resize(900, 700)
    workspace.show()
    entries = _entries(200)

    started = time.perf_counter()
    workspace.set_feed(entries, datetime.now(UTC), truncated=True)
    first_turn = time.perf_counter() - started

    assert 0 < len(workspace.rows()) < len(entries)  # the newest rows first, the rest later
    assert first_turn < 0.5
    assert workspace.rows()[0].entry.key == "write:0"
    wait_for_progress(qtbot, lambda: not workspace.rendering(), lambda: workspace._plan_index)
    assert [row.entry.key for row in workspace.rows()] == [entry.key for entry in entries]


def test_focus_operation_builds_the_row_it_needs_at_once(qtbot: Any) -> None:
    workspace = ActivityWorkspace(QLabel("journal"), _callbacks())
    workspace.incremental = True
    qtbot.addWidget(workspace)
    workspace.show()
    entries = [
        replace(entry, operation_ids=(f"{index:032x}",))
        for index, entry in enumerate(_entries(150, tracks=2))
    ]
    workspace.set_feed(entries, datetime.now(UTC))
    target = entries[140]
    assert workspace.rendering() and workspace.row(target.key) is None

    assert workspace.focus_operation(target.operation_ids[0])
    row = workspace.row(target.key)
    assert row is not None and row.expanded
    assert workspace.rendering()
    workspace.finish_render()
    assert workspace.row(target.key) is row
    assert [built.entry.key for built in workspace.rows()] == [entry.key for entry in entries]


def test_a_new_render_drops_the_rows_of_the_older_one(qtbot: Any) -> None:
    workspace = ActivityWorkspace(QLabel("journal"), _callbacks())
    workspace.incremental = True
    qtbot.addWidget(workspace)
    workspace.show()

    workspace.set_feed(_entries(200), datetime.now(UTC))
    assert workspace.rendering()
    newer = _entries(5, tracks=1)
    workspace.set_feed(newer, datetime.now(UTC))
    qtbot.waitUntil(lambda: not workspace.rendering(), timeout=_WAIT_MS)

    assert [row.entry.key for row in workspace.rows()] == [entry.key for entry in newer]


# --- the responsiveness monitor --------------------------------------------------------------


def test_the_monitor_logs_a_stall_with_the_gui_threads_stack(qtbot: Any, tmp_path: Path) -> None:
    monitor = ResponsivenessMonitor(tmp_path, threshold_ms=100)
    monitor.start()
    try:
        qtbot.wait(100)

        def block() -> None:
            time.sleep(0.45)  # a synthetic stall on the GUI thread

        QTimer.singleShot(0, block)
        qtbot.waitUntil(lambda: monitor.stalls_logged >= 1, timeout=_WAIT_MS)
    finally:
        monitor.stop()

    lines = [json.loads(line) for line in (tmp_path / LOG_FILE_NAME).read_text().splitlines()]
    stall = next(line for line in lines if line["duration_ms"] >= 400)
    assert stall["event"] == "gui_stall" and stall["threshold_ms"] == 100
    assert any("block" in stack for stack, _count in stall["gui_stacks"])
    assert not monitor.running


def test_the_monitor_ignores_pauses_under_its_threshold(qtbot: Any, tmp_path: Path) -> None:
    monitor = ResponsivenessMonitor(tmp_path, threshold_ms=2000)
    monitor.start()
    try:
        QTimer.singleShot(0, lambda: time.sleep(0.3))
        qtbot.wait(600)
    finally:
        monitor.stop()

    assert monitor.stalls_logged == 0
    assert not (tmp_path / LOG_FILE_NAME).exists()


def test_the_window_follows_the_monitor_setting(qtbot: Any, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path, log=True)
    assert window.responsiveness_monitor is None  # off by default

    window._user_settings = window._user_settings.model_copy(
        update={"responsiveness_monitor_enabled": True, "responsiveness_monitor_threshold_ms": 300}
    )
    window.apply_responsiveness_monitor()
    monitor = window.responsiveness_monitor
    assert monitor is not None and monitor.running and monitor.threshold_ms == 300
    assert monitor.log_path == tmp_path / "logs" / LOG_FILE_NAME

    window._user_settings = window._user_settings.model_copy(
        update={"responsiveness_monitor_enabled": False}
    )
    window.apply_responsiveness_monitor()
    assert not monitor.running


def test_tests_and_embedders_never_start_the_monitor(qtbot: Any, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path, defer=False, log=True, responsiveness_monitor_enabled=True)
    assert window.responsiveness_monitor is None


# --- Albums: classified off the GUI thread ---------------------------------------------------


def test_homes_album_index_is_classified_off_the_gui_thread_when_albums_opens(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QWidget

    from beatneat.application import album_index
    from beatneat.application.album_index import AlbumEntry, AlbumIndex
    from beatneat.ui.albums_controller import AlbumsController, AlbumsHost
    from beatneat.ui.albums_view import AlbumsView

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    built: list[threading.Thread] = []
    real_init = album_index.AlbumSelection.__init__

    def init(self: object, *args: object, **kwargs: object) -> None:
        # Only this test's index: a window another test left in this process may classify its own.
        if args and args[0] is holder.get("index"):
            built.append(threading.current_thread())
        real_init(self, *args, **kwargs)  # type: ignore[arg-type]

    holder: dict[str, object] = {}

    monkeypatch.setattr(album_index.AlbumSelection, "__init__", init)
    index = AlbumIndex.build(
        [
            AlbumEntry(
                key=f"artist\x1falbum {number}",
                title=f"Album {number}",
                owner="Artist",
                tracks=10,
                with_cover=10,
                discs=1,
                year_min=2000,
                year_max=2000,
                genre="Rock",
                formats=("mp3",),
                added_at="2026-01-01",
                live_genre_tracks=0,
                record_ids=(number,),
                cover_record_id=None,
                first_title="Song",
            )
            for number in range(30)
        ]
    )
    holder["index"] = index
    host = QWidget()
    qtbot.addWidget(host)
    view = AlbumsView(host)
    controller = AlbumsController(
        view, AlbumsHost(session_factory=lambda: factory, settings=lambda: None), host
    )
    controller.classify_when_shown = True
    try:
        controller.offer_index(index)  # Home's read, while Albums is hidden
        assert built == [] and controller.selection is None

        controller.on_shown()
        qtbot.waitUntil(lambda: controller.selection is not None, timeout=_WAIT_MS)
        assert built and all(thread is not _MAIN for thread in built)
        assert controller.selection is not None and len(controller.selection.index.albums) == 30
    finally:
        controller.shutdown()
        # 0.8.35 (part QB): the classification's arrival starts the cover-facts read on the
        # controller's thread. ``host`` has no parent, so this frame owns it: returning deletes
        # it, and with it a thread still reading under load (``-n 6``): "QThread: Destroyed while
        # thread is still running" aborted the worker. The window's destruction guard does this.
        thread_lifetime.release_threads_before_destruction(host, wait_ms=_WAIT_MS)
