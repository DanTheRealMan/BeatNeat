"""Part N (0.8.20): Review's Approve and Apply never block the window, and the activity strip
shows the desktop's jobs.

Approve or Approve & Apply in the Review pane could stop the window responding while it
worked, with no on-screen indication of what the system was doing, and the Activity window
at the bottom of the screen showed no activity. The causes: each Apply walked the whole
recovery folder first (80,144 files on a NAS; a plain walk took 323 s) and read the whole
Review queue on the GUI thread for the album cohort of a cover it was not writing; the
COMPLETED event of an Apply that renamed its file was refused ("Workflow transition scope
does not match its operation").
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox, QPushButton, QWidget
from tests.ui.lazy_pages import build_page

import beatneat.application.album_artwork_cohort as cohort_module
import beatneat.application.metadata_mutation as mutation_module
import beatneat.application.recovery_capacity as capacity_module
from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationReceipt
from beatneat.application.metadata_mutation import MetadataMutationReceipt
from beatneat.application.recovery_capacity import measure_recovery_usage
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.ui import messages_review
from beatneat.ui.activity_strip import ActivityStripJobs, running_line
from beatneat.ui.home_workspace import RunningJob
from beatneat.ui.job_choices import answer_with
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.review_keys import KEYS_HINT
from beatneat.ui.review_progress import backing_up_step

_WAIT_MS = 60_000
# The longest the event loop may stand still while an Approve & Apply runs. The injected backup
# alone takes 3 s; anything on the GUI thread that waited for it would stall longer than this.
_MAX_STALL_SECONDS = 2.5


@pytest.fixture
def released_walks() -> Iterator[threading.Event]:
    """Released when the test ends: a slowed walk of the recovery folder never outlives it."""

    release = threading.Event()
    yield release
    release.set()


def _seeded(
    tmp_path: Path, name: str, **settings: object
) -> tuple[UatSeedResult, SessionFactory, UserSettings]:
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    factory = create_session_factory(create_database(seeded.app_paths.database_path))
    with factory() as session:
        saved = UserSettingsRepository(session).load()
    # Standardized paths: the seeded proposal's Apply renames and moves the file (the case
    # whose COMPLETED event production lost).
    user_settings = UserSettings(
        **{**saved.model_dump(), "path_update_mode": "standardized", **settings}
    )
    with factory.begin() as session:
        UserSettingsRepository(session).save(user_settings)
    return seeded, factory, user_settings


def _desktop_window(qtbot: Any, factory: SessionFactory, settings: UserSettings) -> MainWindow:
    """The window as the desktop application builds it: reads and jobs off the GUI thread."""

    window = MainWindow(factory, user_settings=settings, defer_startup_work=True)
    qtbot.addWidget(window)
    window.resize(1366, 768)
    window.show()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    qtbot.waitUntil(lambda: window.review_page.review_model.rowCount() == 1, timeout=_WAIT_MS)
    qtbot.waitUntil(
        lambda: not window._has_active_job(ignore_identification=True), timeout=_WAIT_MS
    )
    window.review_page.review_table.selectRow(0)
    # 0.8.33: the selected row's proposal is read off the GUI thread.
    qtbot.waitUntil(
        lambda: not window.review_selection_controller.selection_pending,
        timeout=_WAIT_MS,
    )
    return window


def _accept_confirmations(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes
    )


class _Ticks:
    """A 20 ms timer on the GUI thread: its gaps are how long the event loop stood still."""

    def __init__(self, sample: Any) -> None:
        self.times: list[float] = []
        self.samples: list[Any] = []
        self._sample = sample
        self.timer = QTimer()
        self.timer.setInterval(20)
        self.timer.timeout.connect(self._tick)

    def _tick(self) -> None:
        self.times.append(time.monotonic())
        self.samples.append(self._sample())

    def start(self) -> float:
        started = time.monotonic()
        self.times.append(started)
        self.timer.start()
        return started

    def longest_stall(self) -> float:
        return max(
            (later - earlier for earlier, later in zip(self.times, self.times[1:], strict=False)),
            default=0.0,
        )


def test_approve_and_apply_keeps_the_window_responsive_through_a_slow_recovery_folder(
    qtbot: Any,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    released_walks: threading.Event,
) -> None:
    seeded, factory, settings = _seeded(tmp_path, "responsive")
    _accept_confirmations(monkeypatch)
    window = _desktop_window(qtbot, factory, settings)
    # The recovery folder's figures, as the window's background usage walk leaves them.
    measure_recovery_usage(seeded.backup_directory)

    # From now on a walk of the recovery folder takes minutes (production: 323 s), and the
    # backup copy to it takes 3 s.
    walks: list[str] = []
    backups: list[str] = []
    real_walk = capacity_module._walk
    real_backup = mutation_module._create_or_reuse_verified_backup

    def minutes_long_walk(folder: Path, cancelled: Any) -> tuple[int, int]:
        walks.append(threading.current_thread().name)
        released_walks.wait(300)
        return real_walk(folder, cancelled)

    def slow_backup(**kwargs: Any) -> None:
        backups.append(threading.current_thread().name)
        time.sleep(3.0)
        real_backup(**kwargs)

    monkeypatch.setattr(capacity_module, "_walk", minutes_long_walk)
    monkeypatch.setattr(mutation_module, "_create_or_reuse_verified_backup", slow_backup)

    page = window.review_page

    def sample() -> tuple[bool, str, bool, bool, str]:
        return (
            page.review_progress.busy,
            page.review_progress.text(),
            page.approve_button.isEnabled(),
            page.approve_and_apply_button.isEnabled(),
            window.job_surface_controller.strip_jobs.text(),
        )

    ticks = _Ticks(sample)
    button = window.findChild(QPushButton, "approveAndApplyChangesButton")
    assert button is not None and button.isEnabled()
    store = FileTransactionEventStore(factory)
    started = ticks.start()
    button.click()
    clicked = time.monotonic() - started
    qtbot.waitUntil(
        lambda: (
            any(event.event_type == "COMMITTED" for event in store.list_recent(limit=5))
            and not window.review_apply_controller.busy()
        ),
        timeout=_WAIT_MS,
    )
    qtbot.wait(800)
    ticks.timer.stop()

    # The click returned at once, and the event loop kept running through the 3 s backup.
    assert clicked < _MAX_STALL_SECONDS
    assert backups and backups[0] != threading.main_thread().name
    assert ticks.longest_stall() < _MAX_STALL_SECONDS, ticks.longest_stall()
    # The capacity check answered from the recent figures: no walk ran before the write.
    assert all(name != threading.main_thread().name for name in walks)
    # While it ran, Review named the step and held the row's decisions; the strip showed it.
    busy = [entry for entry in ticks.samples if entry[0]]
    assert busy
    assert any(backing_up_step(1) in entry[1] for entry in busy)
    assert all(not entry[2] and not entry[3] for entry in busy)
    assert any("Writing tags" in entry[4] or "Checking files" in entry[4] for entry in busy)
    assert window.job_surface_controller.strip_jobs.text().startswith("Finished ")
    assert "Wrote 1 track" in window.job_surface_controller.strip_jobs.text()
    assert not page.review_progress.busy
    # The rename's COMPLETED event reached Activity, under the scope its STARTED named.
    events = [
        event
        for event in WorkflowActivityEventStore(factory).list_recent(limit=20)
        if event.operation_kind == "metadata_apply"
    ]
    assert [event.event_type for event in reversed(events)] == ["STARTED", "COMPLETED"]
    assert events[0].source_path == events[1].source_path == str(seeded.source_path)
    assert "written to" in events[0].message
    assert not seeded.source_path.exists()


def test_cancel_during_an_applys_checks_writes_nothing(
    qtbot: Any,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    released_walks: threading.Event,
) -> None:
    # Every check walks the recovery folder: the checks take as long as the walk.
    seeded, factory, settings = _seeded(tmp_path, "stop", recovery_usage_check="walk_every_check")
    original = seeded.source_path.read_bytes()
    _accept_confirmations(monkeypatch)
    window = _desktop_window(qtbot, factory, settings)
    walking = threading.Event()
    real_walk = capacity_module._walk

    def held_walk(folder: Path, cancelled: Any) -> tuple[int, int]:
        walking.set()
        released_walks.wait(300)
        return real_walk(folder, cancelled)

    monkeypatch.setattr(capacity_module, "_walk", held_walk)
    window.review_page.approve_and_apply_button.click()
    qtbot.waitUntil(walking.is_set, timeout=_WAIT_MS)
    line = window.review_page.review_progress
    qtbot.waitUntil(lambda: line.cancel_button.isVisible(), timeout=_WAIT_MS)
    # 0.8.61: Cancel (no Stop) asks first.
    assert line.cancel_button.text() == "Cancel…"
    with answer_with(cancel=True) as asked:
        line.cancel_button.click()
    assert asked and asked[-1].title.startswith("Cancel: ")
    assert "Cancelling" in line.text()
    released_walks.set()
    qtbot.waitUntil(lambda: not window.review_apply_controller.busy(), timeout=_WAIT_MS)

    assert seeded.source_path.read_bytes() == original
    assert FileTransactionEventStore(factory).list_recent(limit=5) == ()
    assert "cancelled before writing" in window.review_page.review_action_status.text()
    assert not line.busy
    events = WorkflowActivityEventStore(factory).list_recent(limit=5)
    assert events[0].operation_kind == "metadata_apply"
    assert events[0].event_type == "CANCELLED"


def test_an_apply_without_a_cover_never_reads_the_album_cohort(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _seeded_result, factory, settings = _seeded(tmp_path, "cohort")
    _accept_confirmations(monkeypatch)
    resolved: list[str] = []
    real_resolve = cohort_module.AlbumArtworkCohortService.resolve

    def resolve(self: Any, *args: Any, **kwargs: Any) -> Any:
        resolved.append(threading.current_thread().name)
        return real_resolve(self, *args, **kwargs)

    monkeypatch.setattr(cohort_module.AlbumArtworkCohortService, "resolve", resolve)
    window = _desktop_window(qtbot, factory, settings)
    window.review_page.approve_and_apply_button.click()
    qtbot.waitUntil(
        lambda: (
            bool(FileTransactionEventStore(factory).list_recent(limit=1))
            and not window.review_apply_controller.busy()
        ),
        timeout=_WAIT_MS,
    )

    # It read the whole Review queue on the GUI thread before every confirmation (about 7 s
    # warm on production's data), even with no cover to write.
    assert resolved == []


def test_an_operations_events_keep_the_scope_its_started_event_named(
    qtbot: Any, tmp_path: Path
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    operation = window._record_workflow_activity(
        operation_kind="metadata_apply",
        event_type="STARTED",
        source_path=tmp_path / "AeroSmith and  Led Zeppelin - Sweet Emotion (Rare Live).mp3",
        message="Preparing.",
        refresh_views=False,
    )
    window._record_workflow_activity(
        operation_kind="metadata_apply",
        event_type="COMPLETED",
        source_path=tmp_path / "Aerosmith - Sweet Emotion.mp3",
        message="Done; written to the new name.",
        operation_id=operation,
    )

    events = WorkflowActivityEventStore(factory).list_recent(limit=5)
    assert [event.event_type for event in events] == ["COMPLETED", "STARTED"]
    assert events[0].source_path == events[1].source_path
    assert "Recording in Activity failed" not in window.review_page.review_action_status.toolTip()
    window.close()


# -- the activity strip ----------------------------------------------------------------------


def test_the_activity_strip_names_the_running_jobs_and_what_finished(qtbot: Any) -> None:
    jobs: list[RunningJob] = []
    opened: list[bool] = []
    strip = ActivityStripJobs(
        lambda: tuple(jobs),
        open_activity=lambda: opened.append(True),
        clock=lambda: datetime(2026, 11, 14, 4, 51),
    )
    qtbot.addWidget(strip.label)
    assert strip.timer.isActive()
    strip.refresh()
    assert strip.label.isHidden()

    jobs[:] = [
        RunningJob("Writing tags", backing_up_step(1)),
        RunningJob("Syncing Plex"),
    ]
    strip.refresh()
    assert strip.text() == (
        "Writing tags · Backing up 1 file to the recovery folder… · 1 more: Syncing Plex"
    )
    # The completion message comes while the write's thread is still ending: it stands.
    jobs[:] = [RunningJob("Writing tags", "Recording the result…")]
    strip.refresh()
    strip.finished("Wrote 1 track.", "Aerosmith - Sweet Emotion.mp3 · verified backup kept")
    strip.refresh()
    assert strip.text().startswith("Finished 04:51 · Wrote 1 track")
    jobs[:] = []
    strip.refresh()
    assert strip.text() == (
        "Finished 04:51 · Wrote 1 track · Aerosmith - Sweet Emotion.mp3 · verified backup kept"
    )
    # A job that ends without a completion message (a failure has its banner) is still named.
    jobs[:] = [RunningJob("Moving files to the Recycle Bin")]
    strip.refresh()
    jobs[:] = []
    strip.refresh()
    assert strip.text() == "Last activity 04:51 · Moving files to the Recycle Bin"

    strip.shutdown()
    assert not strip.timer.isActive()


def test_running_line_counts_a_batch() -> None:
    assert running_line(()) == ""
    assert running_line((RunningJob("Renaming files", "", 2, 5),)) == "Renaming files · 2 of 5"


@pytest.mark.parametrize(
    ("detail", "rest"),
    [
        ("Applying Review changes · 0 of 1 tracks done", " · 0 of 1 tracks done"),
        ("Applying Review changes", ""),
        ("Applying Review changes now · 3 files", " · Applying Review changes now · 3 files"),
        ("2 of 5 files done", " · 2 of 5 files done"),
    ],
)
def test_the_strip_names_a_servers_job_once(detail: str, rest: str) -> None:
    """0.9.13: the server's line starts with the job's name, and the strip said it twice."""

    job = RunningJob("Applying Review changes", detail)
    assert running_line((job,)) == f"Applying Review changes{rest}"


def test_the_strip_follows_the_windows_jobs_and_stops_when_it_closes(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    build_page(window, Workspace.TOOLS)  # 0.8.x: built when it is first opened
    strip = window.job_surface_controller.strip_jobs
    assert strip.label.objectName() == "activityStripJobs"
    assert strip.label.parent() is not None
    assert strip.timer.isActive()
    # Every job the brief names is one the strip lists (MainWindow.job_thread keys).
    from beatneat.ui.shell_wiring import _JOBS

    keys = {key for key, _label in _JOBS}
    assert {
        "review_approval",
        "file_preflight",
        "file_mutation",
        "artwork_mutation",
        "filename_mutation",
        "library_delete",
        "auto_deduplicate",
        "plex_sync",
    } <= keys
    # The writes that run outside the window's job threads are listed too.
    monkeypatch.setattr(type(window.tools_workspace), "writing", property(lambda _self: True))
    assert "Writing a tool's changes" in [job.label for job in window.shell.running_jobs()]
    monkeypatch.undo()  # closing waits for a tool's write
    window.close()
    assert not strip.timer.isActive()


# -- the keys ------------------------------------------------------------------------------


def test_reviews_keys_are_one_line_in_the_activity_strip(qtbot: Any, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.resize(1366, 768)
    window.show()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    qtbot.wait(100)
    workspace = window.review_workspace
    # 0.8.58 (option D): no key-hint block in Review. 0.8.65: no line of keys in the activity
    # strip either; the first time Review opens it says once to press ? (each decision's tooltip
    # names its key).
    assert workspace.findChild(QWidget, "reviewKeyHints") is None
    assert workspace.apply_panel.isAncestorOf(workspace.apply_bar)
    line = window.job_surface_controller.review_keys_line
    assert line.isVisible() and not workspace.isAncestorOf(line)
    assert line.text() == KEYS_HINT
    assert line.height() <= 2 * line.fontMetrics().height() + 8
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    assert not line.isVisible()
    window.close()


@pytest.mark.parametrize("bulk", [False, True])
def test_apply_completion_undo_remembers_its_own_transaction(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bulk: bool
) -> None:
    seeded, factory, settings = _seeded(tmp_path, "exact-undo")
    window = _desktop_window(qtbot, factory, settings)
    controller = window.review_apply_controller
    undo_actions = []
    changes = Mock()
    monkeypatch.setattr(window, "queue_media_server_refresh", Mock())
    monkeypatch.setattr(window.plex_sync_controller, "queue_automatic_plex_sync", Mock())
    monkeypatch.setattr(controller, "_publish_apply_rows", Mock())
    monkeypatch.setattr(
        window.shell, "announce", lambda *args, **kwargs: undo_actions.append(kwargs["undo"])
    )
    monkeypatch.setattr(window.track_menu_controller, "server_change_blocker", lambda _kind: None)
    holder = SimpleNamespace(holder="synthetic-writer")
    monkeypatch.setattr(window.writer_lease_controller, "tool_server_holder", lambda: holder)
    monkeypatch.setattr(window.writer_lease_controller, "review_request_blocker", lambda: "")
    monkeypatch.setattr(controller, "_server_changes", lambda: changes)
    monkeypatch.setattr(
        "beatneat.ui.review_apply_controller.confirm_write", lambda *_a, **_options: True
    )

    controller._file_mutation_action = "bulk_apply" if bulk else "apply"
    for operation_id in ("older", "newer"):
        source = seeded.source_path.with_name(f"{operation_id}.mp3")
        member = Mock(
            spec=MetadataMutationReceipt,
            operation_id=operation_id,
            source_path=source,
            target_path=source,
            backup_path=source.with_suffix(".backup"),
        )
        member.manifest.managed_values.lyrics = None
        member.manifest.playlist_edits = ()
        member.manifest.companions = ()
        receipt = member
        if bulk:
            receipt = Mock(
                spec=BulkMetadataMutationReceipt,
                operation_id=operation_id,
                member_receipts=(member,),
            )
            receipt.plan.companions = ()
            receipt.plan.playlist_edits = ()
        controller._on_file_mutation_finished(receipt)

    undo_actions[0]()
    if not bulk:
        # One song: another change followed, so the older message undoes nothing and says where
        # to look. The newest one undoes its own change.
        changes.undo.assert_not_called()
        status = window.review_page.review_action_status.text()
        assert status == messages_review.UNDO_UNAVAILABLE()
        monkeypatch.setattr("beatneat.db.full_auto_runs.latest", lambda *_a, **_o: ("newer", None))
        undo_actions[1]()
        qtbot.waitUntil(lambda: changes.undo.called, timeout=10_000)
    undone = "older" if bulk else "newer"
    changes.undo.assert_called_once_with(
        "review.bulk_undo" if bulk else "review.undo",
        undone,
        (seeded.source_path.with_name(f"{undone}.mp3"),),
        holder,
        navidrome_write_now=False,
    )
