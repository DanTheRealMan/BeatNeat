"""0.8.62 (T0991): the retention dry run's second preview pauses, and a folder change settles.

When nothing is eligible for retention, Review eligible backups runs a second preview to say what
Clear All could retire. Until T0991 that preview had no Pause and no progress: a Pause asked during
it was lost, and nothing was kept. Now it pauses before the next backup folder like the rest of
the dry run, keeps its folders on disk, and Continue (after a restart too) checks only the folders
left and says what a dry run that never paused says. A review whose backup folder changes while it
runs (either dry run) ends there: its job is released and nothing is left running or offered for
the old folder. Synthetic backup folders, a temporary database and fixed journal states; races use
events, not sleeps.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_v0862_backup_retention_pause import (
    _WAIT_MS,
    FILES_EACH,
    TRANSACTIONS,
    _idle,
    _Library,
    _Scans,
)

from beatneat.application.backup_retention import (
    BackupRetentionService,
    BackupTransactionState,
)
from beatneat.application.job_checkpoints import JobCheckpointStore
from beatneat.db.engine import database_path_of
from beatneat.ui.backup_controls import CLEAR_JOB_KEY, RETENTION_JOB_KEY
from beatneat.ui.job_choices import answer_with


class _NothingEligible(_Library):
    """Recent applies that Undo still needs: nothing is eligible for retention, and Clear All
    could retire every one (they ended)."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(tmp_path, monkeypatch)
        recent = datetime.now(UTC) - timedelta(days=1)
        self.states = tuple(
            BackupTransactionState(
                f"{index + 1:032x}",
                None,
                "file_apply",
                "COMMITTED",
                recent + timedelta(minutes=index),
                folder,
            )
            for index, folder in enumerate(self.folders)
        )

    def clearable(self) -> tuple[int, int]:
        """What a second preview that never paused finds: directories and files."""

        plan = BackupRetentionService(self.factory).preview_clear(backup_root=self.root)
        return plan.operation_count, plan.file_count


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Library:
    return _Library(tmp_path, monkeypatch)


def _store(library: _Library) -> JobCheckpointStore:
    return JobCheckpointStore.beside(database_path_of(library.factory))


def _status(window: Any) -> str:
    return str(window.settings_controls.backup_retention_status.text())


def test_a_pause_during_the_second_preview_is_kept_and_continue_checks_only_the_rest(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = _NothingEligible(tmp_path, monkeypatch)
    assert library.uninterrupted() == []
    expected = library.clearable()
    assert expected == (TRANSACTIONS, TRANSACTIONS * FILES_EACH)
    scans = _Scans(monkeypatch, at=2)
    window = library.window(qtbot)
    controls = window.backup_controls
    controls._review_backup_retention()
    qtbot.waitUntil(scans.reached.is_set, timeout=_WAIT_MS)

    # The retention part found nothing; the second preview holds before its third folder.
    job = controls.retention_job
    assert job.state == "running" and job.can_pause() and job.pause()
    scans.go.set()
    qtbot.waitUntil(lambda: job.state == "stopped", timeout=_WAIT_MS)
    _idle(qtbot, window)

    saved = library.checkpoint()
    assert saved is not None and saved.details["stage"] == "status"
    assert [Path(item) for item in saved.remaining] == library.folders[3:]
    assert [item["path"] for item in saved.details["status_scanned"]] == [
        str(folder) for folder in library.folders[:3]
    ]
    assert "3 of 6 backup folders done" in job.line()
    assert _status(window).startswith("Review eligible backups paused · 3 of 6 backup folders")
    assert library.specs == [] and all(folder.exists() for folder in library.folders)

    # A restart, then Continue: the journal is read again, nothing is eligible still, and the
    # second preview checks only the three folders left.
    scans.at = -1
    scans.scanned.clear()
    again = library.window(qtbot)
    restored = again.backup_controls.retention_job
    assert restored.state == "stopped" and restored.can_continue()
    with answer_with(start="continue") as asked:
        again.backup_controls._review_backup_retention()
    assert asked[-1].continue_label == "Continue from 3 of 6 backup folders"
    qtbot.waitUntil(lambda: "Clear All can retire" in _status(again), timeout=_WAIT_MS)
    _idle(qtbot, again)

    assert scans.scanned == library.folders[3:]
    directories, files = expected
    assert f"Clear All can retire {directories:,} terminal directories ({files:,} files" in (
        _status(again)
    )
    assert library.checkpoint() is None and not restored.can_continue()
    assert library.specs == []


@pytest.mark.parametrize("pause", [False, True], ids=["running", "paused-meanwhile"])
def test_a_folder_change_during_the_retention_scan_settles_the_job(
    qtbot: Any, library: _Library, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, pause: bool
) -> None:
    other = tmp_path / "elsewhere"
    other.mkdir()
    scans = _Scans(monkeypatch, at=2)
    window = library.window(qtbot)
    controls = window.backup_controls
    controls._review_backup_retention()
    qtbot.waitUntil(scans.reached.is_set, timeout=_WAIT_MS)
    job = controls.retention_job
    if pause:
        assert job.pause()
    window.settings_controls.backup_directory_setting.setText(str(other))
    scans.go.set()
    _idle(qtbot, window)

    assert job.state == "idle" and not job.active() and not job.can_continue()
    assert library.checkpoint() is None
    assert _status(window).startswith("The Recovery folder changed. Nothing was changed.")
    assert library.specs == []


def test_a_folder_change_during_the_second_preview_settles_the_job(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = _NothingEligible(tmp_path, monkeypatch)
    other = tmp_path / "elsewhere"
    other.mkdir()
    scans = _Scans(monkeypatch, at=2)
    window = library.window(qtbot)
    controls = window.backup_controls
    controls._review_backup_retention()
    qtbot.waitUntil(scans.reached.is_set, timeout=_WAIT_MS)
    job = controls.retention_job
    assert job.pause()
    window.settings_controls.backup_directory_setting.setText(str(other))
    scans.go.set()
    _idle(qtbot, window)

    assert job.state == "idle" and not job.active() and not job.can_continue()
    assert library.checkpoint() is None
    assert _status(window).startswith("The Recovery folder changed. Nothing was changed.")


def test_a_folder_change_during_the_clear_all_preview_settles_its_job(
    qtbot: Any, library: _Library, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    other = tmp_path / "elsewhere"
    other.mkdir()
    scans = _Scans(monkeypatch, at=2)
    window = library.window(qtbot)
    controls = window.backup_controls
    controls._clear_all_backups()
    qtbot.waitUntil(scans.reached.is_set, timeout=_WAIT_MS)
    job = controls.clear_job
    assert job.pause()
    window.settings_controls.backup_directory_setting.setText(str(other))
    scans.go.set()
    _idle(qtbot, window)

    assert job.state == "idle" and not job.active() and not job.can_continue()
    assert _store(library).load(CLEAR_JOB_KEY) is None
    assert _store(library).load(RETENTION_JOB_KEY) is None
    assert _status(window).startswith("The Recovery folder changed. Nothing was changed.")
    assert library.specs == [] and all(folder.exists() for folder in library.folders)
