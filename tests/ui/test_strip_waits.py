"""What the strip knows during a silent job, a pause and a saved scan."""

from pathlib import Path

from PySide6.QtCore import QThread
from pytestqt.qtbot import QtBot

from beatneat.application.scan_service import ScanProgress
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.activity_strip import ActivityStripJobs
from beatneat.ui.background_workers import ScanCancellationToken
from beatneat.ui.desktop_writer import read_only_details, read_only_reason
from beatneat.ui.home_workspace import RunningJob
from beatneat.ui.job_inventory import LONG_JOBS
from beatneat.ui.main_window import MainWindow
from beatneat.ui.window_jobs import JobControls, WindowJob


def test_a_disappearing_job_does_not_prove_success(qtbot: QtBot):
    jobs = [RunningJob("Artist names", "Cancelling")]
    strip = ActivityStripJobs(lambda: jobs, open_activity=lambda: None)
    qtbot.addWidget(strip.label)
    strip.refresh()
    jobs.clear()
    strip.refresh()
    strip.shutdown()
    assert "Artist names" in strip.text()
    assert "Finished" not in strip.text()


def test_a_fast_backup_failure_before_the_first_poll_survives_thread_exit(qtbot: QtBot):
    jobs = [RunningJob("Database backup", "Verifying", key="maintenance")]
    strip = ActivityStripJobs(lambda: jobs, open_activity=lambda: None)
    qtbot.addWidget(strip.label)
    strip.failed("Database backup", "Copy did not verify.")
    strip.refresh()
    jobs.clear()
    strip.refresh()
    assert strip.text().startswith("Failed ")
    assert "Copy did not verify." in strip.text()
    assert strip.label.property("failed")
    strip.finished("Database backup verified")
    assert not strip.label.property("failed")
    strip.shutdown()


def test_a_hung_poll_stops_repeating_the_old_estimate():
    job = WindowJob("remote")
    job.progress.clock = lambda: 0
    job.begin(None)
    job.follow_progress({"line": "One second left", "waiting_seconds": 0})
    assert "One second left" in job.line()
    for second in (4, 8, 12):
        job.progress.clock = lambda second=second: second
        assert f"{second} seconds" in job.line() and "left" not in job.line()


def test_saved_scan_keeps_real_count_and_pause_in_the_strip(qtbot: QtBot, tmp_path: Path):
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    scan = window.scan_controller
    strip = window.job_surface_controller
    job = scan.job
    job.thread = QThread(window)
    job.cancellation = ScanCancellationToken()
    try:
        scan.begin_scan_progress(
            scope_label="Saved folders", selected_files=(), initial_files_seen=99
        )
        scan._on_scan_progress(ScanProgress(100, Path("Example.flac"), "Scanned"))
        strip.strip_jobs.refresh()
        strip.refresh_job_bars()
        line = strip.strip_jobs.text()
        assert "100 files" in line and "101" not in line and "Example.flac" in line
        assert "%" not in line and job.progress.total is None
        strip.strip_controls.pause_button.click()
        strip.strip_jobs.refresh()
        assert "batch" in strip.strip_jobs.text()
        scan._stopped_scan_job_id = "a" * 32
        job.release()
        strip.strip_jobs.refresh()
        strip.refresh_job_bars()
        assert "Paused" in strip.strip_jobs.text() and "Finished" not in strip.strip_jobs.text()
        assert strip.strip_controls.continue_button.isEnabled()
    finally:
        job.thread = None
        job.forget()
        scan.shutdown()


def test_all_controller_jobs_have_a_live_strip_without_a_total(qtbot: QtBot, tmp_path: Path):
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    for row in LONG_JOBS:
        job = getattr(getattr(window, row.controller), row.attribute)
        job.thread = QThread(window)
        previous = ""
        try:
            job.progress.clock = lambda: 0.0
            job.begin(None)
            for second in (3, 7, 11, 15, 19):
                job.progress.clock = lambda second=second: float(second)
                jobs = {entry.key: entry.detail for entry in window.shell.running_jobs()}
                assert row.key in jobs and jobs[row.key] and jobs[row.key] != previous, row.key
                previous = jobs[row.key]
        finally:
            job.thread = None
            job.forget()


def test_no_fictional_file_or_internal_database_language():
    assert "file" not in JobControls().cancel_tooltip()
    assert "file" in JobControls(writes_files=True).cancel_tooltip()
    for describe in (read_only_details, read_only_reason):
        assert "lease" not in describe("Second window").lower()
        assert "Second window" in describe("Second window")
