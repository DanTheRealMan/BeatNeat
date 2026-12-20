"""A deleted MainWindow never destroys a running background thread (0.7.44).

pytest-qt ends a test by closing its windows and calling ``deleteLater``. ``MainWindow`` refuses
the close while a background job (an automatic cover-art lookup) runs, so the deferred delete
used to destroy the window with a still-running ``QThread`` child: the next test that ran the
event loop aborted the process (0xC0000409, "QThread: Destroyed while thread is still running").
v0.7.43 only reordered a test module around it. The window now cancels its jobs, waits a bounded
time for its threads and detaches any thread still running before Qt deletes it, from an event
filter: a Python ``event()`` override would run the deletion with the GIL held, and a thread that
is finishing (``isRunning()`` already false) and needs the GIL would deadlock ``~QThread``.

Before the fix each of these tests aborted the pytest process at the deferred delete.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from pathlib import Path

import pytest
import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, QThread, Signal, Slot
from PySide6.QtWidgets import QPushButton
from tests.ui.test_uat_workflow import _ONE_PIXEL_PNG, _select_and_approve

from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage, CoverArtRelease
from beatneat.ui import thread_lifetime
from beatneat.ui.main_window import MainWindow


class _BlockingWorker(QObject):
    finished = Signal()

    def __init__(self, release: threading.Event, done: threading.Event) -> None:
        super().__init__()
        self._release = release
        self._done = done

    @Slot()
    def run(self) -> None:
        self._release.wait(timeout=10)
        self._done.set()
        self.finished.emit()


def _delete_now(window: MainWindow, qtbot: object, *own: QThread) -> None:
    """What pytest-qt does at the end of a test: close (refused while busy), then delete.

    The window's own queued start-up work runs first, as it does in a test that used the window,
    and finishes: on a loaded computer a start-up read can outlast the short destruction wait and
    be detached too (0.8.61 matrix), which isn't the thread under test. ``own`` are the test's
    threads, left running.
    """

    qtbot.wait(100)  # type: ignore[attr-defined]
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: all(
            thread in own or not thread.isRunning() for thread in window.findChildren(QThread)
        ),
        timeout=10_000,
    )
    window.close()
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _start_blocking_thread(
    window: MainWindow, release: threading.Event, done: threading.Event
) -> tuple[QThread, _BlockingWorker]:
    thread = QThread(window)
    worker = _BlockingWorker(release, done)
    worker.moveToThread(thread)
    worker.finished.connect(thread.quit)
    thread_lifetime.start_worker(thread, worker)  # as every job starts (0.7.95)
    return thread, worker


def test_deleting_a_window_waits_for_a_running_thread(qtbot: object, tmp_path: Path) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    release, done = threading.Event(), threading.Event()
    thread, _worker = _start_blocking_thread(window, release, done)
    assert thread.isRunning()
    threading.Timer(0.3, release.set).start()

    _delete_now(window, qtbot, thread)

    assert not shiboken6.isValid(window)
    assert done.is_set()
    assert thread_lifetime.detached_thread_count() == 0
    qtbot.wait(50)  # type: ignore[attr-defined]


def test_a_thread_that_outlives_the_wait_is_detached_and_reaped(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(MainWindow, "_DESTRUCTION_THREAD_WAIT_MS", 50)
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    release, done = threading.Event(), threading.Event()
    thread, _worker = _start_blocking_thread(window, release, done)

    _delete_now(window, qtbot, thread)

    assert not shiboken6.isValid(window)
    assert not done.is_set() and thread_lifetime.detached_thread_count() == 1
    assert shiboken6.isValid(thread) and thread.parent() is None
    release.set()
    qtbot.waitUntil(lambda: thread_lifetime.detached_thread_count() == 0, timeout=5_000)  # type: ignore[attr-defined]
    assert done.is_set()
    qtbot.wait(50)  # type: ignore[attr-defined]


def test_cancellation_tokens_are_asked_to_stop_before_the_wait(
    qtbot: object, tmp_path: Path
) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))

    class Token:
        cancelled = False

        def request_cancel(self) -> None:
            self.cancelled = True

    token = Token()
    window.scan_controller.job.cancellation = token  # type: ignore[assignment]
    _delete_now(window, qtbot)
    assert token.cancelled is True


def test_a_window_deleted_during_a_cover_art_lookup_does_not_abort(
    qtbot: object, tmp_path: Path
) -> None:
    """The original failure: a running cover-art lookup on a MainWindow that is deleted."""

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-lifetime")
    session_factory = create_session_factory(create_database(seeded.app_paths.database_path))
    with session_factory() as session:
        settings = UserSettingsRepository(session).load()
    settings = UserSettings(**{**settings.model_dump(), "online_lookup_enabled": True})
    entered, release = threading.Event(), threading.Event()
    image_url = "https://coverartarchive.org/release/87654321-4321-4321-8321-cba987654321/front"
    image = CoverArtImage(
        image_id=1,
        image_url=image_url,
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment="Synthetic",
    )

    class SlowArtworkService:
        def discover(self, release_id: str | None, **kwargs: object) -> ArtworkDiscovery:
            entered.set()
            release.wait(timeout=10)
            return ArtworkDiscovery(
                release=CoverArtRelease(
                    release_id=str(release_id),
                    images=(image,),
                    retrieved_at=datetime(2026, 1, 1, tzinfo=UTC),
                    from_cache=False,
                ),
                candidates=(
                    ArtworkCandidate(
                        image=image,
                        thumbnail=ArtworkImageBytes(
                            url=image_url,
                            content_type="image/png",
                            data=_ONE_PIXEL_PNG,
                            width=1,
                            height=1,
                            final_url=image_url,
                        ),
                    ),
                ),
                context_id=str(kwargs.get("context_id")),
            )

    window = MainWindow(
        session_factory,
        user_settings=settings,
        artwork_service_factory=lambda _settings: SlowArtworkService(),
    )
    _select_and_approve(window)
    if window._cover_art_thread is None:  # no automatic lookup: start one explicitly
        lookup = window.findChild(QPushButton, "lookupCoverArtMetadataButton")
        assert lookup is not None and lookup.isEnabled()
        lookup.click()
    assert entered.wait(timeout=5)
    cover_art_thread = window._cover_art_thread
    assert cover_art_thread is not None and cover_art_thread.isRunning()
    threading.Timer(0.3, release.set).start()

    _delete_now(window, qtbot, cover_art_thread)

    assert not shiboken6.isValid(window)
    assert thread_lifetime.detached_thread_count() == 0
    qtbot.wait(100)  # type: ignore[attr-defined]  # the next event loop used to abort here


def test_a_thread_finishing_when_the_window_is_deleted_does_not_deadlock(
    qtbot: object, tmp_path: Path
) -> None:
    """While a thread emits ``finished`` it is neither running nor done; ``~QThread`` waits.

    Here the finishing thread runs Python (a direct ``finished`` slot) and so needs the GIL. A
    release run from an ``event()`` override skipped it and deleted the window with the GIL held:
    two qt shards of the first 0.7.44 matrix hung for their full 90 minutes.
    """

    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.wait(100)  # type: ignore[attr-defined]
    finishing, release, done = threading.Event(), threading.Event(), threading.Event()

    def while_finishing() -> None:  # runs on the worker thread, during QThread's finish
        finishing.set()
        release.wait(timeout=10)
        done.set()

    thread = QThread(window)
    thread.finished.connect(while_finishing, Qt.ConnectionType.DirectConnection)
    thread.start()
    thread.quit()
    assert finishing.wait(timeout=5)
    # Finishing: no longer "running", already "finished", yet not done.
    assert not thread.isRunning() and thread.isFinished() and not thread.wait(0)
    threading.Timer(0.3, release.set).start()

    window.close()
    window.deleteLater()
    qtbot.wait(200)  # type: ignore[attr-defined]  # the deferred delete runs in this loop

    assert not shiboken6.isValid(window)
    assert done.is_set() and thread_lifetime.detached_thread_count() == 0


def test_a_window_deleted_before_its_queued_start_up_work_runs_raises_nothing(
    qtbot: object, tmp_path: Path
) -> None:
    """Single-shot callbacks of a deleted window are cancelled with it (their context object).

    The ribbon's geometry fix, the table's initial selection and the review table's scroll
    restore were queued without a context and ran on deleted widgets ("Internal C++ object
    already deleted" in a later test's event loop).
    """

    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    window.close()
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not shiboken6.isValid(window)
    qtbot.wait(200)  # type: ignore[attr-defined]  # pytest-qt fails on any exception here
