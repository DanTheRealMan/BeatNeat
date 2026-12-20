"""0.8.61 (part stuck-apply): the guard of the checks before an Apply.

Every step of the checks shows its time and progress, a step without progress past Cancel stalled
Apply checks after is cancelled, and a Cancel the running step does not answer leaves it behind: the
window is free at once and the step's late result is ignored, so nothing is ever written from it.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

import beatneat.ui.apply_check_guard as guard_module
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import thread_lifetime
from beatneat.ui.apply_check_guard import ApplyCheckGuard, elapsed_words
from beatneat.ui.main_window import MainWindow
from beatneat.ui.review_progress import STEP_PLAYLIST_SEARCH, STEP_READING_TAGS


class _Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


def test_the_guard_shows_time_and_progress_stops_a_stalled_step_and_leaves_a_deaf_one(
    qtbot: object,
) -> None:
    clock = _Clock()
    drawn: list[str] = []
    stalls: list[tuple[str, float]] = []
    left: list[bool] = []
    guard = ApplyCheckGuard(
        render=drawn.append,
        limit_seconds=lambda: 300.0,
        running=lambda: True,
        on_stall=lambda step, limit: stalls.append((step, limit)),
        on_leave_behind=lambda: left.append(True),
        clock=clock,
    )
    guard.begin("Reading the file and building the exact change…")
    guard.step(STEP_PLAYLIST_SEARCH)
    clock.now += 1
    guard.detail("1,000 folders")
    assert drawn[-1] == f"{STEP_PLAYLIST_SEARCH} · 1,000 folders"
    clock.now += 125
    guard.detail("9,000 folders")
    assert drawn[-1] == f"{STEP_PLAYLIST_SEARCH} · 9,000 folders · 2 min 06 s"
    # The search keeps counting: no stall, however long it runs.
    for _ in range(10):
        clock.now += 200
        guard.detail(f"{int(clock.now)} folders")
        guard.tick()
    assert stalls == []
    # The count stops: five minutes later the step is stopped, named.
    clock.now += 299
    guard.tick()
    assert stalls == []
    clock.now += 2
    guard.tick()
    assert stalls == [(STEP_PLAYLIST_SEARCH, 300.0)]
    # Stop: the step gets a few seconds to answer, then it is left behind.
    guard.stop_requested()
    clock.now += guard_module.LEAVE_BEHIND_SECONDS - 0.5
    guard.tick()
    assert left == []
    clock.now += 1
    guard.tick()
    assert left == [True]
    guard.end()
    assert not guard.active
    assert elapsed_words(3_725) == "1 h 02 min"


def _window(qtbot: object, tmp_path: Path) -> MainWindow:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    return window


def _wait_for_detached_threads(qtbot: object) -> None:
    # Ended and reaped: a thread that ended but is still held for reaping counts for the next
    # test in the same process (tests/ui/test_v0744_window_thread_lifetime.py counts them all).
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: thread_lifetime.detached_thread_count() == 0, timeout=10_000
    )


def test_stop_frees_the_window_from_a_step_that_never_answers_and_ignores_its_result(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(guard_module, "LEAVE_BEHIND_SECONDS", 0.2)
    window = _window(qtbot, tmp_path)
    controller = window.review_apply_controller
    controller._check_guard._timer.setInterval(50)
    entered = threading.Event()
    release = threading.Event()

    def deaf_check() -> object:
        # A read stuck in the system (or a parser loop): it never looks at Stop.
        entered.set()
        release.wait(30)
        return object()

    controller._file_workflow_operation_id = "e" * 32
    controller._start_file_preflight(deaf_check, action="apply", status="Preparing")
    qtbot.waitUntil(entered.is_set, timeout=5_000)  # type: ignore[attr-defined]
    assert controller.busy()
    late: list[object] = []
    monkeypatch.setattr(controller, "_on_file_preflight_finished", late.append)

    started = time.monotonic()
    controller.stop_preflight()
    qtbot.waitUntil(lambda: not controller.busy(), timeout=5_000)  # type: ignore[attr-defined]
    assert time.monotonic() - started < 4
    status = window.review_page.review_action_status
    assert "cancelled before writing" in status.text()
    assert "did not answer the Cancel" in status.toolTip()
    assert controller._file_workflow_operation_id is None
    assert thread_lifetime.running_detached_threads() == 1

    # The step answers at last: its result is of an older check and is ignored.
    release.set()
    _wait_for_detached_threads(qtbot)
    qtbot.wait(200)  # type: ignore[attr-defined]
    assert late == []
    assert not controller.busy()


def test_a_step_without_progress_past_the_limit_stops_the_checks_and_names_the_step(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(guard_module, "LEAVE_BEHIND_SECONDS", 0.2)
    window = _window(qtbot, tmp_path)
    controller = window.review_apply_controller
    controller._check_guard._timer.setInterval(50)
    controller._check_guard._limit_seconds = lambda: 0.4
    entered = threading.Event()
    release = threading.Event()

    def stalled_check() -> object:
        controller._preflight_step(STEP_READING_TAGS)
        entered.set()
        release.wait(30)
        return object()

    controller._file_workflow_operation_id = "f" * 32
    controller._start_file_preflight(stalled_check, action="apply", status="Preparing")
    qtbot.waitUntil(entered.is_set, timeout=5_000)  # type: ignore[attr-defined]
    qtbot.waitUntil(lambda: not controller.busy(), timeout=8_000)  # type: ignore[attr-defined]
    status = window.review_page.review_action_status
    assert "a check stalled" in status.text()
    assert "Reading the file's current tags made no progress for 0 s" in status.toolTip()
    assert "Nothing was changed and the approval stays" in status.toolTip()
    release.set()
    _wait_for_detached_threads(qtbot)


def test_the_progress_line_shows_the_step_its_folders_and_its_time(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(guard_module, "SHOW_ELAPSED_SECONDS", 0.1)
    window = _window(qtbot, tmp_path)
    controller = window.review_apply_controller
    controller._check_guard._timer.setInterval(50)
    counted = threading.Event()
    release = threading.Event()

    def counting_check() -> object:
        controller._preflight_step(STEP_PLAYLIST_SEARCH)
        for folders in (1_000, 2_000, 3_000):
            controller._preflight_detail_at = 0.0
            controller._preflight_folders(folders)
            time.sleep(0.05)
        counted.set()
        while not release.is_set():
            # A cooperative step: it stops at its next step once Stop was pressed.
            controller._preflight_step(STEP_PLAYLIST_SEARCH)
            time.sleep(0.05)
        return object()

    controller._start_file_preflight(counting_check, action="apply", status="Preparing")
    line = window.review_page.review_progress
    qtbot.waitUntil(counted.is_set, timeout=5_000)  # type: ignore[attr-defined]
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: "3,000 folders" in line.text() and line.text().endswith(" s"), timeout=5_000
    )
    assert STEP_PLAYLIST_SEARCH in line.text()
    controller.stop_preflight()
    qtbot.waitUntil(lambda: not controller.busy(), timeout=5_000)  # type: ignore[attr-defined]
    release.set()
    assert "cancelled before writing" in window.review_page.review_action_status.text()
    # It answered the Stop itself: nothing was left behind.
    assert "did not answer" not in window.review_page.review_action_status.toolTip()
    assert thread_lifetime.running_detached_threads() == 0


def test_the_apply_check_asks_under_the_settings_spelling_of_the_recovery_folder(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Parent components in Settings and their normalized spelling name the same cached walk.
    import beatneat.application.recovery_capacity as recovery_capacity
    from beatneat.config import UserSettings

    recovery = tmp_path / "recovery"
    (recovery / "operation").mkdir(parents=True)
    (recovery / "operation" / "backup.mp3").write_bytes(b"x")
    (tmp_path / "elsewhere").mkdir()
    spelled = tmp_path / "elsewhere" / ".." / "recovery"
    assert recovery_capacity.recovery_root_key(spelled) == recovery_capacity.recovery_root_key(
        recovery
    )
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(
            backup_directory=str(spelled),
            recovery_usage_check="background_refresh",
            recovery_usage_refresh_minutes=15,
        ),
    )
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    recovery_capacity.clear_recovery_usage_cache()
    walks: list[Path] = []
    real_walk = recovery_capacity._walk

    def counted(root: Path, cancelled):  # type: ignore[no-untyped-def]
        walks.append(root)
        return real_walk(root, cancelled)

    monkeypatch.setattr(recovery_capacity, "_walk", counted)
    try:
        recovery_capacity.measure_recovery_usage(spelled.absolute())
        assert len(walks) == 1
        assessment = window.backup_controls.assess_recovery_capacity(
            recovery, planned_file_count=1, planned_bytes=10
        )
        assert assessment.allowed
        assert len(walks) == 1
    finally:
        recovery_capacity.clear_recovery_usage_cache()
