"""0.8.34 (part SB): the desktop's recovery-folder walk in a child process, one walk at a time.

The child (``recovery-walk-worker``) runs the same walk and answers its counts or its refusal;
a Stop ends the child; a child that cannot start is replaced by the walk in this process;
``measure_recovery_usage`` waits for a walk of the same folder already in flight. Synthetic
temporary folders only.
"""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from beatneat.application import recovery_capacity
from beatneat.application.recovery_capacity import (
    RecoveryCapacityError,
    RecoveryUsageCancelled,
    clear_recovery_usage_cache,
    measure_recovery_usage,
    recovery_figures_age,
    recovery_root_key,
    recovery_walk_in_flight,
    recovery_walk_worker,
    walk_here,
    walk_recovery_folders_in_child_process,
)


@pytest.fixture(autouse=True)
def _fresh_state() -> Iterator[None]:
    clear_recovery_usage_cache()
    yield
    walk_recovery_folders_in_child_process(False)
    clear_recovery_usage_cache()


def _store(root: Path, files: int) -> Path:
    for index in range(files):
        folder = root / f"op-{index % 3}" / f"nested-{index % 2}"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{index}.mp3").write_bytes(b"x" * (index + 1))
    return root


def test_the_child_process_counts_exactly_what_the_walk_here_counts(tmp_path: Path) -> None:
    root = _store(tmp_path / "recovery", 7)
    expected = walk_here(root, None)
    assert expected == (7, sum(range(1, 8)))
    walk_recovery_folders_in_child_process(True)
    assert recovery_capacity._walk(root, None) == expected
    # A missing folder holds nothing, as before.
    assert recovery_capacity._walk(tmp_path / "missing", None) == (0, 0)


def test_the_childs_refusal_is_raised_here_with_the_walks_words(tmp_path: Path) -> None:
    not_a_folder = tmp_path / "recovery.txt"
    not_a_folder.write_text("x", encoding="utf-8")
    with pytest.raises(RecoveryCapacityError) as here:
        walk_here(not_a_folder, None)
    walk_recovery_folders_in_child_process(True)
    with pytest.raises(RecoveryCapacityError) as child:
        recovery_capacity._walk(not_a_folder, None)
    assert str(child.value) == str(here.value) == "The recovery location is not a directory."
    assert child.value.transient is False
    answer, code = recovery_walk_worker(not_a_folder)
    assert code == 1 and '"ok": false' in answer


def test_a_stop_ends_the_child_at_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _store(tmp_path / "recovery", 2)
    # A child that would run for a minute stands in for a long network walk.
    monkeypatch.setattr(
        recovery_capacity,
        "_walk_worker_command",
        lambda _root: [sys.executable, "-c", "import time; time.sleep(60)"],
    )
    walk_recovery_folders_in_child_process(True)
    stop = threading.Event()
    threading.Timer(0.5, stop.set).start()
    started = time.monotonic()
    with pytest.raises(RecoveryUsageCancelled):
        recovery_capacity._walk(root, stop.is_set)
    assert time.monotonic() - started < 10


def test_a_child_that_cannot_run_is_replaced_by_the_walk_here(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _store(tmp_path / "recovery", 4)
    walk_recovery_folders_in_child_process(True)
    monkeypatch.setattr(
        recovery_capacity, "_walk_worker_command", lambda _root: [str(tmp_path / "no-such.exe")]
    )
    assert recovery_capacity._walk(root, None) == (4, 10)
    # A child that answers nothing useful (it exits with an error) is replaced too.
    monkeypatch.setattr(
        recovery_capacity,
        "_walk_worker_command",
        lambda _root: [sys.executable, "-c", "raise SystemExit(3)"],
    )
    assert recovery_capacity._walk(root, None) == (4, 10)


def test_a_measurement_waits_for_the_walk_in_flight_instead_of_walking_beside_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _store(tmp_path / "recovery", 3)
    key = recovery_root_key(root)
    in_flight = threading.Event()
    with recovery_capacity._USAGE_CACHE_LOCK:
        recovery_capacity._WALKS_IN_FLIGHT[key] = in_flight
    walks: list[float] = []
    real_walk = recovery_capacity._walk

    def walk(path: Path, cancelled: object) -> tuple[int, int]:
        walks.append(time.monotonic())
        return real_walk(path, None)

    monkeypatch.setattr(recovery_capacity, "_walk", walk)
    assert recovery_walk_in_flight(root)
    result: list[object] = []
    thread = threading.Thread(target=lambda: result.append(measure_recovery_usage(root)))
    thread.start()
    time.sleep(0.6)
    assert walks == []  # still waiting for the other walk
    with recovery_capacity._USAGE_CACHE_LOCK:
        del recovery_capacity._WALKS_IN_FLIGHT[key]
    in_flight.set()
    thread.join(10)
    assert len(walks) == 1 and result and getattr(result[0], "file_count", None) == 3
    age = recovery_figures_age(root)
    assert age is not None and 0 <= age < 5
    # A Stop while it waits ends the wait.
    with recovery_capacity._USAGE_CACHE_LOCK:
        recovery_capacity._WALKS_IN_FLIGHT[key] = threading.Event()
    try:
        with pytest.raises(RecoveryUsageCancelled):
            measure_recovery_usage(root, cancelled=lambda: True)
    finally:
        with recovery_capacity._USAGE_CACHE_LOCK:
            recovery_capacity._WALKS_IN_FLIGHT.pop(key, None)


def test_a_walk_in_a_child_ends_when_the_desktop_that_asked_for_it_has_gone(
    tmp_path: Path,
) -> None:
    import subprocess

    # The child's walk would take a minute; its input closes as when the desktop ends.
    program = (
        "import time\n"
        "from pathlib import Path\n"
        "from beatneat.application import recovery_capacity as rc\n"
        "rc.walk_here = lambda root, cancelled: (time.sleep(60), (0, 0))[1]\n"
        "print(rc.recovery_walk_worker(Path('.'), watch_input=True), flush=True)\n"
    )
    child = subprocess.Popen(
        [sys.executable, "-c", program],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=tmp_path,
    )
    try:
        time.sleep(1.5)
        assert child.poll() is None
        assert child.stdin is not None
        child.stdin.close()
        started = time.monotonic()
        assert child.wait(timeout=20) == 3
        assert time.monotonic() - started < 15
    finally:
        if child.poll() is None:
            child.kill()
        # Not communicate(): it flushes the input closed above, which raises off Windows.
        for stream in (child.stdin, child.stdout, child.stderr):
            if stream is not None:
                stream.close()
        child.wait(timeout=10)
