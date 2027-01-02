"""Every long desktop job has Pause, Continue and Cancel, progress and an ETA (0.8.22, 0.8.61).

Every long-running operation or tool has Start, Pause, Continue and Cancel (never "Stop" or
"Restart"), and shows "X of Y files done · N%" against the total scope with an estimated time
left from the measured rate.

Driven by the inventory (``ui/job_inventory.py``):

* each row is a real controller job of the window, with the row's controls, a name and a tooltip
  that says why when it cannot pause or be cancelled;
* each row's controls run against a fake slow worker on a real thread: Pause keeps what is done
  (a job that can continue ends at its safe point and lets go of its worker; another holds it),
  the paused time is left out of the ETA, Continue goes on, and Cancel ends the job and
  discards its progress, so nothing is left to continue;
* the shared bar (``ui/job_controls.py``) and the activity strip show the line ("37 of 100 files
  done · 37% · about … left · done around …"), act on the first running job and ask before a
  Cancel;
* closing waits for every moved job, and deletion releases it.
"""

from __future__ import annotations

import time
from copy import copy
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtWidgets import QPushButton
from tests.ui.lazy_pages import build_everything

from beatneat.application.job_progress import ScopeProgress
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.sound_chain import StepKind
from beatneat.ui import tools_open_audio
from beatneat.ui.background_workers import ScanCancellationToken
from beatneat.ui.job_choices import answer_with
from beatneat.ui.job_controls import JobControlBar, OperationRunJob, current_job
from beatneat.ui.job_inventory import (
    LIBRARY_JOB_KEYS,
    LONG_JOBS,
    STRIP_JOB_KEYS,
    TOOL_AUDITS,
    LongJob,
)
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.window_jobs import (
    CANCEL_TEXT,
    CONTINUE_TEXT,
    PAUSE_TEXT,
    JobControls,
    WindowJob,
)

ITEMS = 20


class Clock:
    def __init__(self) -> None:
        self.now = 5_000.0

    def __call__(self) -> float:
        return self.now


class SlowWorker(QObject):
    """A fake job: ITEMS items, a safe point before each (the token's checkpoint)."""

    finished = Signal(int)

    def __init__(self, token: ScanCancellationToken, report: Any) -> None:
        super().__init__()
        self._token = token
        self._report = report
        self.done = 0

    @Slot()
    def run(self) -> None:
        for index in range(ITEMS):
            if self._token.checkpoint():
                break
            time.sleep(0.005)
            self.done = index + 1
            self._report(index + 1, ITEMS)
        self.finished.emit(self.done)


def _wait(qtbot: Any, condition: Any, timeout: int = 10_000) -> None:
    qtbot.waitUntil(condition, timeout=timeout)


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> MainWindow:
    created = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(created)
    yield created
    created.close()


def test_every_inventory_row_is_a_controller_job_with_its_controls(window: MainWindow) -> None:
    jobs = {job.key: job for job in window.controller_jobs()}
    assert set(STRIP_JOB_KEYS) <= set(jobs)
    for row in LONG_JOBS:
        job = getattr(getattr(window, row.controller), row.attribute)
        assert isinstance(job, WindowJob), row.key
        assert job is jobs[row.key], row.key
        assert job.key == row.key
        assert job.label, row.key
        controls = job.controls
        assert (controls.pause, controls.stop, controls.continue_after_stop) == (
            row.pause,
            row.stop,
            row.continue_after_stop,
        ), row.key
        # A job that cannot pause or be cancelled says why; one that keeps its work on Pause
        # has a way to start the rest.
        assert (
            controls.pause_tooltip() and controls.cancel_tooltip() and controls.continue_tooltip()
        )
        if row.continue_after_stop:
            assert job.on_continue is not None, row.key
        # Never the old words (0.8.61: no Stop either).
        for text in (
            controls.pause_tooltip(),
            controls.cancel_tooltip(),
            controls.continue_tooltip(),
        ):
            assert "Resume" not in text and "Restart" not in text, row.key
            assert "Stop" not in text, (row.key, text)
        assert window.job_thread(row.key) is None


def test_the_tool_audits_use_the_control_words() -> None:
    from beatneat.ui import audit_controls

    assert audit_controls.CONTINUE_TEXT == CONTINUE_TEXT == "Continue"
    assert not hasattr(audit_controls, "RESUME_TEXT")
    assert not hasattr(audit_controls, "RESTART_TEXT")
    # 0.8.37 (part RD2): the Credits windows retired onto the Tools page. 0.8.62: Read cover
    # facts is an operation run on the job base (``TOOL_JOBS``).
    assert {audit.prefix for audit in TOOL_AUDITS} == {"toolRun"}


def _fake_job(
    row: LongJob, clock: Clock, continued: list[int], discarded: list[int] | None = None
) -> WindowJob[QObject]:
    def continue_rest() -> bool:
        continued.append(1)
        return True

    return WindowJob(
        row.key,
        label=row.key,
        controls=JobControls(
            pause=row.pause, stop=row.stop, continue_after_stop=row.continue_after_stop
        ),
        on_continue=continue_rest if row.continue_after_stop else None,
        on_discard=None if discarded is None else lambda: discarded.append(1),
        progress=ScopeProgress(clock=clock),
    )


def _start(job: WindowJob[QObject], holder: QObject) -> tuple[QThread, SlowWorker, Any]:
    relay = job.relay(holder)
    token = ScanCancellationToken()
    job.cancellation = token
    job.begin(ITEMS)
    thread = QThread()
    worker = SlowWorker(token, lambda done, total: relay.report(done, total))
    worker.moveToThread(thread)
    thread.started.connect(worker.run)
    worker.finished.connect(thread.quit)
    job.thread = thread
    job.worker = worker
    thread.start()
    return thread, worker, token


@pytest.mark.parametrize("row", LONG_JOBS, ids=lambda row: row.key)
def test_each_jobs_pause_and_continue_with_a_slow_worker(qtbot: Any, row: LongJob) -> None:
    clock = Clock()
    continued: list[int] = []
    job = _fake_job(row, clock, continued)
    holder = QObject()
    thread, worker, token = _start(job, holder)
    try:
        # Progress against the whole scope, and an ETA from its measured rate.
        _wait(qtbot, lambda: job.progress.done >= 3)
        clock.now += 30
        assert job.progress.total == ITEMS
        line = job.line(now=datetime(2026, 11, 14, 12, 0))
        assert f"of {ITEMS} files done · " in line
        keeps = row.stop and row.continue_after_stop
        if keeps:
            # 0.8.61: Pause ends the work at its safe point and keeps it (what Stop did): the
            # worker lets go, and Continue starts the rest.
            assert job.can_pause() and job.pause()
            assert job.state == "stopping"
            assert job.line().startswith("Pausing at the next safe point · ")
            _wait(qtbot, lambda: not thread.isRunning())
            qtbot.wait(20)  # the relay's last counts arrive on the GUI thread
            job.release()
            if worker.done < ITEMS:
                assert job.state == "stopped"
                left = ITEMS - job.progress.done
                assert job.line().startswith("Paused · ")
                assert job.line().endswith(f"{left:,} files left")
                assert job.can_cancel()
                assert job.can_continue() and job.continue_()
                assert continued == [1]
        elif row.pause:
            # A job that can't continue after ending holds its worker between items.
            assert job.can_pause() and job.pause()
            assert token.wait_until_paused(timeout=10)
            held = job.progress.done
            active = job.progress.active_seconds()
            clock.now += 600  # ten minutes paused
            time.sleep(0.05)
            assert job.progress.done == held  # nothing moves while paused
            assert job.progress.active_seconds() == active  # the pause is left out
            assert job.line().startswith("Paused · ")
            assert job.can_continue() and job.continue_()
            _wait(qtbot, lambda: job.progress.done > held)
        else:
            assert not job.can_pause() and not job.pause()
        _wait(qtbot, lambda: not thread.isRunning())
        qtbot.wait(20)
        job.release()
        assert job.state in {"finished", "stopped"}
    finally:
        token.request_cancel()
        token.request_resume()
        thread.quit()
        thread.wait(5_000)


@pytest.mark.parametrize("row", LONG_JOBS, ids=lambda row: row.key)
def test_each_jobs_cancel_discards_its_progress(qtbot: Any, row: LongJob) -> None:
    clock = Clock()
    continued: list[int] = []
    discarded: list[int] = []
    job = _fake_job(row, clock, continued, discarded)
    holder = QObject()
    thread, worker, token = _start(job, holder)
    try:
        _wait(qtbot, lambda: job.progress.done >= 3)
        if not row.stop:
            # One step that can't end part-way: Cancel stays off and its tooltip says why.
            assert not job.can_cancel() and not job.cancel()
            assert "has to finish" in job.controls.cancel_tooltip()
            return
        assert job.can_cancel() and job.cancel()
        assert job.state == "cancelling" and token.discard_requested
        assert job.line().startswith("Cancelling at the next safe point · ")
        _wait(qtbot, lambda: not thread.isRunning())
        qtbot.wait(20)
        job.release()
        # Nothing is left to continue: the next Start begins fresh.
        assert job.state == "idle" and not job.progress.started
        assert not job.can_continue() and not job.continue_()
        assert continued == [] and discarded
        assert worker.done < ITEMS
    finally:
        token.request_cancel()
        token.request_resume()
        thread.quit()
        thread.wait(5_000)


def test_a_continued_run_goes_on_over_the_whole_scope() -> None:
    clock = Clock()
    job: WindowJob[QObject] = WindowJob(
        "fingerprint",
        controls=JobControls(pause=True, stop=True, continue_after_stop=True),
        on_continue=lambda: True,
        progress=ScopeProgress(clock=clock),
    )
    job.begin(100)
    job.advance(40, 100)
    job.state = "stopped"
    job.begin(60, carried=True)  # the 60 files a Pause left
    assert (job.progress.done, job.progress.total) == (40, 100)
    job.advance(10, 60)
    assert job.line().startswith("50 of 100 files done · 50%")


def test_the_bar_acts_on_the_first_running_job_and_says_why_it_cannot(qtbot: Any) -> None:
    clock = Clock()
    write: WindowJob[QObject] = WindowJob(
        "file_mutation", label="Writing tags", progress=ScopeProgress(clock=clock)
    )
    scan: WindowJob[QObject] = WindowJob(
        "scan",
        label="Scanning",
        controls=JobControls(pause=True, stop=True),
        progress=ScopeProgress(clock=clock),
        on_discard=lambda: discarded.append("scan"),
    )
    discarded: list[str] = []
    bar = JobControlBar("testJob", lambda: [write, scan])
    qtbot.addWidget(bar)
    bar.refresh()
    assert bar.isHidden()  # nothing runs
    scan.thread = QThread()
    scan.cancellation = ScanCancellationToken()
    scan.begin(1_000)
    clock.now += 30
    scan.advance(370)
    bar.refresh()
    assert current_job([write, scan]) is scan
    assert not bar.isHidden() and bar.target is scan
    assert bar.pause_button.objectName() == "testJobPauseButton"
    assert bar.continue_button.objectName() == "testJobContinueButton"
    assert bar.cancel_button.objectName() == "testJobCancelButton"
    assert not hasattr(bar, "stop_button")
    assert [bar.pause_button.text(), bar.continue_button.text(), bar.cancel_button.text()] == [
        PAUSE_TEXT,
        CONTINUE_TEXT,
        f"{CANCEL_TEXT}…",
    ]
    assert bar.cancel_button.accessibleName() == "Cancel: Scanning"
    assert bar.text().startswith("Scanning · 370 of 1,000 files done · 37% · ")
    assert "left · done around" in bar.text()
    assert bar.pause_button.isEnabled() and not bar.continue_button.isEnabled()
    bar.pause_button.click()
    assert scan.state == "paused" and bar.continue_button.isEnabled()
    assert not bar.pause_button.isEnabled()
    bar.continue_button.click()
    assert scan.state == "running"
    # Cancel asks first; "Keep it" changes nothing.
    with answer_with(cancel=False) as asked:
        bar.cancel_button.click()
    assert scan.state == "running" and discarded == []
    question = asked[0]
    assert question.title == "Cancel: Scanning"
    assert "370 of 1,000 files done" in question.text and "discarded" in question.text
    with answer_with(cancel=True):
        bar.cancel_button.click()
    assert scan.state == "cancelling" and scan.cancellation.is_cancelled()
    assert discarded == ["scan"]
    # A write cannot be cancelled part-way: its button stays off and its tooltip says why.
    scan.thread = None
    scan.cancellation = None
    scan.state = "idle"
    write.thread = QThread()
    write.begin(None)
    bar.refresh()
    assert bar.target is write
    assert not bar.cancel_button.isEnabled() and not bar.pause_button.isEnabled()
    assert "has to finish" in bar.cancel_button.toolTip()
    write.thread = None


def test_waiting_strip_opens_running_jobs_and_drops_the_link_when_unblocked(window):
    surface = window.job_surface_controller
    job = window.fingerprint_controller.job
    job.thread = QThread()
    job.begin(None)
    try:
        job.follow_progress(
            {
                "line": "Waiting for another check",
                "waiting_seconds": 3,
                "waiting_for": {"conflicts": [{"run_id": "other"}]},
            }
        )
        surface.refresh_job_bars()
        assert not surface.blocker_button.isHidden()
        window.navigation.setCurrentRow(int(Workspace.LIBRARY))
        surface.blocker_button.click()
        assert window.current_workspace() == Workspace.HOME
        job.follow_progress({"line": "Counting", "waiting_seconds": None})
        surface.refresh_job_bars()
        assert surface.blocker_button.isHidden()
    finally:
        job.thread = None
        job.forget()


def test_the_activity_strip_has_the_controls_and_names_the_progress(window: MainWindow) -> None:
    build_everything(window)  # 0.8.x: Duplicates' controls come with its page
    surface = window.job_surface_controller
    strip = surface.strip_controls
    for suffix in ("PauseButton", "ContinueButton", "CancelButton"):
        assert strip.findChild(QObject, f"activityStrip{suffix}") is not None
    assert strip.findChild(QObject, "activityStripStopButton") is None
    # The Library's own place carries the Library's jobs' controls.
    library_bar = window.library_workspace.findChild(JobControlBar, "libraryJobControls")
    assert library_bar is not None
    # Review's cover status and Settings' backup cleanup carry theirs. 0.9.10: Fingerprint
    # look-alikes shows its own on its page.
    for prefix in ("reviewJob", "maintenanceJob"):
        assert window.findChild(JobControlBar, f"{prefix}Controls") is not None, prefix
    job = window.fingerprint_controller.job
    job.thread = QThread()
    job.cancellation = ScanCancellationToken()
    job.begin(200)
    job.advance(74, 200)
    try:
        surface.refresh_job_bars()
        assert strip.target is job
        assert library_bar.target is job
        running = window.shell.running_jobs()
        assert running and running[0].label == "Fingerprinting"
        assert running[0].detail.startswith("74 of 200 files done · 37%")
        assert "fingerprint" in LIBRARY_JOB_KEYS
        # 0.8.61: the fingerprinting keeps its work on Pause: it ends at its safe point.
        strip.pause_button.click()
        assert job.state == "stopping" and job.cancellation.is_cancelled()
        assert not job.cancellation.discard_requested
        with answer_with(cancel=True) as asked:
            strip.cancel_button.click()
        assert asked and job.state == "cancelling" and job.cancellation.discard_requested
    finally:
        job.thread = None
        job.cancellation = None
        job.forget()


def test_reviews_cover_status_carries_its_controls(window: MainWindow) -> None:
    # 0.8.26: the bar was anchored to the hidden cover status label, which no layout holds, so
    # it was made and dropped again; it now sits right after the covers' search progress.
    surface = window.job_surface_controller
    bars = [bar for bar in surface.job_bars if bar.objectName() == "reviewJobControls"]
    assert len(bars) == 1
    bar = bars[0]
    progress = window.review_page.cover_art_search_progress
    holder = progress.parentWidget()
    assert holder is not None and bar.parentWidget() is holder
    layout = window.review_workspace.evidence_layout
    assert layout.indexOf(bar) == layout.indexOf(progress) + 1
    surface.install_job_bars()
    assert [b.objectName() for b in surface.job_bars].count("reviewJobControls") == 1


def test_closing_waits_for_every_moved_job(window: MainWindow) -> None:
    from PySide6.QtGui import QCloseEvent

    moved = (
        "identification",
        "library_processing",
        "exact_duplicate",
        "auto_deduplicate",
        "library_delete",
        "cover_art",
        "artwork_preflight",
        "artwork_mutation",
        "filename_preflight",
        "filename_mutation",
        "maintenance",
        "backup_clear",
        "backup_retention",
        "plex_sync",
    )
    jobs = {job.key: job for job in window.controller_jobs()}
    for key in moved:
        job = jobs[key]
        assert job.closing_status, key

        class Running(QThread):
            def isRunning(self) -> bool:
                return True

        thread = Running()
        job.thread = thread
        token = ScanCancellationToken()
        job.cancellation = token
        try:
            event = QCloseEvent()
            window.closeEvent(event)
            assert not event.isAccepted(), key
            assert window.status_label.text() == job.closing_status
            # Plex sync is never cut off by closing; the others with a token are asked to stop.
            assert token.is_cancelled() == job.cancels_on_close, key
            assert job.cancels_on_close == (key != "plex_sync"), key
        finally:
            job.thread = None
            job.cancellation = None
            job.state = "idle"
            window._close_after_scan = False


def test_the_genre_repair_joins_the_activity_strip_with_the_shared_controls(
    window: MainWindow,
) -> None:
    from beatneat.ui.genres_page import GenresPage

    dialog = GenresPage(window._create_ui_automation_service, parent=window)
    try:
        assert dialog.job in window.tool_jobs()
        assert dialog.job.controls.stop and dialog.job.controls.keeps_on_pause
        assert [dialog.pause_button.text(), dialog.cancel_button.text()] == [
            PAUSE_TEXT,
            f"{CANCEL_TEXT}…",
        ]
        # 0.9.9: they are the shared page's own controls.
        assert dialog.continue_button is dialog.run_line.continue_button
        surface = window.job_surface_controller
        assert dialog.job in surface.strip_order_jobs()
        # While it runs, the strip's line names it and its controls act on it.
        dialog.job.thread = QThread()
        dialog.job.begin(85_738)
        dialog.job.advance(31_700, 85_738)
        surface.refresh_job_bars()
        assert surface.strip_controls.target is dialog.job
        running = [job for job in window.shell.running_jobs() if job.label == "Repairing genres"]
        assert running and running[0].detail.startswith("31,700 of 85,738 files done · 37%")
    finally:
        dialog.job.thread = None
        dialog.shutdown()


# -- 0.8.23: the remaining windows ----------------------------------------------------------


def _open_tool_windows(window: MainWindow) -> list[QObject]:
    from beatneat.ui.genres_page import GenresPage

    # 0.8.62: the old lossless conversion window is gone (Format conversion converts WAV and SHN).
    factory = window._create_ui_automation_service
    return [GenresPage(factory, parent=window)]


def test_every_tool_window_job_is_on_the_job_base_and_in_the_strip(window: MainWindow) -> None:
    from beatneat.ui.job_inventory import TOOL_JOBS

    build_everything(window)  # 0.8.x: Tools' own job comes with its page
    assert window.tools_workspace.run_page is not None
    window.tools_wiring.open_format_conversion()
    window.tools_wiring.open_audio_leveling()
    window.tools_wiring.open_audio_trim()
    window.tools_wiring.open_tempo_key()
    tools_open_audio.open_mood(window.tools_wiring)
    # 0.9.11: the leveling page of the Sound workshop comes with its step.
    tools_open_audio.open_sound_workshop(window.tools_wiring, step=StepKind.LOUDNESS)
    tools_open_audio.open_split_album(window.tools_wiring)  # 0.9.13
    dialogs = _open_tool_windows(window)
    window.open_cover_facts_dialog()  # 0.8.62: its read joins the strip with the window's job
    window.open_integrity_recheck()  # 0.8.63: so does Check files again
    window.open_changed_files()
    window.scan_controller.open_moved_folder()  # 0.9.13
    try:
        jobs = {job.key: job for job in window.tool_jobs()}
        # The Albums view's cover write joins once its flow exists (opening the Albums view).
        expected = {key for key, _where in TOOL_JOBS} - {"album_covers"}
        assert expected <= set(jobs), expected - set(jobs)
        for key in expected:
            job = jobs[key]
            assert job.label, key
            # Exercise the actual type registered by each page, including the jobs
            # with their own line(). Do not start work or disturb the page's clock.
            waiting = copy(job)
            waiting.progress = ScopeProgress(clock=lambda: 0.0)
            waiting.begin(None)
            if isinstance(waiting, OperationRunJob):
                waiting.update({"status": "running", "progress": {"done": 0}})
            previous = ""
            for second in (3, 7, 11, 15, 19, 23):
                waiting.progress.clock = lambda second=second: float(second)
                line = waiting.line()
                assert line.strip() and line != previous, (key, second, line)
                previous = line
            tips = (
                job.controls.pause_tooltip(),
                job.controls.cancel_tooltip(),
                job.controls.continue_tooltip(),
            )
            assert all(tips), key
            assert not any("Resume" in tip or "Restart" in tip for tip in tips), key
            assert not any("Stop" in tip for tip in tips), (key, tips)
            if not job.controls.can_pause:
                assert "can't" in job.controls.pause_tooltip(), key
        surface = window.job_surface_controller
        # While one runs, the strip's controls act on it and its line names its progress.
        job = jobs["genre_repair"]
        job.thread = QThread()
        job.begin(40)
        job.advance(10, 40)
        surface.refresh_job_bars()
        assert surface.strip_controls.target is job
        assert job.controls.stop and surface.strip_controls.cancel_button.isEnabled()
        # Its Pause ends it after the batch being written and keeps the rest for Continue.
        assert job.controls.keeps_on_pause and surface.strip_controls.pause_button.isEnabled()
        job.thread = None
        # A window opened again replaces its tool's job (no stale jobs pile up).
        again = _open_tool_windows(window)
        assert sum(1 for item in window.tool_jobs() if item.key == "tool_workflow") == 1
        dialogs.extend(again)
    finally:
        for dialog in dialogs:
            close = getattr(dialog, "shutdown", None) or getattr(dialog, "close", None)
            if callable(close):
                close()


@pytest.mark.parametrize("key", ("format_conversion", "audio_leveling", "tempo_key", "mood"))
def test_home_continue_opens_the_same_desktop_tool_job(
    window: MainWindow, key: str, monkeypatch: Any
) -> None:
    if key == "mood":
        monkeypatch.setattr("beatneat.ui.mood_page.mood_addon_available", lambda: True)
        window._user_settings = window._user_settings.model_copy(
            update={"mood_analysis_enabled": True}
        )
    wiring = window.tools_wiring
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    if key == "format_conversion":
        wiring.open_format_conversion_from_library()
    elif key == "audio_leveling":
        wiring.open_audio_leveling_from_library()
    elif key == "mood":
        tools_open_audio.open_mood(wiring)
    else:
        wiring.open_tempo_key(Workspace.LIBRARY)
    tools = window.tools_workspace
    owner = tools.pages.currentWidget()
    job = owner.job
    # 0.9.11: Format conversion and Audio leveling are pages of the Sound workshop.
    workshop = {"format_conversion": "sound_workshop", "audio_leveling": "sound_leveling"}
    assert job.key == workshop.get(key, key)
    assert job in window.tool_jobs()
    surface = window.job_surface_controller
    assert job in surface.strip_order_jobs()
    run = {
        "run_id": f"{key}-synthetic",
        "status": "paused",
        "progress": {"done": 2, "total": 5, "percent": 40},
        "controls": {"resume": True, "cancel": True},
    }
    owner.run = run
    owner._update()
    surface.refresh_job_bars()
    assert surface.strip_controls.target is job
    assert surface.strip_controls.continue_button.isEnabled()
    assert surface.strip_controls.cancel_button.isEnabled()
    assert "2 of 5 tracks done · 40%" in job.line()

    resumed: list[str] = []
    continue_button = owner.run_line.continue_button
    continue_button.clicked.connect(lambda: resumed.append(key))
    wiring.show_genres_page()
    assert tools.pages.currentWidget() is not owner
    window.navigation.setCurrentRow(Workspace.HOME)
    window.shell.follow_window()
    button = window.shell.home.findChild(QPushButton, f"homeJob{job.key.title()}ContinueButton")
    assert button is not None and button.isEnabled()
    button.click()

    assert window.navigation.currentRow() == Workspace.TOOLS
    assert tools.pages.currentWidget() is owner
    assert owner.run is run
    assert resumed == []
    owner.header.back_button.click()
    assert window.navigation.currentRow() == Workspace.LIBRARY


def test_conversion_opens_the_full_library_selection(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    selection = window.library_actions_controller
    songs = tuple(Path(f"Song {n}.mp3") for n in range(10_001))
    monkeypatch.setattr(selection, "inventory_selection_count", lambda: len(songs))
    monkeypatch.setattr(selection, "selected_inventory_paths", lambda: songs)
    window.tools_wiring.open_format_conversion_from_library()

    page = window.tools_workspace.pages.currentWidget()
    assert page.tracks.value == "paths"
    assert page.tracks.selected_count == len(songs)
    assert page.tracks.selected == songs
    assert page.stage == "setup" and not page._runner.busy


def test_home_continue_opens_existing_look_alikes_work(window: MainWindow) -> None:
    window.tools_wiring.open_look_alikes()
    tools = window.tools_workspace
    owner = window.look_alikes_controller.page
    assert tools.pages.currentWidget() is owner
    job = window.look_alikes_controller.dedupe_job
    resumed: list[str] = []
    job.continue_ready = lambda: True
    job.on_continue = lambda: resumed.append("dedupe") or True
    job.state = "stopped"

    window.tools_wiring.show_genres_page()
    window.navigation.setCurrentRow(Workspace.HOME)
    window.shell.follow_window()
    button = window.shell.home.findChild(QPushButton, "homeJobAuto_DeduplicateContinueButton")
    assert button is not None and button.isEnabled()
    button.click()

    assert window.navigation.currentRow() == Workspace.TOOLS
    assert tools.pages.currentWidget() is owner
    assert job.state == "stopped"
    assert resumed == []


def test_home_continue_opens_stopped_selected_track_research(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from beatneat.application.research_outcomes import ResearchScope
    from beatneat.ui.background_workers import IdentificationWorker
    from beatneat.ui.research_page import CHOSEN

    def stop_without_provider(worker: IdentificationWorker) -> None:
        worker._cancellation_token.request_stop_after_current()
        worker.finished.emit(0, 0, 0, 0, 0, "stopped")

    monkeypatch.setattr(IdentificationWorker, "run", stop_without_provider)
    monkeypatch.setattr(window, "_provider_settings_ready", lambda: True)
    paths = (tmp_path / "Only this track.mp3",)
    window._research_paths = paths
    window.tools_wiring.show_research_page(Workspace.REVIEW)
    controller = window.identification_controller
    controller._scope_kind = CHOSEN
    controller._start_when_read = True
    controller._research_scope_ready("research_scope", (CHOSEN, ResearchScope(paths)))
    job = controller.job
    qtbot.waitUntil(job.can_continue)

    window.tools_wiring.show_genres_page()
    window.navigation.setCurrentRow(Workspace.HOME)
    window.shell.follow_window()
    button = window.shell.home.findChild(QPushButton, "homeJobIdentificationContinueButton")
    assert button is not None and button.isEnabled()
    button.click()

    assert window.navigation.currentRow() == Workspace.TOOLS
    assert window.tools_workspace.pages.currentWidget() is window.research_workspace
    assert window._resumable_identification_paths == paths
    assert job.state == "stopped"
    window.research_workspace.back_button.click()
    assert window.navigation.currentRow() == Workspace.REVIEW
