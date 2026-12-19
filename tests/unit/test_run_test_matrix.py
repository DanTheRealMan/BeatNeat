from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from types import SimpleNamespace
from typing import TextIO

import pytest
from scripts import ci_shard_plugin, run_test_matrix
from scripts.ci_shard_plugin import current_test_path
from scripts.run_test_matrix import (
    CONCURRENT_MARKER,
    PERFORMANCE_MARKER,
    PERFORMANCE_SHARD,
    TEST_SHARDS,
    _console_safe_text,
    current_test_base,
    pytest_command,
    running_tests,
    shards_for,
    timeout_report,
)


def test_local_test_tiers_preserve_full_matrix_and_label_fast_feedback() -> None:
    assert [shard.name for shard in shards_for("fast")] == ["unit", "integration"]
    assert shards_for("full") == TEST_SHARDS
    assert len(TEST_SHARDS) == 8
    assert {shard.lane for shard in TEST_SHARDS} == {
        "parallel-unit",
        "parallel-integration",
        "serial-stateful",
        "serial-qt",
    }
    assert all(shard.workers == 0 for shard in TEST_SHARDS if shard.lane.startswith("serial-"))

    with pytest.raises(ValueError, match="unknown test tier"):
        shards_for("partial")


@pytest.mark.parametrize("unit_exit", [0, 1])
def test_only_stateful_shards_wait_for_unit_in_the_full_tier(unit_exit: int) -> None:
    waiting = list(shards_for("full"))
    initial = run_test_matrix.take_ready_shards(waiting, {}, tier="full")
    assert [shard.name for shard in initial] == [
        "unit",
        "integration",
        "qt-1",
        "qt-2",
        "qt-3",
        "qt-4",
    ]
    assert not run_test_matrix.take_ready_shards(waiting, {"qt-2": 0}, tier="full")
    # A failure still releases both groups without waiting for integration or Qt.
    ready = run_test_matrix.take_ready_shards(waiting, {"unit": unit_exit}, tier="full")
    assert [shard.name for shard in ready] == ["stateful-1", "stateful-2"]
    assert not waiting
    assert not run_test_matrix.take_ready_shards(waiting, {"unit": unit_exit}, tier="full")
    fast = list(shards_for("fast"))
    assert run_test_matrix.take_ready_shards(fast, {}, tier="fast") == list(shards_for("fast"))
    assert not fast


def test_failure_log_text_is_safe_for_a_legacy_windows_console() -> None:
    assert _console_safe_text("failure \ufffd detail", encoding="cp1252") == "failure ? detail"
    assert _console_safe_text("failure \ufffd detail", encoding=None) == "failure \ufffd detail"


def test_concurrent_shards_defer_performance_proofs_to_a_solo_run(tmp_path: Path) -> None:
    concurrent = pytest_command(
        TEST_SHARDS[0],
        argument_file=tmp_path / "files.txt",
        junit=tmp_path / "junit.xml",
        coverage=True,
        marker=CONCURRENT_MARKER,
    )
    solo = pytest_command(
        PERFORMANCE_SHARD,
        argument_file=tmp_path / "files.txt",
        junit=tmp_path / "junit.xml",
        coverage=True,
        marker=PERFORMANCE_MARKER,
    )

    assert concurrent[concurrent.index("-m", 3) + 1] == "not performance"
    assert "-n" in concurrent
    assert solo[solo.index("-m", 3) + 1] == "performance"
    assert "-n" not in solo
    assert "--cov=beatneat" in solo
    assert PERFORMANCE_SHARD not in TEST_SHARDS


def test_every_performance_module_carries_the_registered_marker() -> None:
    root = Path(__file__).resolve().parents[2]
    pyproject = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    markers = pyproject["tool"]["pytest"]["ini_options"]["markers"]
    assert any(marker.startswith("performance:") for marker in markers)
    modules = sorted((root / "tests" / "performance").glob("test_*.py"))
    assert modules
    for module in modules:
        assert "pytestmark = pytest.mark.performance" in module.read_text(encoding="utf-8"), (
            module.name
        )


def test_a_killed_shard_names_the_tests_it_was_running(tmp_path: Path) -> None:
    """0.7.56: a shard stopped at its process timeout reports what each process was running."""

    junit = tmp_path / "junit-qt-2.xml"
    command = pytest_command(
        TEST_SHARDS[6],
        argument_file=tmp_path / "files.txt",
        junit=junit,
        coverage=False,
        marker=CONCURRENT_MARKER,
    )
    base = current_test_base(junit)
    assert base == tmp_path / "current-test-qt-2"
    assert f"--ci-current-test-file={base}" in command

    (tmp_path / "current-test-qt-2-main.txt").write_text(
        "tests/ui/test_uat_workflow.py::test_x\t2026-10-05T01:00:00\n", encoding="utf-8"
    )
    (tmp_path / "current-test-qt-2-gw1.txt").write_text("", encoding="utf-8")
    running = running_tests(base)
    assert running == [
        "tests/ui/test_uat_workflow.py::test_x (process main, started 2026-10-05T01:00:00)"
    ]
    report = timeout_report(running)
    assert "90-minute process timeout" in report
    assert "Running when it was stopped: tests/ui/test_uat_workflow.py::test_x" in report
    assert "no test (between tests)" in timeout_report([])


def test_interrupted_qt_shard_names_the_test_and_only_unstarted_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)
    base = tmp_path / "current-test-qt-1"
    config = SimpleNamespace(
        getoption=lambda name: str(base) if name == "--ci-current-test-file" else 180,
        getini=lambda name: 600,
    )
    session = SimpleNamespace(items=[], stash=pytest.Stash())
    for name in ("first", "now", "now", "next", "next", "last"):
        session.items.append(
            SimpleNamespace(
                nodeid=f"tests/ui/test_{name}.py::test_{len(session.items)}",
                config=config,
                session=session,
                get_closest_marker=lambda _: None,
            )
        )
    wrapper = ci_shard_plugin.pytest_runtest_protocol(session.items[1], session.items[2])
    next(wrapper)
    report = running_tests(base, overdue_at=float("inf"))
    assert len(report) == 1
    assert "tests/ui/test_now.py::test_1" in report[0]
    assert report[0].endswith("Files not started: tests/ui/test_next.py, tests/ui/test_last.py")
    with pytest.raises(StopIteration):
        next(wrapper)
    assert running_tests(base) == []


def test_the_shard_plugin_records_the_running_test_only_while_it_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = tmp_path / "current-test-unit"
    monkeypatch.setenv("PYTEST_XDIST_WORKER", "gw3")

    class Config:
        @staticmethod
        def getoption(name: str) -> str:
            assert name == "--ci-current-test-file"
            return str(base)

        @staticmethod
        def getini(name: str) -> int:
            assert name == "faulthandler_timeout"
            return 600

    class Item:
        nodeid = "tests/unit/test_a.py::test_b"
        config = Config()

        @staticmethod
        def get_closest_marker(name: str) -> pytest.Mark:
            assert name == "timeout"
            return pytest.mark.timeout(2400).mark

    monkeypatch.setattr(
        ci_shard_plugin,
        "time",
        SimpleNamespace(strftime=lambda _format: "2026-10-05T01:00:00", monotonic=lambda: 1.0),
    )
    wrapper = ci_shard_plugin.pytest_runtest_protocol(Item(), None)
    next(wrapper)
    recorded = current_test_path(str(base), "gw3")
    assert recorded.read_text(encoding="utf-8") == (
        "tests/unit/test_a.py::test_b\t2026-10-05T01:00:00\t2401.0\n"
    )
    with pytest.raises(StopIteration):
        next(wrapper)
    assert recorded.read_text(encoding="utf-8") == ""


@pytest.mark.parametrize(
    ("ran", "record_test", "hinted"),
    [
        (200, "tests/unit/test_a.py::test_slow", True),
        (30, "tests/unit/test_a.py::test_slow", True),
        (200, "tests/unit/test_a.py::test_other", False),  # the worker had moved on
        (200, "", False),  # between tests
    ],
)
def test_a_worker_that_ends_mid_test_says_how_long_its_test_ran(
    tmp_path: Path, ran: int, record_test: str, hinted: bool
) -> None:
    """0.8.64: pytest-timeout's own report of a test past ``--timeout`` never reaches the
    output of a run with workers; the crash report says how long the test had run."""

    base = tmp_path / "current-test-unit"
    started = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - ran))
    record = f"{record_test}\t{started}\t1234.5\n" if record_test else ""
    current_test_path(str(base), "gw5").write_text(record, encoding="utf-8")
    options = {"--ci-current-test-file": str(base), "timeout": 180}

    class Config:
        @staticmethod
        def getoption(name: str, default: object = None) -> object:
            return options.get(name, default)

    worker = SimpleNamespace(config=Config(), gateway=SimpleNamespace(id="gw5"))
    message = "worker 'gw5' crashed while running 'tests/unit/test_a.py::test_slow'"
    report = SimpleNamespace(node=worker, longrepr=message)

    ci_shard_plugin.pytest_handlecrashitem("tests/unit/test_a.py::test_slow", report, None)

    added = str(report.longrepr).removeprefix(message)
    if not hinted:
        assert added == ""
        return
    assert added.startswith("; it had run for ")
    assert abs(int(added.removeprefix("; it had run for ").split(" s")[0]) - ran) <= 2
    assert ("past this run's --timeout of 180 s" in added) == (ran >= 180)


def test_only_qt_shards_keep_timeout_exceptions_out_of_gui_callbacks(tmp_path: Path) -> None:
    for shard in (*TEST_SHARDS, PERFORMANCE_SHARD):
        command = pytest_command(
            shard,
            argument_file=tmp_path / "files.txt",
            junit=tmp_path / "junit.xml",
            coverage=True,
            marker=CONCURRENT_MARKER,
        )
        assert "--timeout=180" in command
        assert ("--timeout-method=thread" in command) == (shard.lane == "serial-qt")


def test_a_test_blocked_with_the_gil_held_still_leaves_its_stack() -> None:
    """pytest-timeout's thread needs the GIL; faulthandler's C watchdog does not (0.7.56)."""

    root = Path(__file__).resolve().parents[2]
    options = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["tool"][
        "pytest"
    ]["ini_options"]
    assert options["faulthandler_timeout"] > 180  # above the matrix's --timeout
    # Its exit, from the watchdog thread while the GIL is held, hangs a Windows process.
    assert "faulthandler_exit_on_timeout" not in options
    assert "--timeout=180" in pytest_command(
        TEST_SHARDS[0],
        argument_file=Path("files.txt"),
        junit=Path("junit-unit.xml"),
        coverage=False,
        marker=CONCURRENT_MARKER,
    )


def test_a_shard_blocked_after_the_watchdog_dump_is_stopped_and_names_its_test(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The runner stops such a shard soon after the dump instead of after 90 minutes."""

    def blocked_shard(_shard: object, *, junit: Path, **_: object) -> list[str]:
        record = run_test_matrix.current_test_base(junit).with_name("current-test-qt-2-main.txt")
        script = (
            "import pathlib, time\n"
            f"pathlib.Path({str(record)!r}).write_text("
            "f'tests/ui/test_uat_workflow.py::test_hung\\t2026-10-05T01:00:00\\t"
            "{time.monotonic() - 1}\\n')\n"
            "print('Timeout (0:05:00)!', flush=True)\n"
            "print('Thread 0x0001 (most recent call first):', flush=True)\n"
            "time.sleep(60)\n"
        )
        return [sys.executable, "-c", script]

    monkeypatch.setattr(run_test_matrix, "pytest_command", blocked_shard)
    monkeypatch.setattr(run_test_matrix, "SHARD_POLL_SECONDS", 0.2)
    monkeypatch.setattr(run_test_matrix, "WATCHDOG_GRACE_SECONDS", 0)

    name, returncode, log = run_test_matrix._run_shard(
        tmp_path,
        tmp_path,
        next(s for s in TEST_SHARDS if s.name == "qt-2"),
        ["tests/ui"],
        coverage=False,
    )

    assert (name, returncode) == ("qt-2", 124)
    text = log.read_text(encoding="utf-8")
    assert "after the faulthandler watchdog dumped every thread's stack" in text
    assert "Running when it was stopped: tests/ui/test_uat_workflow.py::test_hung" in text
    assert run_test_matrix.watchdog_dumped(log)
    assert not run_test_matrix.watchdog_dumped(tmp_path / "missing.log")


@pytest.mark.parametrize("started, watch_after", [(0, 2400), (700, 600)])
def test_a_watchdog_dump_respects_the_current_test_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, started: int, watch_after: int
) -> None:
    shard = next(s for s in TEST_SHARDS if s.name == "stateful-1")
    base = current_test_base(tmp_path / f"junit-{shard.name}.xml")
    record = current_test_path(str(base), None)
    elapsed = 0

    class ShardProcess:
        def wait(self, *, timeout: int) -> int:
            nonlocal elapsed
            if elapsed >= 750:
                return 0
            elapsed += 150
            if elapsed >= started:
                record.write_text(
                    f"tests/test_case.py::test_active\t2026-10-05T01:00:00\t"
                    f"{started + watch_after}\n",
                    encoding="utf-8",
                )
            if elapsed == 600:
                log.write("Timeout (0:10:00)!\n")
                log.flush()
            raise subprocess.TimeoutExpired("pytest", timeout)

    def popen(_command: object, *, stdout: TextIO, **_kwargs: object) -> ShardProcess:
        nonlocal log
        log = stdout
        return ShardProcess()

    log: TextIO
    monkeypatch.setattr(run_test_matrix, "time", SimpleNamespace(monotonic=lambda: elapsed))
    monkeypatch.setattr(run_test_matrix.subprocess, "Popen", popen)
    monkeypatch.setattr(run_test_matrix, "_stop_process_tree", lambda _process: None)

    name, returncode, _ = run_test_matrix._run_shard(
        tmp_path, tmp_path, shard, ["tests/integration"], coverage=False
    )

    assert (name, returncode) == (shard.name, 0)


def test_the_performance_proofs_start_beside_the_serial_tail_once_the_parallel_shards_pass() -> (
    None
):
    """0.7.78 (part B): not after the slowest Qt shard, and never after a failure."""

    full = shards_for("full")
    serial_done = {shard.name: 0 for shard in full if not shard.workers}

    assert not run_test_matrix.performance_may_start(full, {}, tier="full")
    assert not run_test_matrix.performance_may_start(full, {"unit": 0}, tier="full")
    assert not run_test_matrix.performance_may_start(full, serial_done, tier="full")
    assert run_test_matrix.performance_may_start(full, {"unit": 0, "integration": 0}, tier="full")
    assert not run_test_matrix.performance_may_start(
        full, {"unit": 0, "integration": 0, "qt-2": 1}, tier="full"
    )
    assert not run_test_matrix.performance_may_start(
        shards_for("fast"), {"unit": 0, "integration": 0}, tier="fast"
    )


def test_shards_balance_only_the_tests_their_lane_runs(tmp_path: Path) -> None:
    """0.7.78 (part B): ``-m`` deselects before the balancing.

    matrix-2's stateful-1 ran no test (exit 5): the million-entry performance proof, deselected
    from the serial lane by ``-m "not performance"``, was still balanced onto shard 1 and
    outweighed every stateful test, so shards 2 and 3 took them all.
    """

    root = Path(__file__).resolve().parents[2]
    (tmp_path / "pytest.ini").write_text(
        "[pytest]\nmarkers =\n    proof: a long proof another lane runs\n", encoding="utf-8"
    )
    (tmp_path / "test_lane.py").write_text(
        "import pytest\n\n\n"
        "@pytest.mark.proof\ndef test_proof():\n    pass\n\n\n"
        '@pytest.mark.parametrize("case", range(9))\ndef test_small(case):\n    pass\n',
        encoding="utf-8",
    )
    tests = {"test_lane.py::test_proof": 100.0}
    tests.update({f"test_lane.py::test_small[{case}]": 1.0 for case in range(9)})
    (tmp_path / "durations.json").write_text(
        json.dumps({"schema_version": 1, "tests": tests}), encoding="utf-8"
    )
    environment = {**os.environ, "PYTHONPATH": str(root)}
    environment.pop("PYTEST_ADDOPTS", None)
    for index in range(3):
        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "test_lane.py",
                "-m",
                "not proof",
                "-p",
                "scripts.ci_shard_plugin",
                f"--ci-shard-index={index}",
                "--ci-shard-count=3",
                "--ci-shard-durations=durations.json",
                "-q",
                "-p",
                "no:cacheprovider",
            ],
            cwd=tmp_path,
            env=environment,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert completed.returncode == 0, completed.stdout + completed.stderr
        assert "3 passed" in completed.stdout, completed.stdout
