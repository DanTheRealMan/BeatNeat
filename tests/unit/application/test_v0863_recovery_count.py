"""0.8.63 (recovery-count): the first Apply after a start waited for a whole count of the folder.

A freshly started desktop has no recovery figures (they live in each process), so its first Apply
waited for the start-up count of production's NAS recovery folder: 176,482 folders, 274 s on one
thread read-only with the NAS cache warm (9-20 minutes measured before). These tests count (never
time) what the walk and its readers do:

* the walk lists folders on parallel lanes, at most ``RECOVERY_WALK_THREADS`` at a time, with the
  same exact totals and the same refusals, and stops on its ``cancelled``;
* Settings' measurement stands on the walk it waited for, or on a finished walk that is still
  current, instead of walking the folder a second time, and only when that walk kept the journals'
  mark taken before it began;
* a background walk stopped by its own owner (the start-up count, when the window closes or a
  deploy begins) does not fail the Apply check waiting for it: the check counts itself.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

import beatneat.application.recovery_capacity as recovery_capacity
import beatneat.filesystem.path_identity as path_identity
from beatneat.application.recovery_capacity import (
    MEASUREMENT_CURRENT_SECONDS,
    RECOVERY_WALK_THREADS,
    RecoveryCapacityError,
    RecoveryUsageCancelled,
    assess_recovery_capacity_for,
    measure_recovery_usage,
    recovery_root_key,
    recovery_walk_in_flight,
    start_background_walk,
    walk_here,
)
from beatneat.application.recovery_usage import CURRENT_FOR_SECONDS
from beatneat.config import UserSettings

_WAIT = 10.0  # seconds: an upper bound for a walk of a few folders, never a timing


@pytest.fixture(autouse=True)
def _fresh_cache(monkeypatch: pytest.MonkeyPatch) -> object:
    recovery_capacity.clear_recovery_usage_cache()
    monkeypatch.setattr(path_identity, "mapped_drive_roots", lambda: ())
    yield
    _settle()
    recovery_capacity.clear_recovery_usage_cache()


def _settle() -> None:
    deadline = time.monotonic() + _WAIT
    while time.monotonic() < deadline:
        with recovery_capacity._USAGE_CACHE_LOCK:
            if not recovery_capacity._WALKS_IN_FLIGHT:
                return
        time.sleep(0.02)


def _tree(root: Path, folders: int = 4, *, nested: int = 0) -> Path:
    """``folders`` operation folders of one file each (production's shape), ``nested`` of them
    with a subfolder of their own."""

    for index in range(folders):
        folder = root / f"operation-{index:03d}"
        folder.mkdir(parents=True)
        (folder / "backup.mp3").write_bytes(b"x" * (index + 1))
        if index < nested:
            (folder / "art").mkdir()
            (folder / "art" / "cover.jpg").write_bytes(b"jpg")
    return root


def _settings(root: Path, **changes: object) -> UserSettings:
    values: dict[str, object] = {
        "backup_directory": str(root),
        "recovery_limit_mode": "file_count",
        "recovery_max_file_count": 1_000,
        "recovery_usage_check": "background_refresh",
        "recovery_usage_refresh_minutes": 15,
    }
    values.update(changes)
    return UserSettings.model_validate(values)


class _Listings:
    """``_listed`` replaced: records each listing's thread and how many ran at once."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, pause: float = 0.0) -> None:
        self.threads: set[str] = set()
        self.calls = 0
        self.running = 0
        self.most_at_once = 0
        self.hold = threading.Event()
        self.hold.set()
        self._lock = threading.Lock()
        real = recovery_capacity._listed

        def listed(folder: Path) -> tuple[os.DirEntry[str], ...]:
            with self._lock:
                self.calls += 1
                self.running += 1
                self.most_at_once = max(self.most_at_once, self.running)
                self.threads.add(threading.current_thread().name)
            try:
                if pause:
                    time.sleep(pause)  # a listing that waits on the network
                self.hold.wait(_WAIT)
                return real(folder)
            finally:
                with self._lock:
                    self.running -= 1

        monkeypatch.setattr(recovery_capacity, "_listed", listed)


class _Walks:
    """Counts the walks; ``hold`` keeps a walk running (it still ends on its ``cancelled``)."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.count = 0
        self.hold = threading.Event()
        self.hold.set()
        self.started = threading.Event()
        real = recovery_capacity._walk

        def walk(root: Path, cancelled):  # type: ignore[no-untyped-def]
            self.count += 1
            self.started.set()
            deadline = time.monotonic() + _WAIT
            while not self.hold.is_set() and time.monotonic() < deadline:
                if cancelled is not None and cancelled():
                    raise RecoveryUsageCancelled("The recovery usage measurement was cancelled.")
                time.sleep(0.01)
            return real(root, cancelled)

        monkeypatch.setattr(recovery_capacity, "_walk", walk)


class _Journals:
    """A journals' mark the test moves on, as a journaled write would."""

    def __init__(self) -> None:
        self.value = (5, 0, 3)
        self.reads = 0

    def __call__(self) -> tuple[int, ...]:
        self.reads += 1
        return self.value

    def write(self) -> None:
        self.value = (self.value[0] + 1, *self.value[1:])


# --- (a) the walk's lanes ---------------------------------------------------------------------


def test_the_walk_lists_folders_on_parallel_lanes_with_the_same_exact_totals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _tree(tmp_path / "recovery", folders=40, nested=5)
    expected = walk_here(root, None, threads=1)
    assert expected == (45, sum(range(1, 41)) + 5 * 3)
    listings = _Listings(monkeypatch, pause=0.02)
    counts: list[tuple[int, int | None]] = []

    assert walk_here(root, None, counts=lambda folders, files: counts.append((folders, files))) == (
        expected
    )
    # Every folder listed once: the root, the 40 operation folders and their 5 subfolders.
    assert listings.calls == 46
    # Before 0.8.63 one thread listed them one after another.
    assert 1 < listings.most_at_once <= RECOVERY_WALK_THREADS
    lanes = {name for name in listings.threads if "recovery-walk-lane" in name}
    assert 1 < len(lanes) <= RECOVERY_WALK_THREADS
    # Reported on the walk's own thread after each folder: the last report is the totals.
    assert counts == sorted(counts) and counts[-1] == (46, 45)


def test_one_lane_walks_as_before(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _tree(tmp_path / "recovery", folders=6)
    listings = _Listings(monkeypatch)
    assert walk_here(root, None, threads=1) == (6, 21)
    assert listings.most_at_once == 1 and listings.threads == {threading.current_thread().name}


def test_no_lane_outlives_the_walk(tmp_path: Path) -> None:
    root = _tree(tmp_path / "recovery", folders=30)
    walk_here(root, None)
    deadline = time.monotonic() + _WAIT
    while time.monotonic() < deadline and any(
        "recovery-walk-lane" in thread.name for thread in threading.enumerate()
    ):
        time.sleep(0.02)
    assert not [t.name for t in threading.enumerate() if "recovery-walk-lane" in t.name]


def test_a_refusal_on_any_lane_ends_the_walk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _tree(tmp_path / "recovery", folders=20)
    real_stat = recovery_capacity._entry_stat

    def entry_stat(entry: os.DirEntry[str]) -> os.stat_result:
        if Path(entry.path).parent.name == "operation-013":
            raise PermissionError(13, "Access is denied")  # an entry that still exists
        return real_stat(entry)

    monkeypatch.setattr(recovery_capacity, "_entry_stat", entry_stat)
    with pytest.raises(RecoveryCapacityError, match="could not be inspected"):
        walk_here(root, None)


def test_the_safety_bound_counts_every_lane(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _tree(tmp_path / "recovery", folders=20)
    # 20 operation folders and 20 files: the bound is passed only by all the lanes together.
    monkeypatch.setattr(recovery_capacity, "_MAX_SCANNED_ENTRIES", 30)
    with pytest.raises(RecoveryCapacityError, match="safety bound"):
        walk_here(root, None)


def test_cancel_stops_the_lanes_at_their_next_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _tree(tmp_path / "recovery", folders=30)
    listings = _Listings(monkeypatch)
    stop = threading.Event()
    real = recovery_capacity._listed

    def listed(folder: Path) -> tuple[os.DirEntry[str], ...]:
        if Path(folder) != root:
            stop.set()  # the first lane's listing: Cancel is pressed now
            listings.hold.wait(_WAIT)
        return real(folder)

    monkeypatch.setattr(recovery_capacity, "_listed", listed)
    listings.hold.clear()
    with pytest.raises(RecoveryUsageCancelled):
        walk_here(root, stop.is_set)
    listings.hold.set()


# --- (b) one walk serves Settings and the checks ----------------------------------------------


def test_settings_stands_on_the_walk_of_a_check_it_waited_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _tree(tmp_path / "recovery")
    walks = _Walks(monkeypatch)
    journals = _Journals()
    walks.hold.clear()
    checked: list[object] = []
    checking = threading.Thread(
        target=lambda: checked.append(
            assess_recovery_capacity_for(
                _settings(root),
                root,
                planned_file_count=1,
                planned_bytes=1,
                answer_from_figures=True,
                journal_mark=journals,
            )
        ),
        daemon=True,
    )
    checking.start()
    assert walks.started.wait(_WAIT)
    mark_before_walk = journals.value
    measured: list[object] = []
    measuring = threading.Thread(
        target=lambda: measured.append(measure_recovery_usage(root, journal_mark=journals)),
        daemon=True,
    )
    measuring.start()
    measuring.join(0.3)
    assert measuring.is_alive() and recovery_walk_in_flight(root)
    walks.hold.set()
    checking.join(_WAIT)
    measuring.join(_WAIT)
    # One walk in all: before 0.8.63 Settings waited for the check's walk, then walked again.
    assert walks.count == 1
    measurement = measured[0]
    assert isinstance(measurement, recovery_capacity.RecoveryUsageMeasurement)
    assert (measurement.file_count, measurement.total_bytes) == (4, 10)
    # Judged as the walk it stands on: that walk's start and the mark taken before it.
    assert measurement.journal_mark == mark_before_walk
    with recovery_capacity._USAGE_CACHE_LOCK:
        cached = recovery_capacity._USAGE_CACHE[recovery_root_key(root)]
    assert measurement.started_monotonic == cached.walk_started
    assert checked and getattr(checked[0], "allowed", False)


def test_settings_stands_on_a_finished_walk_only_while_it_is_current(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _tree(tmp_path / "recovery")
    walks = _Walks(monkeypatch)
    journals = _Journals()
    assert start_background_walk(root, journal_mark=journals)
    _settle()
    assert walks.count == 1
    # No journaled write since and well within ten minutes: no second walk.
    first = measure_recovery_usage(root, journal_mark=journals)
    assert walks.count == 1 and first.file_count == 4
    # A journaled write since: the folder may have changed, so it is walked again.
    journals.write()
    second = measure_recovery_usage(root, journal_mark=journals)
    assert walks.count == 2 and second.journal_mark == journals.value
    # Older than the rule's ten minutes (changes outside BeatNeat): walked again.
    assert CURRENT_FOR_SECONDS == MEASUREMENT_CURRENT_SECONDS == 600.0
    with recovery_capacity._USAGE_CACHE_LOCK:
        cached = recovery_capacity._USAGE_CACHE[recovery_root_key(root)]
        cached.walk_started -= MEASUREMENT_CURRENT_SECONDS + 1
        cached.walk_finished -= MEASUREMENT_CURRENT_SECONDS + 1
    measure_recovery_usage(root, journal_mark=journals)
    assert walks.count == 3


def test_a_walk_without_the_journals_mark_is_never_stood_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _tree(tmp_path / "recovery")
    walks = _Walks(monkeypatch)
    journals = _Journals()
    assert start_background_walk(root)  # the automation service's warm-up: no mark
    _settle()
    measure_recovery_usage(root, journal_mark=journals)
    assert walks.count == 2

    def unreadable() -> tuple[int, ...]:
        raise RuntimeError("database is locked")

    recovery_capacity.clear_recovery_usage_cache()
    assert start_background_walk(root, journal_mark=unreadable)
    _settle()
    measure_recovery_usage(root, journal_mark=journals)
    assert walks.count == 4


# --- (c) a stopped start-up count -------------------------------------------------------------


def test_a_check_waiting_for_a_stopped_count_counts_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _tree(tmp_path / "recovery")
    walks = _Walks(monkeypatch)
    walks.hold.clear()
    window_closing = threading.Event()
    assert start_background_walk(root, cancelled=window_closing.is_set)
    assert walks.started.wait(_WAIT)
    results: list[object] = []
    failures: list[BaseException] = []

    def check() -> None:
        try:
            results.append(
                assess_recovery_capacity_for(
                    _settings(root),
                    root,
                    planned_file_count=1,
                    planned_bytes=1,
                    answer_from_figures=True,
                )
            )
        except BaseException as error:
            failures.append(error)

    checking = threading.Thread(target=check, daemon=True)
    checking.start()
    checking.join(0.3)
    assert checking.is_alive() and walks.count == 1
    window_closing.set()  # the start-up count's owner stops it
    deadline = time.monotonic() + _WAIT
    while walks.count < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    walks.hold.set()
    checking.join(_WAIT)
    # Before 0.8.63 the check failed with the other walk's "cancelled".
    assert not failures
    assert results and getattr(results[0], "allowed", False)
    assert getattr(results[0], "current_file_count", None) == 4
    assert walks.count == 2
