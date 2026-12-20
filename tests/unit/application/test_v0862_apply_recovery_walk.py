"""0.8.62 (apply-recovery-walk): an Apply that waited on a whole walk of the recovery folder.

On 2026-11-29 a desktop Bulk Apply of 32 files sat on "31 of 32" while two walks of the same NAS
recovery folder ran side by side: the Apply's check under the folder's UNC spelling (its manifest
resolves the backup root) and Settings' measurement under the mapped drive's. These tests count
walks (never time them):

* one folder has one key whatever its spelling (its volume serial and file id), so figures
  counted under one spelling answer a check under another, and a second walk never starts while
  one runs;
* a desktop check (``answer_from_figures``) never walks on its own thread: old figures answer
  within the headroom while a background walk refreshes them; a check without figures waits for
  the background walk, and its Cancel ends the wait, not the walk;
* with the limits off the folder is not walked at all;
* the walk reports its files as well as its folders.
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
    RecoveryCapacityError,
    RecoveryUsageCancelled,
    assess_recovery_capacity_for,
    learn_recovery_root,
    measure_recovery_usage,
    recovery_figures,
    recovery_root_key,
    recovery_walk_counts,
    recovery_walk_in_flight,
    walk_here,
)
from beatneat.config import UserSettings

_WAIT = 10.0  # seconds: an upper bound for a background walk of a few folders, never a timing


@pytest.fixture(autouse=True)
def _fresh_cache(monkeypatch: pytest.MonkeyPatch) -> object:
    recovery_capacity.clear_recovery_usage_cache()
    # No mapped drive table: only the folder identity can join two spellings here.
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


def _tree(root: Path, folders: int = 4) -> Path:
    for index in range(folders):
        folder = root / f"operation-{index}"
        folder.mkdir(parents=True)
        (folder / "backup.mp3").write_bytes(b"x" * (index + 1))
    return root


# The Windows extended-length path prefix: the same folder under another spelling.
EXTENDED_PREFIX = "\\\\?\\"


def _second_spelling(tmp_path: Path, root: Path) -> Path:
    """The same folder spelled another way. 0.8.63 (T1000): ``..`` is now the same spelling
    (the key is normalised), so on Windows the extended-length prefix names it. Elsewhere it is
    the folder below a linked parent (as ``/home/me`` can be on another disk): the recovery
    folder itself is no link, which the app refuses. Only the folder's identity says they are
    one."""

    if os.name == "nt":
        other = Path(EXTENDED_PREFIX + str(root.absolute()))
    else:
        parent = tmp_path / "linked-parent"
        parent.symlink_to(root.parent, target_is_directory=True)
        other = parent / root.name
        assert not other.is_symlink()
    assert other.is_dir()
    return other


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


class _Walks:
    """Counts the walks and the threads they ran on; ``hold`` keeps a walk running."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.threads: list[threading.Thread] = []
        self.hold = threading.Event()
        self.hold.set()
        self.started = threading.Event()
        real = recovery_capacity._walk

        def walk(root: Path, cancelled):  # type: ignore[no-untyped-def]
            self.threads.append(threading.current_thread())
            self.started.set()
            self.hold.wait(_WAIT)
            return real(root, cancelled)

        monkeypatch.setattr(recovery_capacity, "_walk", walk)

    @property
    def count(self) -> int:
        return len(self.threads)


def _age_figures(root: Path, seconds: float) -> None:
    with recovery_capacity._USAGE_CACHE_LOCK:
        cached = recovery_capacity._USAGE_CACHE[recovery_root_key(root)]
        cached.walk_started -= seconds
        cached.walk_finished -= seconds


def test_two_spellings_of_one_folder_have_one_key_once_a_worker_has_looked(
    tmp_path: Path,
) -> None:
    root = _tree(tmp_path / "recovery")
    other = _second_spelling(tmp_path, root)
    # No I/O before a worker looks: the spellings differ.
    assert recovery_root_key(other) != recovery_root_key(root)
    assert learn_recovery_root(root) == recovery_root_key(root)
    assert learn_recovery_root(other) == recovery_root_key(root)
    assert recovery_root_key(other) == recovery_root_key(root)
    # Another folder keeps its own key.
    unrelated = _tree(tmp_path / "unrelated", folders=1)
    assert learn_recovery_root(unrelated) != recovery_root_key(root)


def test_figures_counted_under_one_spelling_answer_a_check_under_another(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _tree(tmp_path / "recovery")
    other = _second_spelling(tmp_path, root)
    walks = _Walks(monkeypatch)
    measure_recovery_usage(root)
    assert walks.count == 1
    for answer_from_figures in (False, True):
        assessment = assess_recovery_capacity_for(
            _settings(root),
            other,
            planned_file_count=1,
            planned_bytes=1,
            answer_from_figures=answer_from_figures,
        )
        assert assessment.allowed and assessment.current_file_count == 4
    assert walks.count == 1
    # The walk ran with the caller's own spelling: nothing rewrote it.
    figures = recovery_figures(other)
    assert figures is not None and figures[0] == 4


def test_no_second_walk_starts_while_one_runs_under_another_spelling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _tree(tmp_path / "recovery")
    other = _second_spelling(tmp_path, root)
    walks = _Walks(monkeypatch)
    walks.hold.clear()
    measuring = threading.Thread(target=lambda: measure_recovery_usage(root), daemon=True)
    measuring.start()
    assert walks.started.wait(_WAIT)
    results: list[object] = []
    checking = threading.Thread(
        target=lambda: results.append(
            assess_recovery_capacity_for(
                _settings(root),
                other,
                planned_file_count=1,
                planned_bytes=1,
                answer_from_figures=True,
            )
        ),
        daemon=True,
    )
    checking.start()
    # The check waits for the walk in flight (another spelling of its folder) ...
    checking.join(0.5)
    assert checking.is_alive() and walks.count == 1
    assert recovery_walk_in_flight(other)
    walks.hold.set()
    checking.join(_WAIT)
    measuring.join(_WAIT)
    # ... and answers from its figures: one walk in all.
    assert results and getattr(results[0], "allowed", False)
    assert walks.count == 1


def test_a_desktop_check_answers_from_old_figures_and_refreshes_them_in_the_background(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _tree(tmp_path / "recovery")
    walks = _Walks(monkeypatch)
    measure_recovery_usage(root)
    _age_figures(root, 2 * 3600)  # past the 60-minute hard maximum of background_refresh
    assessment = assess_recovery_capacity_for(
        _settings(root), root, planned_file_count=1, planned_bytes=1, answer_from_figures=True
    )
    assert assessment.allowed and assessment.current_file_count == 4
    _settle()
    # One refresh walk, on a background thread, not on the check's.
    assert walks.count == 2
    assert walks.threads[1] is not threading.current_thread()
    figures = recovery_figures(root)
    assert figures is not None and figures[2] < 60
    # The automation service's check (not answer_from_figures) still walks itself past it.
    _age_figures(root, 2 * 3600)
    assess_recovery_capacity_for(_settings(root), root, planned_file_count=1, planned_bytes=1)
    assert walks.count == 3 and walks.threads[2] is threading.current_thread()


def test_near_a_limit_old_figures_wait_for_the_background_walk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _tree(tmp_path / "recovery")
    walks = _Walks(monkeypatch)
    measure_recovery_usage(root)
    _age_figures(root, 2 * 3600)
    (root / "operation-0" / "late.mp3").write_bytes(b"y")  # not in the old figures
    # 4 counted + 1 planned is within a limit of 5, but not 10% below it: fresh figures decide.
    assessment = assess_recovery_capacity_for(
        _settings(root, recovery_max_file_count=5),
        root,
        planned_file_count=1,
        planned_bytes=1,
        answer_from_figures=True,
    )
    assert not assessment.allowed
    assert assessment.current_file_count == 5
    assert walks.count == 2 and walks.threads[1] is not threading.current_thread()


def test_cancel_ends_the_wait_and_the_walk_finishes_for_the_next_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _tree(tmp_path / "recovery")
    walks = _Walks(monkeypatch)
    walks.hold.clear()
    stop = threading.Event()
    seen: list[int] = []
    with recovery_capacity._USAGE_CACHE_LOCK:
        recovery_capacity._WALK_PROGRESS[recovery_root_key(root)] = 7

    def cancel_once_walking() -> None:
        walks.started.wait(_WAIT)
        stop.set()

    threading.Thread(target=cancel_once_walking, daemon=True).start()
    with pytest.raises(RecoveryUsageCancelled):
        assess_recovery_capacity_for(
            _settings(root),
            root,
            planned_file_count=1,
            planned_bytes=1,
            cancelled=stop.is_set,
            progress=seen.append,
            answer_from_figures=True,
        )
    # The walk goes on after the Cancel (0.8.61 ended it, and the next Apply walked again).
    assert recovery_walk_in_flight(root) and walks.count == 1
    walks.hold.set()
    _settle()
    assessment = assess_recovery_capacity_for(
        _settings(root), root, planned_file_count=1, planned_bytes=1, answer_from_figures=True
    )
    assert assessment.allowed and assessment.current_file_count == 4
    assert walks.count == 1


def test_limits_off_read_no_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _tree(tmp_path / "recovery")
    walks = _Walks(monkeypatch)
    settings = _settings(root, recovery_limit_mode="disabled")
    first = assess_recovery_capacity_for(
        settings, root, planned_file_count=1, planned_bytes=1, answer_from_figures=True
    )
    assert first.allowed and walks.count == 0
    assert "not counted" in first.message
    measure_recovery_usage(root)
    second = assess_recovery_capacity_for(
        settings, root, planned_file_count=1, planned_bytes=1, answer_from_figures=True
    )
    assert second.allowed and second.current_file_count == 4 and walks.count == 1


def test_a_measurement_never_walks_beside_a_walk_still_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _tree(tmp_path / "recovery")
    walks = _Walks(monkeypatch)
    monkeypatch.setattr(recovery_capacity, "_BACKGROUND_WAIT_SECONDS", 0.5)
    key = learn_recovery_root(root)
    with recovery_capacity._USAGE_CACHE_LOCK:
        recovery_capacity._WALKS_IN_FLIGHT[key] = threading.Event()
    try:
        # Before 0.8.62 it walked beside the other walk once ten minutes had passed.
        with pytest.raises(RecoveryCapacityError) as refused:
            measure_recovery_usage(root)
        assert refused.value.transient
        assert walks.count == 0
    finally:
        with recovery_capacity._USAGE_CACHE_LOCK:
            recovery_capacity._WALKS_IN_FLIGHT.pop(key, None)


def test_the_walk_reports_its_files_with_its_folders(tmp_path: Path) -> None:
    root = _tree(tmp_path / "recovery", folders=5)
    counts: list[tuple[int, int | None]] = []
    assert walk_here(root, None, counts=lambda folders, files: counts.append((folders, files)))
    assert counts and counts == sorted(counts)
    # 0.8.63: reported after each folder (the root, then each of the five on its lane): the
    # last report is the totals.
    assert counts[-1] == (6, 5)
    assert recovery_capacity._child_counts("progress 12 340\n") == (12, 340)
    assert recovery_capacity._child_counts("progress 12\n") == (12, None)
    assert recovery_capacity._child_counts("progress twelve\n") is None
    assert recovery_capacity._child_progress("progress 12 340\n") == 12
    key = recovery_root_key(root)
    with recovery_capacity._USAGE_CACHE_LOCK:
        recovery_capacity._WALK_PROGRESS[key] = 3
        recovery_capacity._WALK_FILES[key] = 30
    try:
        assert recovery_walk_counts(root) == (3, 30)
    finally:
        with recovery_capacity._USAGE_CACHE_LOCK:
            recovery_capacity._WALK_PROGRESS.pop(key, None)
            recovery_capacity._WALK_FILES.pop(key, None)
    assert recovery_walk_counts(root) is None


def test_the_walk_in_a_child_process_reports_files_and_folders(tmp_path: Path) -> None:
    root = _tree(tmp_path / "recovery", folders=3)
    counts: list[tuple[int, int | None]] = []
    folders: list[int] = []
    answer = recovery_capacity._walk_in_child_process(
        root, None, folders.append, counts=lambda f, n: counts.append((f, n))
    )
    assert answer == walk_here(root, None)
    # The child reports at most every half second: a walk this small may finish first.
    assert all(files is not None for _folders, files in counts)
    assert [f for f, _n in counts] == folders
