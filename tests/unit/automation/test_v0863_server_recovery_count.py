"""0.8.63 (recovery-count, follow-up): the automation API server's start-up count.

A freshly started server had no recovery figures, so its first write's check walked the whole
recovery folder first (every deploy restarts the server). ``ServerRecoveryCount`` counts it once
after start-up, in a child process at low priority. These tests count walks (never time them):

* nothing walks during start-up: the count waits its delay;
* the first write's check waits for that count and reuses its figures (one walk in all), and the
  next check reuses them too;
* a drain, a deploy and the shutdown stop the count at its next folder, and the status reads say
  so in plain words;
* the walk is asked to run in a child process.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import beatneat.application.recovery_capacity as recovery_capacity
import beatneat.application.recovery_count as shared_count
import beatneat.filesystem.path_identity as path_identity
from beatneat.application.recovery_capacity import (
    RecoveryUsageCancelled,
    assess_recovery_capacity_for,
    recovery_usage_state,
    recovery_walk_in_flight,
)
from beatneat.automation import recovery_count_start
from beatneat.automation.recovery_count_start import ServerRecoveryCount
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings

_WAIT = 10.0


@pytest.fixture(autouse=True)
def _fresh_cache(monkeypatch: pytest.MonkeyPatch) -> object:
    recovery_capacity.clear_recovery_usage_cache()
    monkeypatch.setattr(path_identity, "mapped_drive_roots", lambda: ())
    yield
    deadline = time.monotonic() + _WAIT
    while time.monotonic() < deadline:
        with recovery_capacity._USAGE_CACHE_LOCK:
            if not recovery_capacity._WALKS_IN_FLIGHT:
                break
        time.sleep(0.02)
    recovery_capacity.clear_recovery_usage_cache()


class _Walks:
    """A slow walk: counts its calls, records whether it was asked to run in a child process,
    holds until ``hold`` is set and ends on its ``cancelled``."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.count = 0
        self.in_child: list[bool] = []
        self.hold = threading.Event()
        self.started = threading.Event()
        self.stopped = threading.Event()
        real = recovery_capacity._walk

        def walk(root: Path, cancelled):  # type: ignore[no-untyped-def]
            self.count += 1
            self.in_child.append(bool(getattr(recovery_capacity._CHILD_WALK_HERE, "wanted", 0)))
            self.started.set()
            deadline = time.monotonic() + _WAIT
            while not self.hold.is_set() and time.monotonic() < deadline:
                if cancelled is not None and cancelled():
                    self.stopped.set()
                    raise RecoveryUsageCancelled("The recovery usage measurement was cancelled.")
                time.sleep(0.01)
            return real(root, cancelled)

        monkeypatch.setattr(recovery_capacity, "_walk", walk)


def _tree(root: Path) -> Path:
    for index in range(3):
        (root / f"operation-{index}").mkdir(parents=True)
        (root / f"operation-{index}" / "backup.mp3").write_bytes(b"x" * (index + 1))
    return root


def _settings(root: Path) -> UserSettings:
    return UserSettings.model_validate(
        {
            "backup_directory": str(root),
            "recovery_limit_mode": "file_count",
            "recovery_max_file_count": 1_000,
            "recovery_usage_check": "background_refresh",
        }
    )


def _service(tmp_path: Path, root: Path) -> Any:
    """What the count uses of an AutomationService: its settings, its writer readiness (the
    drain), its data folder and its own warm-up."""

    service = SimpleNamespace(
        _settings=lambda: _settings(root),
        writer_readiness=SimpleNamespace(draining=False),
        paths=SimpleNamespace(data_dir=tmp_path),
    )
    service.warm_recovery_figures = lambda **options: AutomationService.warm_recovery_figures(
        service,  # type: ignore[arg-type]
        **options,
    )
    return service


def _server_check(root: Path) -> Any:
    """The server's own capacity check of one write (not the desktop's answer from figures)."""

    settings = _settings(root)
    return assess_recovery_capacity_for(settings, root, planned_file_count=1, planned_bytes=1)


def _wait_until(condition: Any) -> None:
    deadline = time.monotonic() + _WAIT
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert condition()


def test_the_count_waits_until_start_up_is_over_then_counts_in_a_child_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _tree(tmp_path / "recovery")
    walks = _Walks(monkeypatch)
    count = ServerRecoveryCount(_service(tmp_path, root), delay_seconds=0.5)
    count.start()
    assert count.state()["state"] == "waiting"
    time.sleep(0.2)
    assert walks.count == 0  # never during start-up
    assert walks.started.wait(_WAIT)
    assert walks.in_child == [True]  # low priority: a child process
    _wait_until(lambda: count.state()["state"] == "counting")
    walks.hold.set()
    _wait_until(lambda: count.state()["state"] == "done")
    assert count.state()["status"] == "Counted the recovery folder: 3 files"
    assert walks.count == 1


def test_the_first_write_check_uses_the_start_up_count_instead_of_walking_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _tree(tmp_path / "recovery")
    walks = _Walks(monkeypatch)
    count = ServerRecoveryCount(_service(tmp_path, root), delay_seconds=0.0)
    count.start()
    assert walks.started.wait(_WAIT)
    results: list[Any] = []
    checking = threading.Thread(
        target=lambda: results.append(
            # The server's own check (not the desktop's): it waits for the walk in flight.
            _server_check(root)
        ),
        daemon=True,
    )
    checking.start()
    checking.join(0.3)
    assert checking.is_alive() and walks.count == 1
    walks.hold.set()
    checking.join(_WAIT)
    assert results and results[0].allowed and results[0].current_file_count == 3
    again = _server_check(root)
    assert again.allowed and walks.count == 1  # one walk in all


@pytest.mark.parametrize(
    ("stop", "said"),
    [
        ("drain", "Counting stopped: the automation server is stopping"),
        ("deploy", "Counting stopped: BeatNeat is being updated"),
        ("shutdown", "Counting stopped: the automation server is stopping"),
    ],
)
def test_a_drain_a_deploy_and_the_shutdown_stop_the_count_and_say_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stop: str, said: str
) -> None:
    monkeypatch.setattr(shared_count, "DEPLOY_POLL_SECONDS", 0.05)
    root = _tree(tmp_path / "recovery")
    walks = _Walks(monkeypatch)
    service = _service(tmp_path, root)
    count = ServerRecoveryCount(service, delay_seconds=0.0)
    count.start()
    assert walks.started.wait(_WAIT)
    if stop == "drain":
        service.writer_readiness.draining = True
    elif stop == "deploy":
        (tmp_path / "server-restart-pending.json").write_text("{}", encoding="utf-8")
    else:
        count.close()
    assert walks.stopped.wait(_WAIT)
    _wait_until(lambda: count.state()["state"] == "stopped")
    assert count.state()["status"] == said
    _wait_until(lambda: not recovery_walk_in_flight(root))
    last = recovery_usage_state(root)[0]["last_background_walk"]
    assert last["ok"] is False and last["stopped"] is True and last["status"] == said
    assert walks.count == 1


def test_closing_during_the_delay_starts_no_walk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _tree(tmp_path / "recovery")
    walks = _Walks(monkeypatch)
    count = ServerRecoveryCount(_service(tmp_path, root), delay_seconds=5.0)
    count.start()
    count.close()
    count.join(_WAIT)
    assert walks.count == 0
    assert count.state()["status"] == "Counting stopped: the automation server is stopping"


def test_the_status_reads_name_the_count_so_far(tmp_path: Path) -> None:
    root = _tree(tmp_path / "recovery")
    key = recovery_capacity.learn_recovery_root(root)
    with recovery_capacity._USAGE_CACHE_LOCK:
        recovery_capacity._WALKS_IN_FLIGHT[key] = threading.Event()
        recovery_capacity._WALK_PROGRESS[key] = 40
        recovery_capacity._WALK_FILES[key] = 12_400
    try:
        assert recovery_usage_state(root)[0]["counted_so_far"] == {"folders": 40, "files": 12_400}
        count = ServerRecoveryCount(_service(tmp_path, root))
        count._root = root
        count._set(state="counting", status="Counting the recovery folder…")
        state = count.state()
        assert state["status"] == "Counting the recovery folder… 12,400 files so far"
        service = SimpleNamespace(recovery_count=count)
        shown = AutomationService._recovery_count_state(service)  # type: ignore[arg-type]
        assert shown is not None and shown["counted_so_far"] == {"folders": 40, "files": 12_400}
        assert AutomationService._recovery_count_state(SimpleNamespace()) is None  # type: ignore[arg-type]
    finally:
        with recovery_capacity._USAGE_CACHE_LOCK:
            recovery_capacity._WALKS_IN_FLIGHT.pop(key, None)
            recovery_capacity._WALK_PROGRESS.pop(key, None)
            recovery_capacity._WALK_FILES.pop(key, None)


def test_the_server_starts_and_closes_its_count(tmp_path: Path) -> None:
    from beatneat import cli

    root = _tree(tmp_path / "recovery")
    service = _service(tmp_path, root)
    count = cli._start_recovery_count(service)
    assert service.recovery_count is count
    assert recovery_count_start.START_DELAY_SECONDS >= 5
    count.close()
    count.join(_WAIT)
    assert count.state()["state"] == "stopped"


def test_a_walk_asked_for_a_child_process_runs_in_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _tree(tmp_path / "recovery")
    asked: list[Path] = []

    def in_child(walked: Path, _cancelled: Any, **_options: Any) -> tuple[int, int]:
        asked.append(walked)
        return 3, 6

    monkeypatch.setattr(recovery_capacity, "_walk_in_child_process", in_child)
    assert recovery_capacity.start_background_walk(root, in_child_process=True)
    _wait_until(lambda: not recovery_walk_in_flight(root))
    assert asked == [root]
    # Without it, the server's walks stay in its own process (as before).
    recovery_capacity.clear_recovery_usage_cache()
    assert recovery_capacity.start_background_walk(root)
    _wait_until(lambda: not recovery_walk_in_flight(root))
    assert asked == [root]
