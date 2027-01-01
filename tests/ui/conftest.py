"""Qt hygiene shared by the desktop tests."""

from __future__ import annotations

import gc
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from functools import cache
from typing import TYPE_CHECKING

import pytest
import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, QThread
from PySide6.QtGui import QFontDatabase, QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QListWidget, QStyleFactory, QWidget
from sqlalchemy import event

from beatneat.ui import thread_lifetime
from beatneat.ui.appearance import set_application_style_sheet
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.theme_restyle import key_style

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow

# 0.9.9: Qt keeps the first thread that uses it as its main thread for the whole process. A test
# without a window whose worker thread read a picture first (the folder pictures in
# test_kodi_album_cover_visibility) took that place, and the first window a later test closed then
# waited forever for a thread that had ended. The program itself makes its QApplication first.
QThread.currentThread()


@pytest.fixture(scope="session")
def qapp(qapp: QApplication) -> QApplication:
    """Give a fontless offscreen platform the same fonts loaded by desktop startup.

    Without a font, Qt measures every glyph as a square until an unrelated test
    registers the fonts. Layout, pointer and keyboard tests then depend on order.
    """

    if qapp.platformName() == "offscreen" and not QFontDatabase.families():
        assert register_bundled_fonts().complete
    return qapp


@pytest.fixture(scope="module")
def _search_window(
    qapp: QApplication, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[Callable[[], MainWindow]]:
    """Build lazily, inside the first query's database, network and credential fixtures."""

    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.ui.main_window import MainWindow

    with ExitStack() as cleanup:

        @cache
        def open_window() -> MainWindow:
            engine = create_database(tmp_path_factory.mktemp("search") / "inventory.sqlite3")
            cleanup.callback(engine.dispose)
            window = MainWindow(create_session_factory(engine))
            cleanup.callback(window.deleteLater)
            cleanup.callback(window.close)

            # Queries use the window's index. Never share a writable store between cases.
            @event.listens_for(engine, "checkout")
            def read_only(connection, _record, _proxy):
                connection.execute("PRAGMA query_only = ON")

            return window

        yield open_window


@pytest.fixture
def settings_search(_search_window: Callable[[], MainWindow]) -> tuple[QLineEdit, QListWidget]:
    """Only for lookups. Editing and saving settings still require independent windows."""

    window = _search_window()
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None
    search.setText("")
    assert not search.text() and results.count() == 0 and results.currentRow() == -1
    return search, results


@pytest.fixture(autouse=True)
def genre_reads_open() -> None:
    """0.8.63: a test starts with the genre reads open, whatever window an earlier test closed.

    Closing a window ends the process-wide genre worker until a window opens Analytics again
    (``reads.close_worker``, ``reopen_worker``). A test that reads a figure without a window then
    met "The window closed; the genre figure was not read." when any earlier test of its shard had
    closed one: test_the_folded_other_opens_exactly_the_folded_genres in CI's qt-1.
    """

    reads = sys.modules.get("beatneat.application.genre_history.reads")
    if reads is not None:
        reads.reopen_worker()


@pytest.fixture(autouse=True)
def no_plex_watermark_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    """0.8.37 (part LA): a desktop write's Plex watermark read never resolves a real credential
    or reaches a server in a test (a test that needs one sets its own reader)."""

    from beatneat.ui import plex_sync_controller

    monkeypatch.setattr(plex_sync_controller, "track_watermark_reader", lambda _settings: _none)


def _none() -> None:
    return None


@pytest.fixture(autouse=True)
def delete_windows_closed_by_earlier_tests() -> None:
    """Destroy the widgets earlier tests closed before this test starts (0.7.47).

    pytest-qt closes each test's widgets and calls ``deleteLater()``, but a deferred delete only
    runs when an event loop processes it, so closed main windows piled up for the whole serial
    Qt shard. An application-wide ``setStyleSheet()`` repolishes every live widget, so a theme or
    settings test late in a shard grew to minutes: 135 s for
    ``test_saving_verified_plex_setup_persists_restart_readiness_and_edits_revoke_it`` after 27
    earlier tests at v0.7.45, past the 180 s shard timeout under coverage, once new tests moved
    it there.

    0.7.95: first the running threads of those widgets are released (waited for, else detached;
    ``ui.thread_lifetime``). A test that failed while its job still ran (a wait that timed out)
    left a dialog whose ``QThread`` was running; the dialogs refuse to close while busy and have
    no destruction guard of their own (``MainWindow`` has one, and covers the dialogs it parents),
    so deleting the dialog here destroyed a running thread and aborted the whole shard
    ("Fatal Python error: Aborted", qt-3 of the v0.7.94 CI run): one failure lost the shard's
    every result and its coverage.

    0.8.x: then the garbage cycles earlier tests left are collected here, on the GUI thread. Left
    alone, Python's collector runs in whichever thread allocates when its threshold trips. That
    can be a test's worker thread, and the wrappers of an earlier test's widgets were then
    destroyed off the GUI thread. On Linux CI, a dialog test with a worker that ran right after a
    settings test (test_v0766_duplicate_albums_dialog, test_v0768_broken_albums_latest_removal)
    crashed in pytest-qt's event processing ("Fatal Python error: Segmentation fault"): in the
    v0.8.7 and v0.8.9 tag runs, and in two Qt shards at once in v0.8.11's first CI run.
    """

    _destroy_closed_widgets()


@pytest.fixture(scope="session", autouse=True)
def end_with_no_thread_running() -> Iterator[None]:
    """0.8.63: the last test's widgets are destroyed too, and their threads waited for.

    ``delete_windows_closed_by_earlier_tests`` runs before a test, so nothing released what the
    last one left running. A read that ended while the interpreter was shutting down reported to
    a worker that was already deleted ("Signal source has been deleted"), and once printing that
    ended the process ("_enter_buffered_busy", exit code 127): test_v08xl_library_refresh.py,
    with every test passed.
    """

    yield
    _destroy_closed_widgets()
    # A thread set aside because it outlasted that wait (its owner is gone already).
    deadline = time.monotonic() + _EARLIER_THREAD_WAIT_MS / 1000
    while thread_lifetime.running_detached_threads() and time.monotonic() < deadline:
        time.sleep(0.05)


def _destroy_closed_widgets() -> None:
    if QCoreApplication.instance() is not None:
        _release_running_threads_of_earlier_widgets()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        gc.collect()


@pytest.fixture(autouse=True)
def restore_the_application_style_sheet() -> Iterator[None]:
    """Give every test back the application style sheet it started with (0.8.x).

    A test that applied a theme to the running application left that application-wide style
    sheet behind for the rest of its shard. ``test_settings_profile_import_previews_and_``
    ``preserves_machine_local_values`` imports a Daylight profile, for example. Every later window
    then styled each of its thousands of widgets through it. In the v0.8.10 matrix, each later
    test that opened a window took about 10 s longer; qt-3 took 62 min against 18-20 min for the
    other Qt shards, and CI's slowest Qt shard about 55 min against 17.
    """

    application = QApplication.instance()
    before = application.styleSheet() if isinstance(application, QApplication) else ""
    keyed_before = isinstance(application, QApplication) and key_style(application) is not None
    style_before = application.style().name() if isinstance(application, QApplication) else ""
    yield
    application = QApplication.instance()
    # 0.8.35 (part QA): a window built by build_main_window keys its widgets for the theme and
    # Text size in use; a test that switched them leaves the starting keys behind.
    style = key_style(application) if isinstance(application, QApplication) else None
    if style is not None:
        style.keys = style.base_keys
    if style is not None and not keyed_before and isinstance(application, QApplication):
        # The application's own style again (the key style is a QProxyStyle): with a proxy
        # style left in place, a later test's Albums classification ended the process
        # (test_v0833b_responsive_shell.py, exit code 127; for 0.8.36).
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        original = QStyleFactory.create(style_before)
        if original is not None:
            application.setStyle(original)
    if not isinstance(application, QApplication) or application.styleSheet() == before:
        return
    # Delete the windows pytest-qt just closed first, so the restore repolishes none of them.
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    # 0.8.34: cleared, then set (each widget polished once, not once per styled ancestor).
    set_application_style_sheet(application, before)


_EARLIER_THREAD_WAIT_MS = 30_000


def _release_running_threads_of_earlier_widgets() -> None:
    """Release the running threads below every top-level widget (an earlier test's: autouse
    fixtures run before the test creates its own widgets)."""

    if not isinstance(QCoreApplication.instance(), QApplication):
        return
    for widget in QApplication.topLevelWidgets():
        if not shiboken6.isValid(widget):
            continue
        if any(thread.isRunning() for thread in widget.findChildren(QThread)):
            # The widget's job objects (a worker belonging to a thread that has to be detached
            # is parked with it, never deleted across threads).
            workers = [value for value in vars(widget).values() if isinstance(value, QObject)]
            thread_lifetime.release_threads_before_destruction(
                widget, workers=workers, wait_ms=_EARLIER_THREAD_WAIT_MS
            )


@pytest.fixture(autouse=True)
def release_keyboard_modifiers_after_each_test() -> Iterator[None]:
    """Leave no keyboard modifier "held" for the next test (0.7.72).

    A simulated key event sets the application's modifier state
    (``QGuiApplication.keyboardModifiers()``) to its own modifiers, and on the offscreen platform
    nothing resets it: after ``qtbot.keyClick(control, Key_F1, ShiftModifier)``
    (``test_shift_f1_on_a_setting_shows_its_details``) every later ``QTableView.selectRow()`` in
    the process behaved as Shift+click and extended the selection from a stale anchor, selecting
    nothing (``test_a_stale_decision_is_shown_listed_first_reconciled_and_revoked`` failed when
    the duration-balanced shards first put the two tests in one process). A spontaneous key
    release without modifiers resets it.
    """

    yield
    if QCoreApplication.instance() is None:
        return
    if QGuiApplication.keyboardModifiers() == Qt.KeyboardModifier.NoModifier:
        return
    widget = QWidget()
    try:
        QTest.keyRelease(widget, Qt.Key.Key_Shift)
    finally:
        widget.deleteLater()


@pytest.fixture(autouse=True)
def release_mouse_buttons_after_each_test() -> Iterator[None]:
    """A double click can leave a button held offscreen and pause later Activity refreshes."""

    yield
    if not isinstance(QApplication.instance(), QApplication):
        return
    held = QGuiApplication.mouseButtons()
    if held == Qt.MouseButton.NoButton:
        return
    widget = QWidget()
    try:
        for button in held:
            QTest.mouseRelease(widget, button)
    finally:
        widget.deleteLater()
