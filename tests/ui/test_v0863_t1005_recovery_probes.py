"""T1005 (Codex's 0.8.63 write-path review): the recovery-count findings, one probe each.

Codex's source-review probes, kept as written, with
companions that pin the other side of each fix. Run in the offscreen lane, one file at a time.

* Finding 6: a failed required refresh cannot bypass the stale figures' headroom.
* Finding 11: the server's start-up count leaves another caller's walk at once when it is
  stopped, and its close waits a bounded time for its own walk.
* Finding 12: the safety bound stops a listing as it is read, not after.
* Finding 8: an Apply's recovery reservation has one owner: it goes back whenever no backup was
  kept (a declined confirmation, a write that could not start, a write that released its backup)
  and stays counted while a backup does.
* The re-check's Cancel: while the write waits for a count, the Apply's line offers Cancel, which
  ends it with nothing written.
"""

import threading
import time
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtWidgets import QListWidget, QMessageBox, QTableView
from tests.ui.test_main_window import _approve_current_review_for_apply
from tests.ui.test_v0863_recovery_recheck_ui import (
    _apply,
    _library_window,
    _reservations,
    _title,
)

from beatneat.application import recovery_capacity as capacity
from beatneat.application.recovery_capacity import recovery_root_key
from beatneat.automation import recovery_count_start
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.ui import job_choices
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.recovery_recheck import ApplyReservation


@pytest.fixture(autouse=True)
def clear_capacity_cache():
    capacity.clear_recovery_usage_cache()
    yield
    capacity.clear_recovery_usage_cache()


def _aged_figures(root: Path, *, seconds: float) -> None:
    root.mkdir()
    for index in range(3):
        (root / f"{index}.backup").write_bytes(b"synthetic")
    capacity.measure_recovery_usage(root, journal_mark=lambda: (0,))
    with capacity._USAGE_CACHE_LOCK:
        cache = capacity._USAGE_CACHE[capacity.recovery_root_key(root)]
        cache.walk_started -= seconds
        cache.walk_finished -= seconds


def _unavailable_walks(monkeypatch: pytest.MonkeyPatch) -> None:
    def unavailable(*_args, **_kwargs):
        raise capacity.RecoveryCapacityError(
            "The recovery location could not be inspected.", transient=True
        )

    # Prevent the speculative refresh from racing the explicitly required refresh.
    monkeypatch.setattr(capacity, "start_background_walk", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(capacity, "_walk", unavailable)


def test_a_failed_required_refresh_cannot_bypass_stale_headroom(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "recovery"
    root.mkdir()
    for index in range(3):
        (root / f"{index}.backup").write_bytes(b"synthetic")
    capacity.measure_recovery_usage(root, journal_mark=lambda: (0,))
    with capacity._USAGE_CACHE_LOCK:
        cache = capacity._USAGE_CACHE[capacity.recovery_root_key(root)]
        cache.walk_started -= 780
        cache.walk_finished -= 780

    def unavailable(*_args, **_kwargs):
        raise capacity.RecoveryCapacityError(
            "The recovery location could not be inspected.", transient=True
        )

    # Prevent the speculative refresh from racing the explicitly required refresh.
    monkeypatch.setattr(capacity, "start_background_walk", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(capacity, "_walk", unavailable)
    try:
        assessment = capacity.assess_recovery_capacity(
            root,
            mode="file_count",
            maximum_file_count=5,
            maximum_bytes=100_000,
            planned_file_count=1,
            planned_bytes=10,
            usage_cache_seconds=1800,
            fresh_seconds=600,
            usage_check="background_refresh",
            refresh_seconds=1800,
            headroom_percent=50,
            answer_from_figures=True,
            journal_mark=lambda: (1,),
        )
    except capacity.RecoveryCapacityError:
        return
    assert not assessment.allowed


@pytest.mark.parametrize("answer_from_figures", [True, False])
def test_the_last_figures_still_stand_in_far_below_the_limits_and_say_why_near_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer_from_figures: bool
) -> None:
    """The other side of finding 6, for the desktop's check and the server's: a walk that fails
    for no fact about the folder still lets the last figures answer while the write stays the
    headroom below every limit; near a limit the refusal says why, on either check."""

    root = tmp_path / "recovery"
    _aged_figures(root, seconds=300)  # older than the 120 s reuse, within the 900 s fallback
    _unavailable_walks(monkeypatch)

    def check(maximum_file_count: int) -> capacity.RecoveryCapacityAssessment:
        return capacity.assess_recovery_capacity(
            root,
            mode="file_count",
            maximum_file_count=maximum_file_count,
            maximum_bytes=100_000,
            planned_file_count=1,
            planned_bytes=10,
            usage_cache_seconds=120,
            usage_check="walk_when_stale",
            headroom_percent=10,
            answer_from_figures=answer_from_figures,
        )

    far = check(1_000)
    assert far.allowed and far.current_file_count == 3
    near = check(4)  # 3 + 1 = 4 fits the limit but not 10% below it
    assert not near.allowed
    assert near.message.startswith("The recovery folder could not be counted again just now")


def test_safety_bound_stops_enumeration_of_an_oversized_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for index in range(8):
        (tmp_path / f"{index}.backup").write_bytes(b"x")
    with capacity.os.scandir(tmp_path) as listing:
        entries = tuple(listing)
    enumerated = 0
    original = capacity.os.scandir

    class Listing:
        def __iter__(self):
            nonlocal enumerated
            for entry in entries:
                enumerated += 1
                yield entry

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            self.close()

        def close(self):
            pass

    def scandir(path):
        if path == tmp_path:
            return Listing()
        return original(path)

    with monkeypatch.context() as patch:
        patch.setattr(capacity, "_MAX_SCANNED_ENTRIES", 3)
        patch.setattr(capacity.os, "scandir", scandir)
        with pytest.raises(capacity.RecoveryCapacityError, match="safety bound"):
            capacity.walk_here(tmp_path, None, threads=1)
    assert enumerated <= 4


def test_a_listing_retried_after_a_network_error_is_charged_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The other side of finding 12: a listing that fails part-way and is read again gives back
    what it charged, so a folder within the bound is never refused for its retries."""

    for index in range(3):
        (tmp_path / f"{index}.backup").write_bytes(b"x")
    original = capacity.os.scandir
    failures = [True]

    class Interrupted:
        def __init__(self, path):
            self._listing = original(path)

        def __iter__(self):
            for count, entry in enumerate(self._listing):
                if count == 2 and failures.pop() if failures else False:
                    raise OSError(64, "The specified network name is no longer available")
                yield entry

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            self._listing.close()

    def scandir(path):
        return Interrupted(path) if path == tmp_path else original(path)

    with monkeypatch.context() as patch:
        patch.setattr(capacity, "_MAX_SCANNED_ENTRIES", 4)  # 3 entries, read twice: 2 + 3
        patch.setattr(capacity, "_TRANSIENT_RETRY_DELAYS", (0.0, 0.0, 0.0))
        patch.setattr(capacity, "is_transient_error", lambda error: error.errno == 64)
        patch.setattr(capacity.os, "scandir", scandir)
        assert capacity.walk_here(tmp_path, None, threads=1) == (3, 3)


@pytest.mark.parametrize("stop", ["shutdown", "drain"])
def test_startup_observer_detaches_from_someone_elses_walk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stop: str
) -> None:
    entered, other_walk_finished = Event(), Event()

    class Readiness:
        draining = False

    class Paths:
        backup_directory = str(tmp_path)
        data_dir = tmp_path

    class Service:
        writer_readiness = Readiness()
        paths = Paths()

        def _settings(self):
            return self.paths

        def warm_recovery_figures(self, **_kwargs):
            return {"status": "walk_in_flight"}

    def has_walk(_root):
        entered.set()
        return not other_walk_finished.is_set()

    monkeypatch.setattr(recovery_count_start, "recovery_walk_in_flight", has_walk)
    service = Service()
    count = recovery_count_start.ServerRecoveryCount(service, delay_seconds=0)
    count.start()
    try:
        assert entered.wait(5)
        if stop == "drain":
            service.writer_readiness.draining = True
        else:
            count.close()
        count.join(2)
        assert count.state()["state"] == "stopped"
    finally:
        other_walk_finished.set()
        count.close()
        count.join(5)


def test_the_shutdown_waits_a_bounded_time_for_the_counts_own_walk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The other side of finding 11: the count's own walk is stopped by the shutdown and waited
    for (it ends at its next folder), within the close's bound, before the server tears down."""

    root = tmp_path / "recovery"
    root.mkdir()
    (root / "one.backup").write_bytes(b"x")
    walking, ended = Event(), Event()

    def walk(_root, cancelled):
        walking.set()
        while not (cancelled is not None and cancelled()):
            time.sleep(0.01)
        ended.set()
        raise capacity.RecoveryUsageCancelled("The recovery usage measurement was cancelled.")

    monkeypatch.setattr(capacity, "_walk", walk)
    settings = UserSettings(backup_directory=str(root), recovery_usage_check="background_refresh")
    service = SimpleNamespace(
        _settings=lambda: settings,
        writer_readiness=SimpleNamespace(draining=False),
        paths=SimpleNamespace(data_dir=tmp_path),
    )
    service.warm_recovery_figures = lambda **options: AutomationService.warm_recovery_figures(
        service, **options
    )
    count = recovery_count_start.ServerRecoveryCount(service, delay_seconds=0)
    count.start()
    assert walking.wait(5)
    started = time.monotonic()
    count.close(wait_seconds=recovery_count_start.CLOSE_WAIT_SECONDS)
    assert time.monotonic() - started <= recovery_count_start.CLOSE_WAIT_SECONDS + 0.5
    assert ended.is_set()  # its own walk was stopped before the close returned
    assert count.state()["state"] == "stopped"
    assert not any(
        thread.name == "mp3-cleaner-recovery-count" and thread.is_alive()
        for thread in threading.enumerate()
    )


# --- finding 8: one owner for an Apply's reservation -------------------------------------------


def test_cancelled_apply_confirmation_releases_capacity(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, song, backups = _library_window(qtbot, tmp_path, monkeypatch, maximum_files=4)
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.No)
    before = song.read_bytes()

    _apply(qtbot, window)

    assert _title(song) == ["Old title"]
    assert song.read_bytes() == before
    assert _reservations(backups) == []


def test_a_write_that_cannot_start_gives_its_reservation_back(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, song, backups = _library_window(qtbot, tmp_path, monkeypatch, maximum_files=4)
    before = song.read_bytes()
    busy = [False]
    blocking_job = window._blocking_job_key
    monkeypatch.setattr(
        window,
        "_blocking_job_key",
        lambda **options: "scan" if busy[0] else blocking_job(**options),
    )

    def confirm(*_args: object) -> QMessageBox.StandardButton:
        busy[0] = True  # another job starts while the confirmation is open
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", confirm)
    _apply(qtbot, window)
    assert _title(song) == ["Old title"]
    assert song.read_bytes() == before
    assert _reservations(backups) == []


@pytest.mark.parametrize(("strategy", "kept"), [("full_file", [1]), ("database_history", [])])
def test_a_written_apply_keeps_its_reservation_only_while_its_backup_stays(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, strategy: str, kept: list[int]
) -> None:
    window, song, backups = _library_window(qtbot, tmp_path, monkeypatch, maximum_files=1_000)
    window._user_settings = window._user_settings.model_copy(update={"backup_strategy": strategy})
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    _apply(qtbot, window)
    assert _title(song) == ["Reviewed title"]
    # Full-file backups stay in the folder (counted until the next count includes them); the
    # database history keeps none, so nothing stays reserved.
    assert [files for _order, files, _bytes in _reservations(backups)] == kept


def test_a_check_that_reserves_after_its_apply_ended_gives_it_back_at_once(
    tmp_path: Path,
) -> None:
    root = tmp_path / "recovery"
    root.mkdir()
    (root / "one.backup").write_bytes(b"x")
    capacity.measure_recovery_usage(root, journal_mark=lambda: (0,))
    owner = ApplyReservation()
    hold = owner.holder(root)
    owner.give_back()  # the Apply was cancelled; its check was left behind
    order = capacity._reserve(root, 1, 10)
    assert order is not None
    hold(order)
    assert _reservations(root) == []
    assert owner.ended and owner.held() == ()
    # Continue after a Pause runs the checks again: the same Apply holds again.
    owner.reopen()
    again = capacity._reserve(root, 1, 10)
    assert again is not None
    hold(again)
    assert owner.held() == ((root, again),) and len(_reservations(root)) == 1
    owner.give_back()
    assert _reservations(root) == []


# --- the re-check's Cancel ---------------------------------------------------------------------


def test_cancel_ends_the_rechecks_wait_for_a_count_with_nothing_written(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 3 counted + this Apply's 1 = 4: within the limit but not 10% below it, so figures older
    # than ten minutes need a new count before the write.
    window, song, backups = _library_window(qtbot, tmp_path, monkeypatch, maximum_files=4)
    hold = Event()
    counting = Event()
    real_walk = capacity._walk

    def slow_walk(root: Path, cancelled):  # type: ignore[no-untyped-def]
        counting.set()
        while not hold.is_set():
            if cancelled is not None and cancelled():
                raise capacity.RecoveryUsageCancelled("cancelled")
            time.sleep(0.01)
        return real_walk(root, cancelled)

    def confirmation_left_open(*_args: object) -> QMessageBox.StandardButton:
        with capacity._USAGE_CACHE_LOCK:
            cached = capacity._USAGE_CACHE[recovery_root_key(backups)]
            cached.walk_started -= 660.0
            cached.walk_finished -= 660.0
        monkeypatch.setattr(capacity, "_walk", slow_walk)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", confirmation_left_open)
    monkeypatch.setattr(job_choices, "confirm_cancel", lambda *_args, **_kwargs: True)
    line = window.review_page.review_progress
    try:
        window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
        window.findChild(QTableView, "reviewQueueTable").selectRow(0)
        _approve_current_review_for_apply(window).click()
        qtbot.waitUntil(counting.is_set, timeout=30_000)
        # The write waits for the count and says so, with Cancel (the write itself can't be).
        qtbot.waitUntil(lambda: not line.cancel_button.isHidden(), timeout=30_000)
        assert line.step_text().startswith("Checking")
        assert window._file_mutation_thread is not None
        line.cancel()
        qtbot.waitUntil(lambda: window._file_mutation_thread is None, timeout=30_000)
    finally:
        hold.set()
    status = window.review_page.review_action_status
    assert status.text() == "Apply cancelled before writing · source unchanged; the approval stays"
    assert _title(song) == ["Old title"]
    assert _reservations(backups) == []
    assert not tuple(backups.glob("*/song.mp3"))
