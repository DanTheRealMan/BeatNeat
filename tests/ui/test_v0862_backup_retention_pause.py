"""0.8.62: the retention dry run has Start, Pause, Continue and Cancel; a Pause survives a restart.

Every long-running operation has Start, Pause, Continue and Cancel, and Pause
keeps the progress on disk. Review eligible backups (the retention dry run) reads the transaction
journal, then checks each backup folder of one page; on the production snapshot the journal read
alone took 17-20 s. A Pause holds before the next folder and keeps the folders checked and those
left; after a restart, Review eligible backups asks Continue or Start over, and Continue reads the
journal again and checks only the folders left, giving the same plan as a dry run that never
paused. The prune that follows still asks for its confirmation. Synthetic backup folders and a
temporary database; the journal is replaced by fixed transactions; races use events, not sleeps.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtGui import QCloseEvent

from beatneat.application import backup_retention
from beatneat.application.backup_retention import (
    BackupRetentionService,
    BackupTransactionState,
)
from beatneat.application.job_checkpoints import JobCheckpointStore
from beatneat.config import UserSettings
from beatneat.db.engine import (
    SessionFactory,
    create_database,
    create_session_factory,
    database_path_of,
)
from beatneat.ui.backup_controls import RETENTION_JOB_KEY
from beatneat.ui.job_choices import answer_with
from beatneat.ui.main_window import MainWindow
from beatneat.ui.write_dialog import WriteConfirmationDialog

_WAIT_MS = 30_000
FILES_EACH = 2
TRANSACTIONS = 6
RETENTION_DAYS = 30


class _Library:
    """A temporary database, a backup folder of ``TRANSACTIONS`` applies each undone long ago
    (oldest first, ``FILES_EACH`` files each) and the journal naming them."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = tmp_path / "backups"
        self.root.mkdir()
        self.factory: SessionFactory = create_session_factory(
            create_database(tmp_path / "inventory.sqlite3")
        )
        self.folders: list[Path] = []
        states = []
        start = datetime.now(UTC) - timedelta(days=200)
        for index in range(TRANSACTIONS):
            operation = f"{index + 1:032x}"
            folder = self.root / operation
            folder.mkdir()
            for number in range(FILES_EACH):
                (folder / f"backup-{number}.mp3").write_bytes(b"before" * (index + 1))
            self.folders.append(folder)
            occurred = start + timedelta(hours=index)
            states.append(
                BackupTransactionState(operation, None, "file_apply", "COMMITTED", occurred, folder)
            )
            # Undone: the apply's backup is no longer needed for Undo.
            states.append(
                BackupTransactionState(
                    f"{index + 1 + 10**6:032x}",
                    operation,
                    "file_undo",
                    "COMMITTED",
                    occurred,
                    folder,
                )
            )
        self.states = tuple(states)
        monkeypatch.setattr(BackupRetentionService, "_load_states", lambda _self: self.states)
        self.specs: list[Any] = []

        def confirm(_parent: object, spec: object) -> bool:
            self.specs.append(spec)
            return False  # the prune is not under test: only the dry run that leads to it

        monkeypatch.setattr(WriteConfirmationDialog, "confirm", staticmethod(confirm))

    def window(self, qtbot: Any) -> MainWindow:
        window = MainWindow(
            self.factory,
            user_settings=UserSettings(
                backup_directory=str(self.root), backup_retention_days=RETENTION_DAYS
            ),
            defer_startup_work=True,
        )
        qtbot.addWidget(window)
        return window

    def checkpoint(self) -> Any:
        return JobCheckpointStore.beside(database_path_of(self.factory)).load(RETENTION_JOB_KEY)

    def uninterrupted(self) -> list[Path]:
        """The page a dry run that never paused plans."""

        plan = BackupRetentionService(self.factory).preview(
            backup_root=self.root, retention_days=RETENTION_DAYS
        )
        return [entry.path for entry in plan.entries]


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Library:
    return _Library(tmp_path, monkeypatch)


class _Scans:
    """The folders the dry run checks, held before the one at ``at`` (0-based) until let go."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, at: int) -> None:
        self.at = at
        self.calls = 0
        self.scanned: list[Path] = []
        self.reached = threading.Event()
        self.go = threading.Event()
        real = backup_retention._scan_operation_directory

        def gated(path: Path) -> Any:
            if self.calls == self.at:
                self.reached.set()
                assert self.go.wait(20)
            self.calls += 1
            self.scanned.append(path)
            return real(path)

        monkeypatch.setattr(backup_retention, "_scan_operation_directory", gated)


def _idle(qtbot: Any, window: MainWindow) -> None:
    runner = window.backup_controls._backup_plan_runner
    qtbot.waitUntil(lambda: not runner.busy, timeout=_WAIT_MS)
    qtbot.wait(20)


def _pause_after_three(qtbot: Any, window: MainWindow, scans: _Scans) -> None:
    controls = window.backup_controls
    controls._review_backup_retention()
    qtbot.waitUntil(scans.reached.is_set, timeout=_WAIT_MS)
    job = controls.retention_job
    assert job.state == "running" and job.can_pause() and job.pause()
    scans.go.set()
    qtbot.waitUntil(lambda: job.state == "stopped", timeout=_WAIT_MS)
    _idle(qtbot, window)


def test_a_paused_dry_run_survives_a_restart_and_continue_checks_only_the_rest(
    qtbot: Any, library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    scans = _Scans(monkeypatch, at=2)
    window = library.window(qtbot)
    _pause_after_three(qtbot, window, scans)

    # Asked while the third folder was being checked, it paused before the fourth: three
    # checked, three left, nothing asked and nothing removed.
    job = window.backup_controls.retention_job
    assert library.specs == []
    assert scans.scanned == library.folders[:3]
    assert all(folder.exists() for folder in library.folders)
    saved = library.checkpoint()
    assert saved is not None and saved.details["stage"] == "retention"
    assert saved.unit == "backup folders" and saved.details["retention_days"] == RETENTION_DAYS
    assert [Path(item) for item in saved.remaining] == library.folders[3:]
    assert [item["path"] for item in saved.details["scanned"]] == [
        str(folder) for folder in library.folders[:3]
    ]
    assert "3 of 6 backup folders done" in job.line()
    assert job.can_continue() and job.can_cancel()
    assert window.settings_controls.backup_retention_status.text().startswith(
        "Review eligible backups paused · 3 of 6 backup folders checked"
    )

    # A restart: the new window shows the dry run paused at its position.
    scans.at = -1
    scans.scanned.clear()
    again = library.window(qtbot)
    restored = again.backup_controls.retention_job
    assert restored.state == "stopped" and restored.can_continue()
    assert "3 of 6 backup folders done" in restored.line()

    with answer_with(start="continue") as asked:
        again.backup_controls._review_backup_retention()
    assert asked[-1].continue_label == "Continue from 3 of 6 backup folders"
    qtbot.waitUntil(lambda: bool(library.specs), timeout=_WAIT_MS)
    _idle(qtbot, again)

    # Continue checked only the three folders left, and its plan is the one a dry run that
    # never paused gives: the prune's confirmation names all six.
    assert scans.scanned == library.folders[3:]
    spec = library.specs[0]
    assert spec.changes[0].startswith("Delete 6 transaction directories · 12 files")
    assert library.uninterrupted() == library.folders
    assert library.checkpoint() is None
    assert not restored.can_continue()
    assert all(folder.exists() for folder in library.folders)


def test_cancel_of_a_restored_dry_run_removes_its_checkpoint(
    qtbot: Any, library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    scans = _Scans(monkeypatch, at=2)
    window = library.window(qtbot)
    _pause_after_three(qtbot, window, scans)

    again = library.window(qtbot)
    job = again.backup_controls.retention_job
    assert job.state == "stopped"
    assert job.cancel()
    assert job.state == "idle" and not job.can_continue()
    assert library.checkpoint() is None
    # The next Start asks nothing and checks every folder again.
    scans.at = -1
    scans.scanned.clear()
    with answer_with(start="ask") as asked:
        again.backup_controls._review_backup_retention()
        qtbot.waitUntil(lambda: bool(library.specs), timeout=_WAIT_MS)
        _idle(qtbot, again)
    assert asked == []
    assert scans.scanned == library.folders


def test_start_over_discards_the_paused_dry_run(
    qtbot: Any, library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    scans = _Scans(monkeypatch, at=2)
    window = library.window(qtbot)
    _pause_after_three(qtbot, window, scans)

    scans.at = -1
    scans.scanned.clear()
    with answer_with(start="start_over"):
        window.backup_controls._review_backup_retention()
    qtbot.waitUntil(lambda: bool(library.specs), timeout=_WAIT_MS)
    _idle(qtbot, window)
    assert scans.scanned == library.folders
    assert library.checkpoint() is None


def test_a_cancel_during_the_dry_run_forgets_it(
    qtbot: Any, library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    scans = _Scans(monkeypatch, at=2)
    window = library.window(qtbot)
    controls = window.backup_controls
    controls._review_backup_retention()
    qtbot.waitUntil(scans.reached.is_set, timeout=_WAIT_MS)
    job = controls.retention_job
    assert job.cancel() and job.state == "cancelling"
    scans.go.set()
    _idle(qtbot, window)

    assert job.state == "idle" and not job.can_continue()
    assert library.checkpoint() is None
    assert library.specs == []
    assert (
        window.settings_controls.backup_retention_status.text()
        == "Review eligible backups cancelled · nothing was changed"
    )


def test_a_dry_run_that_finishes_leaves_no_checkpoint(qtbot: Any, library: _Library) -> None:
    window = library.window(qtbot)
    window.backup_controls._review_backup_retention()
    qtbot.waitUntil(lambda: bool(library.specs), timeout=_WAIT_MS)
    _idle(qtbot, window)

    assert library.checkpoint() is None
    assert not window.backup_controls.retention_job.can_continue()
    assert library.specs[0].changes[0].startswith("Delete 6 transaction directories · 12 files")


def test_closing_the_window_during_the_dry_run_keeps_it_like_a_pause(
    qtbot: Any, library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    scans = _Scans(monkeypatch, at=2)
    window = library.window(qtbot)
    window.backup_controls._review_backup_retention()
    qtbot.waitUntil(scans.reached.is_set, timeout=_WAIT_MS)

    window.closeEvent(QCloseEvent())
    scans.go.set()
    qtbot.waitUntil(lambda: library.checkpoint() is not None, timeout=_WAIT_MS)
    _idle(qtbot, window)

    saved = library.checkpoint()
    assert saved is not None and saved.details["stage"] == "retention"
    assert [Path(item) for item in saved.remaining] == library.folders[3:]
    assert library.specs == []
