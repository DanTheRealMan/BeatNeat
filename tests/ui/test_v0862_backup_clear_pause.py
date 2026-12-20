"""0.8.62: Clear all backups has Start, Pause, Continue and Cancel, and a Pause survives a restart.

Every long-running operation has Start, Pause, Continue and Cancel, and Pause
keeps the progress on disk. Clear all backups is one job in two stages: its preview checks the
backup folders of one page, and its clear removes them after a confirmation. A Pause holds before
the next folder (the preview) or between two transactions' backups (the clear) and keeps exactly
what is left; after a restart, Clear all backups asks Continue or Start over, and Continue checks
the rest again and, for the clear, asks for a new confirmation of exactly those backups. Cancel
forgets the rest. Synthetic backup folders and a temporary database; the journal is replaced by
fixed transactions; races use events, not sleeps.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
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
from beatneat.ui.backup_controls import CLEAR_JOB_KEY
from beatneat.ui.job_choices import answer_with
from beatneat.ui.main_window import MainWindow
from beatneat.ui.write_dialog import WriteConfirmationDialog

_WAIT_MS = 30_000
FILES_EACH = 2
TRANSACTIONS = 6


class _Library:
    """A temporary database, a backup folder of ``TRANSACTIONS`` terminal transactions (oldest
    first, ``FILES_EACH`` files each) and the journal naming them."""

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
            states.append(
                BackupTransactionState(
                    operation_id=operation,
                    parent_operation_id=None,
                    transaction_kind="file_apply",
                    event_type="COMMITTED",
                    occurred_at=start + timedelta(hours=index),
                    backup_operation_directory=folder,
                )
            )
        monkeypatch.setattr(BackupRetentionService, "_load_states", lambda _self: tuple(states))
        self.specs: list[Any] = []
        self.answer = True

        def confirm(_parent: object, spec: object) -> bool:
            self.specs.append(spec)
            return self.answer

        monkeypatch.setattr(WriteConfirmationDialog, "confirm", staticmethod(confirm))

    def window(self, qtbot: Any, *, defer: bool = False) -> MainWindow:
        window = MainWindow(
            self.factory,
            user_settings=UserSettings(backup_directory=str(self.root)),
            defer_startup_work=defer,
        )
        qtbot.addWidget(window)
        destination = window.settings_controls.backup_clear_destination_setting
        destination.setCurrentIndex(destination.findData("permanent"))
        return window

    def left(self) -> list[Path]:
        return [folder for folder in self.folders if folder.exists()]

    def checkpoint(self) -> Any:
        return JobCheckpointStore.beside(database_path_of(self.factory)).load(CLEAR_JOB_KEY)


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Library:
    return _Library(tmp_path, monkeypatch)


class _Gate:
    """Hold the step before item ``at`` (0-based) until the test lets it go."""

    def __init__(self, at: int) -> None:
        self.at = at
        self.calls = 0
        self.reached = threading.Event()
        self.go = threading.Event()

    def step(self) -> None:
        if self.calls == self.at:
            self.reached.set()
            assert self.go.wait(20)
        self.calls += 1


@pytest.fixture
def clear_gate(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Gate]:
    """The clear's ask before each transaction's backups, held before the third."""

    gate = _Gate(at=3)
    real = backup_retention._delete_revalidated_entries

    def gated(rescanned: Any, *, progress_callback: Any = None, is_cancelled: Any = None) -> Any:
        def asked() -> bool:
            gate.step()
            return bool(is_cancelled is not None and is_cancelled())

        return real(rescanned, progress_callback=progress_callback, is_cancelled=asked)

    monkeypatch.setattr(backup_retention, "_delete_revalidated_entries", gated)
    yield gate
    gate.go.set()


def _wait_idle(qtbot: Any, window: MainWindow) -> None:
    controls = window.backup_controls
    qtbot.waitUntil(
        lambda: not controls.clear_job.active() and not controls._backup_plan_runner.busy,
        timeout=_WAIT_MS,
    )


def _pause_the_clear_after_three(qtbot: Any, window: MainWindow, gate: _Gate) -> None:
    window.backup_controls._clear_all_backups()
    qtbot.waitUntil(gate.reached.is_set, timeout=_WAIT_MS)
    job = window.backup_controls.clear_job
    assert job.state == "running" and job.can_pause()
    assert job.pause()
    gate.go.set()
    _wait_idle(qtbot, window)


def test_a_paused_clear_survives_a_restart_and_continue_confirms_exactly_the_rest(
    qtbot: Any, library: _Library, clear_gate: _Gate
) -> None:
    window = library.window(qtbot)
    _pause_the_clear_after_three(qtbot, window, clear_gate)

    job = window.backup_controls.clear_job
    assert library.left() == library.folders[3:]
    assert job.state == "stopped" and job.can_continue() and job.can_cancel()
    assert "6 of 12 files done" in job.line()
    status = window.settings_controls.backup_retention_status.text()
    assert status.startswith("Paused · Deleted permanently: 6 files in 3 transactions")
    saved = library.checkpoint()
    assert saved is not None and saved.details["stage"] == "clear"
    assert [Path(item) for item in saved.remaining] == library.folders[3:]

    # A restart: the new window shows the clear paused at its position.
    again = library.window(qtbot)
    restored = again.backup_controls.clear_job
    assert restored.state == "stopped" and restored.can_continue()
    assert "6 of 12 files done" in restored.line()
    qtbot.waitUntil(
        lambda: again.settings_controls.backup_retention_status.text().startswith(
            "Clear all backups paused · 6 of 12 files done · 3 transactions left"
        ),
        timeout=_WAIT_MS,
    )

    library.specs.clear()
    with answer_with(start="continue") as asked:
        again.backup_controls._clear_all_backups()
    assert asked[-1].continue_label == "Continue from 6 of 12 files"
    _wait_idle(qtbot, again)

    # Continue checked the rest again and asked for a new confirmation of exactly those.
    assert len(library.specs) == 1
    spec = library.specs[0]
    assert "continues the paused Clear all backups: 6 of 12 files" in spec.operation
    assert spec.changes[0].startswith("Clear 3 transaction directories · 6 files")
    assert library.left() == []
    assert library.checkpoint() is None
    assert restored.state == "finished"
    assert (restored.progress.done, restored.progress.total) == (12, 12)


def test_declining_the_new_confirmation_keeps_the_clear_paused(
    qtbot: Any, library: _Library, clear_gate: _Gate
) -> None:
    window = library.window(qtbot)
    _pause_the_clear_after_three(qtbot, window, clear_gate)

    library.answer = False
    with answer_with(start="continue"):
        window.backup_controls._clear_all_backups()
    _wait_idle(qtbot, window)
    job = window.backup_controls.clear_job
    assert job.state == "stopped" and job.can_continue()
    assert "6 of 12 files done" in job.line()
    assert library.left() == library.folders[3:]
    assert library.checkpoint() is not None
    assert (
        window.settings_controls.backup_retention_status.text()
        == "Clear all backups stays paused · nothing more was cleared"
    )


def test_cancel_of_a_restored_clear_removes_its_checkpoint(
    qtbot: Any, library: _Library, clear_gate: _Gate
) -> None:
    window = library.window(qtbot)
    _pause_the_clear_after_three(qtbot, window, clear_gate)

    again = library.window(qtbot)
    job = again.backup_controls.clear_job
    assert job.cancel()
    assert job.state == "idle" and not job.can_continue()
    assert library.checkpoint() is None
    # The backups not cleared stay where they are; the next Start previews from scratch.
    assert library.left() == library.folders[3:]
    with answer_with(start="ask") as asked:
        library.specs.clear()
        again.backup_controls._clear_all_backups()
        _wait_idle(qtbot, again)
    assert asked == []
    assert library.specs and library.specs[0].changes[0].startswith("Clear 3 transaction")


def test_start_over_discards_the_paused_clear(
    qtbot: Any, library: _Library, clear_gate: _Gate
) -> None:
    window = library.window(qtbot)
    _pause_the_clear_after_three(qtbot, window, clear_gate)

    library.answer = False
    with answer_with(start="start_over"):
        window.backup_controls._clear_all_backups()
    _wait_idle(qtbot, window)
    assert library.checkpoint() is None
    assert not window.backup_controls.clear_job.can_continue()


def test_a_cancel_during_the_clear_forgets_the_rest(
    qtbot: Any, library: _Library, clear_gate: _Gate
) -> None:
    window = library.window(qtbot)
    window.backup_controls._clear_all_backups()
    qtbot.waitUntil(clear_gate.reached.is_set, timeout=_WAIT_MS)
    job = window.backup_controls.clear_job
    assert job.cancel()
    clear_gate.go.set()
    _wait_idle(qtbot, window)

    assert job.state == "idle" and not job.can_continue()
    assert library.checkpoint() is None
    assert library.left() == library.folders[3:]
    assert window.settings_controls.backup_retention_status.text().startswith("Cancelled · ")


def test_a_clear_that_finishes_leaves_no_checkpoint(qtbot: Any, library: _Library) -> None:
    window = library.window(qtbot)
    window.backup_controls._clear_all_backups()
    _wait_idle(qtbot, window)

    assert library.left() == []
    assert library.checkpoint() is None
    assert window.backup_controls.clear_job.state == "finished"


def test_closing_the_window_during_the_clear_keeps_the_rest_like_a_pause(
    qtbot: Any, library: _Library, clear_gate: _Gate
) -> None:
    window = library.window(qtbot)
    window.backup_controls._clear_all_backups()
    qtbot.waitUntil(clear_gate.reached.is_set, timeout=_WAIT_MS)

    event = QCloseEvent()
    window.closeEvent(event)
    assert not event.isAccepted()
    assert window.status_label.text() == "Pausing Clear all backups before exit..."
    clear_gate.go.set()
    _wait_idle(qtbot, window)

    saved = library.checkpoint()
    assert saved is not None and saved.details["stage"] == "clear"
    assert [Path(item) for item in saved.remaining] == library.folders[3:]
    assert library.left() == library.folders[3:]


def test_a_paused_preview_survives_a_restart_and_continue_checks_only_the_rest(
    qtbot: Any, library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = _Gate(at=2)
    scanned: list[Path] = []
    real = backup_retention._scan_operation_directory

    def gated(path: Path) -> Any:
        gate.step()
        scanned.append(path)
        return real(path)

    monkeypatch.setattr(backup_retention, "_scan_operation_directory", gated)
    window = library.window(qtbot, defer=True)
    controls = window.backup_controls
    controls._clear_all_backups()
    qtbot.waitUntil(gate.reached.is_set, timeout=_WAIT_MS)
    job = controls.clear_job
    assert job.state == "running" and job.can_pause() and job.pause()
    gate.go.set()
    qtbot.waitUntil(lambda: job.state == "stopped", timeout=_WAIT_MS)

    # Asked while the third folder was being checked, it paused before the fourth: three
    # checked, three left, nothing asked or cleared.
    assert library.specs == []
    assert scanned == library.folders[:3]
    saved = library.checkpoint()
    assert saved is not None and saved.details["stage"] == "preview"
    assert saved.unit == "backup folders"
    assert [Path(item) for item in saved.remaining] == library.folders[3:]
    assert [item["path"] for item in saved.details["scanned"]] == [
        str(folder) for folder in library.folders[:3]
    ]
    assert "3 of 6 backup folders done" in job.line()

    # A restart: Continue checks only the three folders left, then asks once for the page.
    gate.at = -1
    scanned.clear()
    again = library.window(qtbot, defer=True)
    restored = again.backup_controls.clear_job
    assert restored.state == "stopped" and "3 of 6 backup folders done" in restored.line()
    with answer_with(start="continue"):
        again.backup_controls._clear_all_backups()
    qtbot.waitUntil(lambda: bool(library.specs), timeout=_WAIT_MS)
    _wait_idle(qtbot, again)

    # The preview checked only the three folders left; the clear then checks every file of
    # the page once more before it removes anything (as every clear does).
    assert scanned == [*library.folders[3:], *library.folders]
    assert library.specs[0].changes[0].startswith("Clear 6 transaction directories · 12 files")
    assert library.left() == []
    assert library.checkpoint() is None
