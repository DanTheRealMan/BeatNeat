"""0.8.63 (recovery-count): the desktop side of the slow wait before the first Apply.

A freshly started desktop has no recovery figures, so its first Apply's check (the one both the
single and the Bulk Apply make before their confirmation) waited for the start-up count of the
recovery folder. These tests use a slow fake walk that counts its calls:

* a fresh desktop counts the folder once, a few seconds after start-up and never during it, and
  its first Apply waits for that same count instead of starting another; Settings and a Review
  visit then find its figures;
* Settings stands on the count an Apply started instead of walking again;
* closing the window and a deploy stop the count cleanly, and Safe Mode never starts it;
* Home names the files counted so far while the count runs.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_v0774_background_startup import _QueueReads

import beatneat.application.recovery_capacity as recovery_capacity
import beatneat.application.recovery_count as shared_count
import beatneat.ui.main_window as main_window_module
from beatneat.application.recovery_capacity import RecoveryUsageCancelled
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace

_WAIT = 10.0
_WAIT_MS = 30_000


@pytest.fixture(autouse=True)
def _fresh_cache() -> object:
    recovery_capacity.clear_recovery_usage_cache()
    yield
    recovery_capacity.clear_recovery_usage_cache()


class _Walks:
    """A slow walk: counts its calls and threads; ``hold`` keeps it running, and it still ends
    on its ``cancelled`` (as the real walk does between two folders)."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.threads: list[str] = []
        self.hold = threading.Event()
        self.started = threading.Event()
        self.stopped = threading.Event()
        real = recovery_capacity._walk

        def walk(root: Path, cancelled):  # type: ignore[no-untyped-def]
            self.threads.append(threading.current_thread().name)
            self.started.set()
            deadline = time.monotonic() + _WAIT
            while not self.hold.is_set() and time.monotonic() < deadline:
                if cancelled is not None and cancelled():
                    self.stopped.set()
                    raise RecoveryUsageCancelled("The recovery usage measurement was cancelled.")
                time.sleep(0.01)
            return real(root, cancelled)

        monkeypatch.setattr(recovery_capacity, "_walk", walk)

    @property
    def count(self) -> int:
        return len(self.threads)


def _tree(root: Path) -> Path:
    for index in range(3):
        (root / f"operation-{index}").mkdir(parents=True)
        (root / f"operation-{index}" / "backup.mp3").write_bytes(b"x" * (index + 1))
    return root


def _window(
    qtbot: Any, tmp_path: Path, root: Path, *, defer: bool = True, **settings: object
) -> MainWindow:
    values: dict[str, object] = {
        "backup_directory": str(root),
        "recovery_limit_mode": "file_count",
        "recovery_usage_check": "background_refresh",
        "review_start_state": "all",
    }
    values.update(settings)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(
        factory,
        user_settings=UserSettings(**values),  # type: ignore[arg-type]
        defer_startup_work=defer,
    )
    qtbot.addWidget(window)
    return window


def _check_in_background(window: MainWindow, root: Path) -> tuple[threading.Thread, list[object]]:
    """The first Apply's capacity check, as both Apply preflights make it (on a worker)."""

    results: list[object] = []
    checking = threading.Thread(
        target=lambda: results.append(
            window.backup_controls.assess_recovery_capacity(
                root, planned_file_count=1, planned_bytes=1
            )
        ),
        daemon=True,
    )
    checking.start()
    return checking, results


def test_a_fresh_desktop_counts_once_and_its_first_apply_waits_for_that_count(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _QueueReads([]).install(monkeypatch)
    monkeypatch.setattr(main_window_module, "RECOVERY_COUNT_START_DELAY_MS", 300)
    root = _tree(tmp_path / "recovery")
    walks = _Walks(monkeypatch)
    window = _window(qtbot, tmp_path, root)
    # Nothing walks while the window is built: the count starts after start-up.
    assert walks.count == 0
    qtbot.waitUntil(walks.started.is_set, timeout=_WAIT_MS)
    qtbot.waitUntil(lambda: window.backup_controls._backup_usage_runner.busy, timeout=_WAIT_MS)
    assert walks.count == 1
    # The first Apply's check waits for that count; it starts no walk of its own.
    checking, results = _check_in_background(window, root)
    checking.join(0.5)
    assert checking.is_alive() and walks.count == 1
    # A Review visit meanwhile starts nothing either.
    window.navigation.setCurrentRow(Workspace.REVIEW)
    qtbot.wait(100)
    assert walks.count == 1
    walks.hold.set()
    checking.join(_WAIT)
    assessment = results[0]
    assert getattr(assessment, "allowed", False)
    assert getattr(assessment, "current_file_count", None) == 3
    status = window.settings_controls.backup_usage_status
    qtbot.waitUntil(lambda: status.text().startswith("3 files ·"), timeout=_WAIT_MS)
    # Settings and the next Apply answer from the same figures: one walk in all.
    window.backup_controls.refresh_backup_usage()
    second = window.backup_controls.assess_recovery_capacity(
        root, planned_file_count=1, planned_bytes=1
    )
    qtbot.wait(200)
    assert second.allowed and walks.count == 1


def test_settings_stands_on_the_count_an_apply_started(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _QueueReads([]).install(monkeypatch)
    root = _tree(tmp_path / "recovery")
    walks = _Walks(monkeypatch)
    walks.hold.set()
    # No backup directory at start-up: nothing is counted until an Apply asks.
    window = _window(qtbot, tmp_path, root, defer=False, backup_directory=None)
    qtbot.wait(100)
    assert walks.count == 0
    window._user_settings = window._user_settings.model_copy(update={"backup_directory": str(root)})
    walks.hold.clear()
    checking, results = _check_in_background(window, root)
    qtbot.waitUntil(walks.started.is_set, timeout=_WAIT_MS)
    # Settings opens while the Apply's count runs: it waits for that count ...
    window.settings_controls.backup_directory_setting.setText(str(root))
    panel = window.settings_controls.recovery_space
    assert panel.meters.isHidden()
    window.backup_controls.refresh_backup_usage()
    assert "Counting…" in panel.heading.text()
    assert panel.meters.isHidden()
    qtbot.waitUntil(lambda: window.backup_controls._backup_usage_runner.busy, timeout=_WAIT_MS)
    walks.hold.set()
    checking.join(_WAIT)
    status = window.settings_controls.backup_usage_status
    qtbot.waitUntil(lambda: status.text().startswith("3 files ·"), timeout=_WAIT_MS)
    # ... and stands on it: before 0.8.63 it walked the whole folder a second time.
    assert results and walks.count == 1
    measurement = window.backup_controls._backup_usage_measurement
    assert measurement is not None and measurement.journal_mark is not None


def test_closing_the_window_stops_the_count_cleanly(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _QueueReads([]).install(monkeypatch)
    root = _tree(tmp_path / "recovery")
    walks = _Walks(monkeypatch)
    window = _window(qtbot, tmp_path, root, defer=False)
    qtbot.waitUntil(walks.started.is_set, timeout=_WAIT_MS)
    controls = window.backup_controls
    assert controls._backup_usage_runner.busy
    # While it counts, Settings names the files and folders counted so far.
    key = recovery_capacity.recovery_root_key(root)
    with recovery_capacity._USAGE_CACHE_LOCK:
        recovery_capacity._WALK_PROGRESS[key] = 40
        recovery_capacity._WALK_FILES[key] = 900
    status = window.settings_controls.backup_usage_status
    try:
        qtbot.waitUntil(
            lambda: status.text() == "Counting the recovery folder… 900 files so far · 40 folders",
            timeout=_WAIT_MS,
        )
    finally:
        with recovery_capacity._USAGE_CACHE_LOCK:
            recovery_capacity._WALK_PROGRESS.pop(key, None)
            recovery_capacity._WALK_FILES.pop(key, None)
    window.close()
    # Before 0.8.63 the count went on until the window was deleted.
    assert walks.stopped.wait(_WAIT)
    qtbot.waitUntil(lambda: not controls._backup_usage_runner.busy, timeout=_WAIT_MS)
    assert walks.count == 1
    # Nothing starts again once the window is closing.
    controls.start_recovery_count()
    controls.warm_recovery_figures()
    qtbot.wait(100)
    assert walks.count == 1 and not recovery_capacity.recovery_walk_in_flight(root)


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (RecoveryUsageCancelled("Interrupted."), "Counting stopped: BeatNeat is being updated"),
        (OSError("Volume cancelled the read."), "Backup usage is unavailable"),
    ],
)
def test_a_stop_during_a_count_only_hides_a_real_cancellation(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception, expected: str
) -> None:
    _QueueReads([]).install(monkeypatch)

    def interrupted(_root: Path, *, cancelled: Any, **kwargs: Any) -> None:
        cancelled.reason = shared_count.STOPPED_DEPLOY
        raise error

    monkeypatch.setattr("beatneat.ui.backup_controls.measure_recovery_usage", interrupted)
    window = _window(qtbot, tmp_path, _tree(tmp_path / "recovery"), defer=False)
    controls = window.backup_controls
    qtbot.waitUntil(lambda: controls.count_stop.reason is not None, timeout=_WAIT_MS)
    qtbot.waitUntil(lambda: not controls._backup_usage_runner.busy, timeout=_WAIT_MS)
    assert window.settings_controls.backup_usage_status.text() == expected
    assert controls._backup_usage_requested is None


def test_a_deploy_stops_the_count_and_says_so(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _QueueReads([]).install(monkeypatch)
    monkeypatch.setattr(shared_count, "DEPLOY_POLL_SECONDS", 0.05)
    root = _tree(tmp_path / "recovery")
    walks = _Walks(monkeypatch)
    window = _window(qtbot, tmp_path, root, defer=False)
    qtbot.waitUntil(walks.started.is_set, timeout=_WAIT_MS)
    controls = window.backup_controls
    # The automation server publishes its restart reservation before it drains (a deploy).
    (tmp_path / "server-restart-pending.json").write_text("{}", encoding="utf-8")
    assert walks.stopped.wait(_WAIT)
    status = window.settings_controls.backup_usage_status
    qtbot.waitUntil(lambda: status.text().startswith("Counting stopped"), timeout=_WAIT_MS)
    assert status.text() == "Counting stopped: BeatNeat is being updated"
    assert not controls._backup_usage_runner.busy and walks.count == 1
    # The deploy is over (the reservation is gone): the next visit counts again.
    (tmp_path / "server-restart-pending.json").unlink()
    qtbot.wait(100)
    walks.hold.set()
    controls.refresh_backup_usage()
    qtbot.waitUntil(lambda: status.text().startswith("3 files ·"), timeout=_WAIT_MS)
    assert walks.count == 2


def test_safe_mode_never_starts_the_count(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _QueueReads([]).install(monkeypatch)
    root = _tree(tmp_path / "recovery")
    walks = _Walks(monkeypatch)
    walks.hold.set()
    window = _window(qtbot, tmp_path, root, defer=False)
    qtbot.waitUntil(lambda: not window.backup_controls._backup_usage_runner.busy, timeout=_WAIT_MS)
    counted = walks.count
    window._safe_mode = True
    window.backup_controls._backup_usage_measurement = None
    window.backup_controls._backup_usage_requested = None
    window.backup_controls.start_recovery_count()
    qtbot.wait(100)
    assert walks.count == counted


def test_home_names_the_files_counted_so_far(qtbot: Any, tmp_path: Path) -> None:
    root = _tree(tmp_path / "recovery")
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(backup_directory=str(root)),
    )
    qtbot.addWidget(window)
    controls = window.backup_controls
    qtbot.waitUntil(lambda: not controls._backup_usage_runner.busy, timeout=_WAIT_MS)
    qtbot.wait(100)
    recovery_capacity.clear_recovery_usage_cache()
    controls._backup_usage_measurement = None
    key = recovery_capacity.recovery_root_key(root)
    with recovery_capacity._USAGE_CACHE_LOCK:
        recovery_capacity._WALKS_IN_FLIGHT[key] = threading.Event()
        recovery_capacity._WALK_PROGRESS[key] = 40
        recovery_capacity._WALK_FILES[key] = 12_400
    try:
        # Before 0.8.63: "being measured in the background", however long the count ran.
        assert controls.home_recovery_line() == (
            "Recovery folder: being counted · 12,400 files so far"
        )
        with recovery_capacity._USAGE_CACHE_LOCK:
            recovery_capacity._WALK_FILES.pop(key)
        assert controls.home_recovery_line() == "Recovery folder: being counted in the background"
    finally:
        with recovery_capacity._USAGE_CACHE_LOCK:
            recovery_capacity._WALKS_IN_FLIGHT.pop(key, None)
            recovery_capacity._WALK_PROGRESS.pop(key, None)
            recovery_capacity._WALK_FILES.pop(key, None)
