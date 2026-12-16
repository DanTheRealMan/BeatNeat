"""A MainWindow deleted without a close leaves nothing that runs, or is freed, off the GUI thread.

0.8.14's Linux CI crashed in pytest-qt's event processing ("Fatal Python error: Segmentation
fault", qt-3) right after a dialog test that followed the window-lifetime tests, which delete
windows with ``deleteLater`` and no successful close. A deleted window's Python wrappers are
cyclic garbage, and Python's collector runs in whichever thread allocates when its threshold
trips, a test's worker thread included. Every Qt object the garbage still owned (a parentless
model, hidden widgets in no layout, the Analytics grids of unbuilt tabs, two settings groups) was
then deleted off the GUI thread. The window now parents them, shuts its components down when it
is deleted without a close as when it closes, and parks the worker of every background task
below it; the album index read pauses the collector only on the main thread.

These tests delete windows while Home's album index read, the Tools badges' read (with the
cover facts coverage), the Read cover facts window's coverage read and the Albums view's
thumbnail reads are in flight, let the work finish, and check that no late result arrives and
nothing crashes. A synthetic database only.
"""

from __future__ import annotations

import gc
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QObject
from PySide6.QtGui import QIcon, QImage, QPixmap
from tests.albums_fixtures import seed_tracks
from tests.ui.lazy_pages import build_page

from beatneat.application import album_index
from beatneat.automation import cover_facts_runs
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.ui import albums_controller, shell_wiring, thread_lifetime, tools_workspace
from beatneat.ui.albums_controller import AlbumsController, AlbumThumbnails
from beatneat.ui.background_workers import ScanCancellationToken
from beatneat.ui.cover_facts_dialog import CoverFactsDialog
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.shell_wiring import ShellWiring
from beatneat.ui.tools_workspace import ToolsWorkspace
from beatneat.ui.window_banners import WindowBanners
from beatneat.ui.window_controller import WindowController

_WAIT_MS = 15_000


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    seed_tracks(factory, tmp_path / "Music")
    return factory


def _delete_without_close(window: MainWindow) -> None:
    """What pytest-qt does after an ignored close: the deferred delete, and no closeEvent."""

    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _blocking(
    real: Callable[..., Any], entered: threading.Event, release: threading.Event
) -> Callable[..., Any]:
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        entered.set()
        release.wait(timeout=10)
        return real(*args, **kwargs)

    return wrapper


def _settle_after_release(qtbot: Any, parked_before: int) -> None:
    """Let the released work end, the reaper delete its thread and the parked worker go."""

    qtbot.waitUntil(
        lambda: (
            thread_lifetime.detached_thread_count() == 0
            and thread_lifetime.parked_worker_count() <= parked_before
        ),
        timeout=_WAIT_MS,
    )
    qtbot.wait(100)
    gc.collect()  # the deleted window's garbage, here on the GUI thread
    qtbot.wait(50)


# -- nothing is left for the collector ---------------------------------------------------------


def _owned_live_qt_objects(garbage: list[object]) -> list[str]:
    """Qt objects in ``garbage`` that freeing it would delete (alive, owned by Python)."""

    found: list[str] = []
    seen = {id(item) for item in garbage}
    candidates = list(garbage)
    # Values held by garbage containers (a QPixmap in a dict is not tracked by the collector).
    for item in garbage:
        candidates.extend(ref for ref in gc.get_referents(item) if id(ref) not in seen)
    for item in candidates:
        if not isinstance(item, QObject | QPixmap | QImage | QIcon):
            continue
        if not shiboken6.isValid(item) or not shiboken6.ownedByPython(item):
            continue
        name = item.objectName() if isinstance(item, QObject) else ""
        found.append(f"{type(item).__name__} {name!r}".strip())
    return found


def _garbage_after(build: Callable[[], None]) -> list[str]:
    gc.collect()
    # The collector stays off while the window lives, so the garbage it made on the way (not
    # only what its deletion left) is checked too.
    gc.disable()
    try:
        build()
    finally:
        gc.enable()
    gc.set_debug(gc.DEBUG_SAVEALL)
    try:
        gc.collect()
        found = _owned_live_qt_objects(list(gc.garbage))
    finally:
        gc.set_debug(0)
        gc.garbage.clear()
    gc.collect()  # now freed here, on the GUI thread
    return found


@pytest.mark.parametrize(
    "mode",
    [
        "built",
        "albums_shown",
        "deferred_start",
        "deferred_naming",
        "cover_facts_window",
        "every_workspace",
    ],
)
def test_a_deleted_window_leaves_no_qt_object_for_the_collector(
    qtbot: Any, session_factory: SessionFactory, mode: str
) -> None:
    def build() -> None:
        window = MainWindow(session_factory, defer_startup_work=mode.startswith("deferred_"))
        window.resize(1400, 900)
        window.show()
        qtbot.waitExposed(window)
        if mode == "albums_shown":
            window.navigation.setCurrentRow(Workspace.LIBRARY)
            window.library_workspace.albums_view_button.click()
            controller = window.albums_controller
            qtbot.waitUntil(
                lambda: controller.index is not None and not controller.reading,
                timeout=_WAIT_MS,
            )
        if mode == "deferred_start":
            qtbot.waitUntil(lambda: window.home_workspace.overview is not None, timeout=_WAIT_MS)
        if mode == "deferred_naming":
            window.navigation.setCurrentRow(Workspace.SETTINGS)
            control = window.settings_workspace.open_field("naming_template")
            assert control is not None and control.objectName() == "namingTemplateEdit"
        if mode == "cover_facts_window":
            window.open_cover_facts_dialog()
            dialog = window._cover_facts_dialog
            assert dialog is not None
            qtbot.waitUntil(lambda: not dialog._coverage_runner.busy, timeout=_WAIT_MS)
        if mode == "every_workspace":
            for row in range(window.navigation.count()):
                window.navigation.setCurrentRow(row)
                qtbot.wait(20)
        qtbot.wait(50)
        _delete_without_close(window)
        assert not shiboken6.isValid(window)

    assert _garbage_after(build) == []


def test_a_window_deleted_without_a_close_shuts_its_components_down(
    qtbot: Any, session_factory: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    real_albums = AlbumsController.shutdown
    real_tools = ToolsWorkspace.shutdown
    real_banners = WindowBanners.shutdown

    def albums(self: AlbumsController) -> None:
        calls.append("albums")
        real_albums(self)

    def tools(self: ToolsWorkspace) -> None:
        calls.append("tools")
        real_tools(self)

    def banners(self: WindowBanners) -> None:
        calls.append("banners")
        real_banners(self)

    monkeypatch.setattr(AlbumsController, "shutdown", albums)
    monkeypatch.setattr(ToolsWorkspace, "shutdown", tools)
    # 0.8.15: the banners' free-space timer stops and every banner goes.
    monkeypatch.setattr(WindowBanners, "shutdown", banners)
    window = MainWindow(session_factory)
    # 0.8.x: Tools is built when it is first opened (unbuilt, it has nothing to stop).
    build_page(window, Workspace.TOOLS)
    qtbot.wait(50)
    _delete_without_close(window)
    assert calls == ["banners", "tools", "albums"]
    qtbot.wait(50)


# -- the main window split's controllers --------------------------------------------------------

# The controllers of the main window split (docs/developer/main-window-map.md), by the window
# attribute that holds each one.
_CONTROLLERS = (
    "settings_controls",
    "settings_form",
    "named_profiles",
    "history_controller",
    "look_alikes_controller",
    "artwork_lookup_controller",
    "artwork_apply_controller",
    "review_apply_controller",
    "backup_controls",
    "maintenance_controller",
    "plex_sync_controller",
    "review_approvals_controller",
    "library_processing_controller",
    "filename_rename_controller",
    "library_delete_controller",
    "identification_controller",
    "review_page",
    "review_queue_controller",
    "review_fields_controller",
    "review_selection_controller",
    "reviewer_decisions_controller",
    "library_page",
    "library_actions_controller",
    "writer_lease_controller",
    "navigation_controller",
    "job_surface_controller",
    "assistant_hooks",
    "fingerprint_controller",
    "audio_tools_controller",
    "full_auto_controller",
    "scan_controller",
    "tools_wiring",
    "track_menu_controller",
    # 0.8.x: the pages built on first open (ui/lazy_pages.py).
    "lazy_pages",
    # 0.8.58: the accuracy report and the refit preview.
    "accuracy_controller",
    # 0.8.64: the checks for new playlists.
    "playlist_check_controller",
)


def _spy_on_controller_shutdowns(window: MainWindow, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    for kind in {type(controller) for controller in window.window_controllers()}:
        real = kind.shutdown

        def shutdown(self: WindowController, real: Callable[[Any], None] = real) -> None:
            calls.append(type(self).__name__)
            real(self)

        monkeypatch.setattr(kind, "shutdown", shutdown)
    return calls


@pytest.mark.parametrize("ending", ["close", "delete"])
def test_the_split_controllers_are_the_windows_children_and_stop_with_it(
    qtbot: Any, session_factory: SessionFactory, monkeypatch: pytest.MonkeyPatch, ending: str
) -> None:
    window = MainWindow(session_factory)
    controllers = [getattr(window, name) for name in _CONTROLLERS]
    # Review owns the follow-up, but the window parents and stops its worker.
    controllers.append(window.review_apply_controller.navidrome_moves)
    for controller in controllers:
        assert isinstance(controller, WindowController)
        assert controller.parent() is window
    assert sorted(map(id, window.window_controllers())) == sorted(map(id, controllers))
    calls = _spy_on_controller_shutdowns(window, monkeypatch)

    if ending == "close":
        qtbot.addWidget(window)
        assert window.close()
        window.close()  # closing again shuts nothing down twice
    else:
        _delete_without_close(window)
        assert not any(shiboken6.isValid(controller) for controller in controllers)

    assert sorted(calls) == sorted(type(controller).__name__ for controller in controllers)
    qtbot.wait(50)


# The jobs the split's job controllers run (ui/window_jobs.py), by key.
_CONTROLLER_JOBS = (
    "fingerprint",
    "audio_integrity",
    "frame_repair",
    # 0.8.x (part D): the lossless audio repairs.
    "lossless_repair",
    "full_auto",
    "full_auto_undo",
    "scan",
    "library_coverage",
    # 0.8.20: Review's approval, its Apply's checks and its write.
    "review_approval",
    "file_preflight",
    "file_mutation",
    # 0.8.22: every remaining job moved onto the job base.
    "identification",
    "library_processing",
    "exact_duplicate",
    "duplicate_recycle",
    "auto_deduplicate",
    "library_delete",
    "cover_art",
    "artwork_preflight",
    "artwork_mutation",
    "filename_preflight",
    "filename_mutation",
    "maintenance",
    "plex_sync",
    "plex_removal_rescan",
    # 0.8.64: the check for new playlists.
    "playlist_check",
    "navidrome_moves",
)


def test_closing_and_deletion_ask_the_job_controllers_for_their_jobs(
    qtbot: Any, session_factory: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    jobs = {job.key: job for job in window.controller_jobs()}
    assert set(_CONTROLLER_JOBS) <= set(jobs)
    for key in _CONTROLLER_JOBS:
        assert window.job_thread(key) is None
    tokens = {key: ScanCancellationToken() for key in _CONTROLLER_JOBS}
    for key, token in tokens.items():
        jobs[key].cancellation = token
    asked: list[object] = []

    def release(
        _owner: object, *, cancellations: Any, workers: Any, wait_ms: int
    ) -> dict[str, int]:
        asked.extend(cancellations)
        return {}

    monkeypatch.setattr(thread_lifetime, "release_threads_before_destruction", release)
    window._release_background_threads()  # what a deletion without a close runs first

    assert all(token in asked for token in tokens.values())
    for key in _CONTROLLER_JOBS:
        jobs[key].cancellation = None
    window.close()


# -- reads in flight when the window is deleted -------------------------------------------------


def test_a_window_deleted_during_homes_album_index_read(
    qtbot: Any, session_factory: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(MainWindow, "_DESTRUCTION_THREAD_WAIT_MS", 50)
    entered, release = threading.Event(), threading.Event()
    monkeypatch.setattr(
        shell_wiring,
        "read_album_index",
        _blocking(shell_wiring.read_album_index, entered, release),
    )
    applied: list[object] = []
    apply_home_section = ShellWiring._apply_home_section

    def record_album_section(shell: ShellWiring, phase: str, read: object) -> None:
        if phase == "albums":
            applied.append(read)
        apply_home_section(shell, phase, read)

    monkeypatch.setattr(ShellWiring, "_apply_home_section", record_album_section)
    window = MainWindow(session_factory, defer_startup_work=True)
    qtbot.waitUntil(entered.is_set, timeout=_WAIT_MS)
    parked_before = thread_lifetime.parked_worker_count()

    _delete_without_close(window)

    assert not shiboken6.isValid(window)
    # The read outlived the wait: its thread was detached and its worker parked with it, so the
    # GUI thread never deletes the worker while the thread runs.
    assert thread_lifetime.detached_thread_count() >= 1
    assert thread_lifetime.parked_worker_count() > parked_before
    release.set()
    _settle_after_release(qtbot, parked_before)
    assert applied == []  # the late result reached nothing


def test_a_window_deleted_during_the_tools_badges_read(
    qtbot: Any, session_factory: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Tools badges' read (with the cover facts coverage: Never run, N to read, OK)."""

    monkeypatch.setattr(MainWindow, "_DESTRUCTION_THREAD_WAIT_MS", 50)
    entered, release = threading.Event(), threading.Event()
    monkeypatch.setattr(
        tools_workspace,
        "read_tool_states",
        _blocking(tools_workspace.read_tool_states, entered, release),
    )
    applied: list[object] = []
    monkeypatch.setattr(ToolsWorkspace, "_apply_states", lambda _self, states: applied.append(1))
    window = MainWindow(session_factory, defer_startup_work=True)
    build_page(window, Workspace.TOOLS)
    window.tools_workspace.refresh_states()
    qtbot.waitUntil(entered.is_set, timeout=_WAIT_MS)
    parked_before = thread_lifetime.parked_worker_count()

    _delete_without_close(window)

    assert not shiboken6.isValid(window)
    assert thread_lifetime.parked_worker_count() > parked_before
    release.set()
    _settle_after_release(qtbot, parked_before)
    assert applied == []


def test_a_window_deleted_during_the_cover_facts_coverage_read(
    qtbot: Any, session_factory: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Read cover facts window's coverage line, read while the window is deleted."""

    monkeypatch.setattr(MainWindow, "_DESTRUCTION_THREAD_WAIT_MS", 50)
    entered, release = threading.Event(), threading.Event()
    monkeypatch.setattr(
        cover_facts_runs,
        "coverage_document",
        _blocking(cover_facts_runs.coverage_document, entered, release),
    )
    shown: list[object] = []
    # Patched before the window connects it (a connection keeps the method it was given).
    monkeypatch.setattr(CoverFactsDialog, "_on_coverage", lambda _self, *_args: shown.append(1))
    window = MainWindow(session_factory)
    window.show()
    qtbot.waitExposed(window)
    window.open_cover_facts_dialog()
    dialog = window._cover_facts_dialog
    assert dialog is not None
    qtbot.waitUntil(entered.is_set, timeout=_WAIT_MS)
    parked_before = thread_lifetime.parked_worker_count()

    _delete_without_close(window)

    assert not shiboken6.isValid(window) and not shiboken6.isValid(dialog)
    assert thread_lifetime.parked_worker_count() > parked_before
    release.set()
    _settle_after_release(qtbot, parked_before)
    assert shown == []


def test_a_window_deleted_during_the_albums_thumbnail_reads(
    qtbot: Any, session_factory: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(MainWindow, "_DESTRUCTION_THREAD_WAIT_MS", 50)
    entered, release = threading.Event(), threading.Event()
    monkeypatch.setattr(
        albums_controller,
        "read_thumbnails",
        _blocking(albums_controller.read_thumbnails, entered, release),
    )
    delivered: list[object] = []
    monkeypatch.setattr(
        AlbumThumbnails, "_on_done", lambda _self, lane, result: delivered.append(lane)
    )
    window = MainWindow(session_factory)
    window.resize(1400, 900)
    window.show()
    qtbot.waitExposed(window)
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.library_workspace.albums_view_button.click()
    controller = window.albums_controller
    qtbot.waitUntil(lambda: controller.index is not None, timeout=_WAIT_MS)
    controller.set_filter("all")
    window.albums_view.grid.viewport().update()
    qtbot.waitUntil(entered.is_set, timeout=_WAIT_MS)
    assert controller.thumbnails.busy
    parked_before = thread_lifetime.parked_worker_count()

    _delete_without_close(window)

    assert not shiboken6.isValid(window)
    assert thread_lifetime.parked_worker_count() > parked_before
    release.set()
    _settle_after_release(qtbot, parked_before)
    assert delivered == []


# -- the album index read pauses the collector only on the main thread --------------------------


def test_the_album_index_read_pauses_the_collector_only_on_the_main_thread() -> None:
    assert gc.isenabled()
    with album_index._bulk_allocation():
        assert not gc.isenabled()  # this test runs on the main thread
    assert gc.isenabled()

    seen: list[bool] = []

    def on_a_worker() -> None:
        with album_index._bulk_allocation():
            seen.append(gc.isenabled())

    worker = threading.Thread(target=on_a_worker)
    worker.start()
    worker.join(timeout=10)
    assert seen == [True]
    assert gc.isenabled()
