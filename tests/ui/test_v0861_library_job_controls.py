"""0.8.61: the Library's and Duplicates' long jobs have Start, Pause, Continue and Cancel.

There is no Stop. Pause ends a job at its next safe point
and keeps what is left for Continue; Cancel asks first and forgets it, so the next Start begins
fresh; Start on a paused job asks "Continue from N of M" or "Start over". These tests drive the
controllers' own end handlers with fake results (no worker thread runs):

* the scan keeps its paused scan for Continue and forgets it after a Cancel;
* fingerprinting goes on with exactly the files a Pause left (none repeated, none skipped), and
  a Cancel leaves nothing to continue;
* Start on a paused job asks first, and Start over discards the paused work;
* Full Auto and Auto Deduplicate keep their confirmed work left after a Pause and forget it
  after a Cancel; the Full Auto worker pauses the server's run for a Pause and cancels it only
  for a Cancel.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from beatneat.application.look_alikes import ChosenFile, ChosenGroup
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.background_workers import FullAutoWorker, ScanCancellationToken
from beatneat.ui.job_choices import answer_with
from beatneat.ui.look_alikes_controller import Removed
from beatneat.ui.main_window import MainWindow


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> MainWindow:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    built = MainWindow(session_factory)
    qtbot.addWidget(built)
    return built


class _ScanResult:
    def __init__(self, job_id: str, files_seen: int) -> None:
        self.cancelled = True
        self.job_id = job_id
        self.files_seen = files_seen


def _pause_like_the_worker(window: MainWindow, *, cancel: bool) -> None:
    """The scan job as its Pause or Cancel leaves it before the worker's result arrives."""

    job = window.scan_controller.job
    job.begin(100)
    job.busy = lambda: True
    job.cancellation = ScanCancellationToken()
    if cancel:
        assert job.cancel()
    else:
        assert job.pause()
    assert job.cancellation.should_stop_after_current()


def test_a_paused_scan_keeps_its_place_and_a_cancelled_one_forgets_it(
    window: MainWindow,
) -> None:
    scan = window.scan_controller
    _pause_like_the_worker(window, cancel=False)
    assert scan.job.state == "stopping"
    scan._on_scan_finished(_ScanResult("a" * 32, 40))
    assert scan._stopped_scan_job_id == "a" * 32
    assert window.status_label.text().startswith("Scan paused after 40 files")
    assert "Stop" not in window.status_label.text()
    scan.job.busy = None
    scan.job.release()
    assert scan.job.state == "stopped" and scan.job.can_continue() and scan.job.can_cancel()
    strip = window.job_surface_controller.strip_jobs
    strip.refresh()
    assert "Paused" in strip.text() and "Finished" not in strip.text()

    # Cancel of the paused scan forgets it at once: the next scan starts over.
    assert scan.job.cancel()
    assert scan._stopped_scan_job_id is None
    assert scan.job.state == "idle" and not scan.job.can_continue()

    _pause_like_the_worker(window, cancel=True)
    assert scan.job.state == "cancelling"
    scan._on_scan_finished(_ScanResult("b" * 32, 12))
    assert scan._stopped_scan_job_id is None
    assert window.status_label.text().startswith("Scan cancelled after 12 files")
    scan.job.busy = None
    scan.job.release()
    assert scan.job.state == "idle" and not scan.job.can_continue()


def test_start_on_a_paused_scan_asks_continue_or_start_over(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    scan = window.scan_controller
    scan._stopped_scan_job_id = "c" * 32
    scan.job.begin(10)
    scan.job.advance(4)
    # As a Pause leaves it once its worker has ended.
    scan.job.state = "stopped"
    resumed: list[str] = []
    fresh: list[object] = []
    monkeypatch.setattr(
        window.job_surface_controller, "resume_scan_job", lambda job_id: resumed.append(job_id)
    )
    monkeypatch.setattr(
        window, "_operation_scope_from_selection", lambda: ([], (tmp_path / "a.mp3",))
    )
    monkeypatch.setattr(scan, "start_scan_scope", lambda *args, **kwargs: fresh.append(args))

    with answer_with(start="continue") as asked:
        scan.start_scan()
    assert len(asked) == 1
    assert asked[0].continue_label == "Continue from 4 of 10 files"  # type: ignore[union-attr]
    assert resumed == ["c" * 32] and not fresh

    scan._stopped_scan_job_id = "d" * 32
    scan.job.state = "stopped"
    with answer_with(start="start_over") as asked:
        scan.start_scan()
    assert len(asked) == 1 and resumed == ["c" * 32]
    assert scan._stopped_scan_job_id is None and len(fresh) == 1

    scan._stopped_scan_job_id = "e" * 32
    scan.job.state = "stopped"
    with answer_with(start=None):
        scan.start_scan()
    # Not now: nothing started, the paused scan is kept.
    assert scan._stopped_scan_job_id == "e" * 32 and len(fresh) == 1


def test_fingerprinting_continues_with_exactly_the_files_a_pause_left(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    controller = window.fingerprint_controller
    paths = tuple(tmp_path / f"{index}.mp3" for index in range(5))
    controller._fingerprint_paths = paths
    controller.job.begin(len(paths))
    controller.job.busy = lambda: True
    controller.job.advance(2)
    # Pause ends the job after its current file and keeps the rest (no Stop).
    assert controller.job.pause() and controller.job.state == "stopping"
    controller._fingerprint_done = 2
    controller._on_fingerprint_finished(2, 0, 0, True)
    assert controller._fingerprint_left == paths[2:]
    assert window.status_label.text().startswith("Fingerprinting paused")
    controller.job.busy = None
    controller.job.release()
    started: list[tuple[tuple[Path, ...], bool]] = []
    monkeypatch.setattr(
        controller,
        "start_fingerprinting_paths",
        lambda batch, *, automatic, carried=False: started.append((batch, carried)),
    )
    assert controller.job.continue_()
    # None repeated, none skipped, and the line goes on over the whole scope.
    assert started == [(paths[2:], True)]

    # A Cancel leaves nothing to continue (the fingerprints stored so far stay).
    controller._fingerprint_paths = paths
    controller.job.begin(len(paths))
    controller.job.busy = lambda: True
    assert controller.job.cancel()
    controller._fingerprint_done = 3
    controller._on_fingerprint_finished(3, 0, 0, True)
    assert controller._fingerprint_left == ()
    assert window.status_label.text().startswith("Fingerprinting cancelled")
    controller.job.busy = None
    controller.job.release()
    assert not controller.job.can_continue()


@pytest.mark.parametrize("reason", ["unresolved_count", "manual_release_review_count", None])
def test_full_auto_with_no_writes_does_not_announce_verified_writes(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch, reason: str | None
) -> None:
    messages = []
    monkeypatch.setattr(window.shell, "announce", lambda *args, **_: messages.append(args))
    result = {"count": 1, "applied_count": 0, reason or "no_change_count": 1}
    window.full_auto_controller._on_full_auto_finished(result)
    title, detail = messages[-1]
    assert "No changes applied" in title
    assert "verified" not in detail
    panel = window.library_page.full_auto_decision_panel
    assert panel.summary_label.wordWrap()
    if reason:
        assert "Check the results in Library. Some tracks may still need Review." in detail
        assert "0 need attention" not in window.status_label.text()
        assert panel.state_badge.text() == "Attention"
    else:
        assert panel.state_badge.text() == "Completed"


def test_full_auto_keeps_the_tracks_a_pause_left_and_a_cancel_forgets_them(
    window: MainWindow, tmp_path: Path
) -> None:
    controller = window.full_auto_controller
    batch = tuple((tmp_path / f"{index}.mp3").absolute() for index in range(3))
    controller._full_auto_batch = batch
    controller._full_auto_done = {batch[0]}
    controller.job.begin(len(batch))
    controller.job.busy = lambda: True
    assert controller.job.pause() and controller.job.state == "stopping"
    controller._on_full_auto_finished({"cancelled": True, "applied_count": 1, "count": 1})
    assert controller._full_auto_left == batch[1:]
    assert window.status_label.text().startswith("Full Auto Process paused · 1 applied")
    controller.job.busy = None
    controller.job.release()
    assert controller.job.can_continue() and controller.job.can_cancel()
    assert controller.job.controls.writes_files

    controller.job.begin(len(batch))
    controller.job.busy = lambda: True
    controller.job.cancellation = ScanCancellationToken()
    assert controller.job.cancel()
    controller._on_full_auto_finished({"cancelled": True, "applied_count": 1, "count": 1})
    assert controller._full_auto_left == ()
    assert "cancelled" in window.status_label.text()
    controller.job.busy = None
    controller.job.cancellation = None
    controller.job.release()
    assert not controller.job.can_continue()


def test_the_full_auto_worker_pauses_the_servers_run_and_cancels_it_only_for_a_cancel() -> None:
    token = ScanCancellationToken()
    worker: Any = SimpleNamespace(_cancellation_token=token)
    control = FullAutoWorker._server_control
    assert control(worker) is None
    token.request_stop_after_current()
    assert control(worker) == "pause"
    # Closing the window asks both; the run stays paused on the server for Continue.
    token.request_cancel()
    assert control(worker) == "pause"
    # An end without a Cancel (the token's cancel alone) keeps the run paused too.
    ended = ScanCancellationToken()
    worker._cancellation_token = ended
    ended.request_cancel()
    assert control(worker) == "pause"
    # Only a Cancel (WindowJob.cancel asks the token to discard) cancels the server's run.
    cancelled = ScanCancellationToken()
    worker._cancellation_token = cancelled
    cancelled.request_discard()
    cancelled.request_cancel()
    assert control(worker) == "cancel"


def test_auto_deduplicate_keeps_the_groups_a_pause_left_and_a_cancel_forgets_them(
    window: MainWindow, tmp_path: Path
) -> None:
    controller = window.look_alikes_controller
    controller.open_tool()
    group = ChosenGroup(
        "f" * 64,
        180_000,
        (ChosenFile(tmp_path / "keep.mp3", 1, 1),),
        (ChosenFile(tmp_path / "copy.mp3", 1, 1),),
    )
    job = controller.dedupe_job
    assert job.controls.writes_files and job.controls.keeps_on_pause
    job.begin(2)
    job.busy = lambda: True
    assert job.pause()
    job.busy = None
    controller._on_auto_deduplicate_finished(Removed({}, left=(group,)))
    assert controller.dedupe_durable.ready()
    assert job.state == "stopped" and job.can_continue()

    job.begin(2)
    job.busy = lambda: True
    assert job.cancel()
    job.busy = None
    controller._on_auto_deduplicate_finished(Removed({}, left=(group,)))
    assert not controller.dedupe_durable.ready()
    assert not job.can_continue() and job.state == "idle"


def test_the_library_jobs_name_no_stop(window: MainWindow) -> None:
    """Plain words: no job of these controllers names a Stop in its controls' tooltips."""

    jobs = [
        window.scan_controller.job,
        window.scan_controller.coverage_job,
        window.fingerprint_controller.job,
        window.identification_controller.job,
        window.library_processing_controller.job,
        window.audio_tools_controller.integrity_job,
        window.audio_tools_controller.frame_repair_job,
        window.audio_tools_controller.lossless_repair_job,
        window.full_auto_controller.job,
        window.full_auto_controller.undo_job,
        window.plex_sync_controller.sync_job,
        window.plex_sync_controller.removal_rescan_job,
        window.look_alikes_controller.exact_job,
        window.look_alikes_controller.dedupe_job,
    ]
    for job in jobs:
        words = " ".join(
            (
                job.controls.pause_tooltip(),
                job.controls.cancel_tooltip(),
                job.controls.continue_tooltip(),
            )
        )
        assert "Stop" not in words and "stop part-way" not in words, (job.key, words)
    assert window.library_page.cancel_identification_button.text() == "Cancel…"
    panel = window.library_page.full_auto_decision_panel
    assert panel.cancel_button.text() == "Cancel…" and not hasattr(panel, "stop_button")
