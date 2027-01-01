from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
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
    assert [(s.name, s.workers) for s in shards_for("fast")] == [
        ("unit", 2),
        ("unit-automation-1", 2),
        ("unit-automation-2", 2),
        ("unit-rest", 3),
        ("integration", 2),
    ]
    assert shards_for("full") == TEST_SHARDS
    assert len(TEST_SHARDS) == 12
    assert len({s.name for s in TEST_SHARDS}) == len(TEST_SHARDS)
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
def test_stateful_follows_every_unit_part_even_on_failure(unit_exit: int) -> None:
    waiting = list(shards_for("full"))
    finished: dict[str, int] = {}

    def release(**results: int) -> list[str]:
        finished.update(results)
        return [s.name for s in run_test_matrix.take_ready_shards(waiting, finished, tier="full")]

    assert release() == ["unit", "integration"]
    assert not release()
    assert release(unit=unit_exit) == ["unit-automation-1"]
    assert release(**{"unit-automation-1": unit_exit}) == ["unit-automation-2"]
    assert release(**{"unit-automation-2": unit_exit}) == ["unit-rest"]
    assert release(integration=0) == ["qt-1"]
    assert release(**{"unit-rest": unit_exit}) == ["stateful-1"]
    assert release(**{"stateful-1": 1}) == ["stateful-2"]
    for index in range(1, 5):
        assert release(**{f"qt-{index}": 0}) == [f"qt-{index + 1}"]
    assert not waiting
    assert not release()


@pytest.mark.parametrize("tier", ["fast", "full"])
@pytest.mark.parametrize("jobs", range(1, 9))
def test_local_jobs_limit_releases_every_shard_once(tier: str, jobs: int) -> None:
    waiting = list(shards_for(tier))
    finished: dict[str, int] = {}
    while waiting:
        ready = run_test_matrix.take_ready_shards(waiting, finished, tier=tier, jobs=jobs)
        assert 1 <= len(ready) <= jobs
        if not finished:
            eligible = [s for s in shards_for(tier) if s.lane != "serial-stateful"]
            assert len(ready) == min(jobs, len(eligible))
        assert not run_test_matrix.take_ready_shards(waiting, finished, tier=tier, jobs=jobs)
        assert all(shard.name not in finished for shard in ready)
        finished.update({shard.name: 0 for shard in ready})
    assert set(finished) == {shard.name for shard in shards_for(tier)}


@pytest.mark.parametrize("unit_exit", [0, 1])
def test_extra_local_slots_wait_for_the_last_unit_part_even_on_failure(unit_exit: int) -> None:
    waiting = list(shards_for("full"))
    finished: dict[str, int] = {}

    def release(**results: int) -> set[str]:
        finished.update(results)
        return {
            s.name
            for s in run_test_matrix.take_ready_shards(waiting, finished, tier="full", jobs=8)
        }

    # Ten shards may start; eight slots take all but the last two Qt shards.
    assert release() == {s.name for s in TEST_SHARDS if s.lane != "serial-stateful"} - {
        "qt-4",
        "qt-5",
    }
    assert release(unit=unit_exit, integration=0) == {"qt-4", "qt-5"}
    assert not release(**{"unit-rest": unit_exit, "unit-automation-1": unit_exit})
    assert release(**{"unit-automation-2": unit_exit}) == {"stateful-1", "stateful-2"}
    assert not waiting


@pytest.mark.parametrize("jobs", [None, 1, 2, 3, 8])
def test_local_fast_runner_submits_only_the_files_for_each_part(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    jobs: int | None,
) -> None:
    from scripts import ci_test_plan

    submitted: dict[str, list[str]] = {}
    limit = jobs if jobs is not None else 2
    first_started = threading.Event()
    first_batch = threading.Barrier(
        min(limit, len(shards_for("fast"))), action=first_started.set, timeout=10
    )

    def record(root, evidence, shard, files, *, coverage):
        assert shard.name not in submitted and not coverage
        submitted[shard.name] = files
        if not first_started.is_set():
            # Require the requested parallelism without sleeping or launching pytest.
            first_batch.wait()
        return shard.name, 0, evidence / "unused.log"

    monkeypatch.setattr(run_test_matrix, "_run_shard", record)
    monkeypatch.setattr(os, "cpu_count", lambda: 16)
    argv = ["matrix", "--tier", "fast", "--output-dir", str(tmp_path)]
    if jobs is not None:
        argv.extend(["--jobs", str(jobs)])
    monkeypatch.setattr(sys, "argv", argv)
    assert run_test_matrix.main() == 0
    assert first_started.is_set()
    lines = capsys.readouterr().out.splitlines()
    assert f"concurrency {limit}" in lines[0]
    notices = [line for line in lines if "--jobs" in line and "memory" in line.lower()]
    assert len(notices) == int(jobs is not None)
    if jobs is not None:
        assert f"--jobs {jobs}" in notices[0]
    paths = ci_test_plan.files_by_shard(ci_test_plan.plan(Path(__file__).resolve().parents[2]))
    assert submitted == {shard.name: paths[shard.name] for shard in shards_for("fast")}


def test_failure_log_text_is_safe_for_a_legacy_windows_console() -> None:
    assert _console_safe_text("failure \ufffd detail", encoding="cp1252") == "failure ? detail"
    assert _console_safe_text("failure \ufffd detail", encoding=None) == "failure \ufffd detail"


@pytest.mark.parametrize("fault", ["none", "stale", "missing", "empty", "failure"])
def test_full_runner_requires_fresh_pairs_for_every_part_and_performance(
    fault: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Exercise the real scheduler and aggregation without starting any child processes.
    started: list[str] = []
    checked: list[list[str]] = []
    eight_started = threading.Barrier(8, timeout=10)
    for name in ("junit-retired.xml", ".coverage.retired", ".coverage.unit-rest"):
        (tmp_path / name).write_bytes(b"old")

    def record(root, evidence, shard, files, *, coverage, marker=CONCURRENT_MARKER):
        assert coverage
        assert shard.name not in started
        started.append(shard.name)
        if fault == "none" and len(started) <= eight_started.parties:
            eight_started.wait()
        assert marker == (PERFORMANCE_MARKER if shard == PERFORMANCE_SHARD else CONCURRENT_MARKER)
        if shard == PERFORMANCE_SHARD:
            assert files == ["tests/performance"]
        log = evidence / "unused.log"
        if shard.name == "unit-automation-1" and fault == "failure":
            log.write_text("failed", encoding="utf-8")
            return shard.name, 1, log
        if shard.name != "unit-rest" or fault != "stale":
            (evidence / f".coverage.{shard.name}").write_bytes(b"new coverage")
        if shard.name != "unit-automation-2" or fault != "missing":
            junit = evidence / f"junit-{shard.name}.xml"
            junit.write_bytes(b"" if fault == "empty" and shard == PERFORMANCE_SHARD else b"new")
        return shard.name, 0, log

    monkeypatch.setattr(run_test_matrix, "_run_shard", record)
    monkeypatch.setattr(
        run_test_matrix, "_run_checked", lambda command, **kw: checked.append(command)
    )
    argv = ["matrix", "--tier", "full", "--output-dir", str(tmp_path)]
    if fault == "none":
        argv.extend(["--jobs", "8"])
    monkeypatch.setattr(sys, "argv", argv)
    if fault in {"stale", "missing", "empty"}:
        with pytest.raises(SystemExit, match="evidence"):
            run_test_matrix.main()
        assert not checked
        return

    assert run_test_matrix.main() == int(fault == "failure")
    expected = {shard.name for shard in TEST_SHARDS}
    if fault == "failure":
        assert set(started) == expected
        assert not checked
        return
    expected.add(PERFORMANCE_SHARD.name)
    assert set(started) == expected
    combine = next(c for c in checked if "combine" in c)
    assert set(combine[combine.index("--keep") + 1 :]) == {
        str(tmp_path / f".coverage.{name}") for name in expected
    }
    timings = next(c for c in checked if "scripts/ci_test_timings.py" in c)
    assert set(timings[2 : timings.index("--previous")]) == {
        str(tmp_path / f"junit-{name}.xml") for name in expected
    }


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


def test_performance_marks_outside_the_dedicated_directory_fail_before_deselection() -> None:
    from types import SimpleNamespace

    item = SimpleNamespace(
        nodeid="tests/performance/test_scale.py::test_big",
        get_closest_marker=lambda key: key == "performance" or None,
    )
    ci_shard_plugin.pytest_itemcollected(item)
    item.nodeid = "tests/performance_extra/test_scale.py::test_big"
    with pytest.raises(pytest.UsageError, match="tests/performance/"):
        ci_shard_plugin.pytest_itemcollected(item)
    item.get_closest_marker = lambda key: None
    ci_shard_plugin.pytest_itemcollected(item)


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


def test_no_performance_test_stands_outside_its_folder() -> None:
    """The plugin above ends a shard at the first one, and the files after it never run."""

    tests = Path(__file__).resolve().parents[1]
    mark = "@pytest.mark." + "performance"
    astray = [
        path.relative_to(tests).as_posix()
        for path in tests.rglob("test_*.py")
        if path.parent.name != "performance"
        and (
            mark in (text := path.read_text(encoding="utf-8"))
            or "\npytestmark = pytest.mark.performance" in text
        )
    ]
    assert not astray, f"Move these speed tests to tests/performance/: {astray}"


def test_a_killed_shard_names_the_tests_it_was_running(tmp_path: Path) -> None:
    """0.7.56: a shard stopped at its process timeout reports what each process was running."""

    junit = tmp_path / "junit-qt-2.xml"
    command = pytest_command(
        next(s for s in TEST_SHARDS if s.name == "qt-2"),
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
        if shard.workers:
            assert command[command.index("-n") + 1] == str(shard.workers)
            assert command[command.index("--dist") + 1] == "worksteal"
            assert "--max-worker-restart=0" in command
        assert f"--ci-shard-index={shard.shard_index}" in command
        assert f"--ci-shard-count={shard.shard_count}" in command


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
    parallel = {shard.name: 0 for shard in full if shard.workers}
    for missing in parallel:
        subset = {name: code for name, code in parallel.items() if name != missing}
        assert not run_test_matrix.performance_may_start(full, subset, tier="full")
    assert run_test_matrix.performance_may_start(full, parallel, tier="full")
    assert not run_test_matrix.performance_may_start(full, {**parallel, "qt-2": 1}, tier="full")
    assert not run_test_matrix.performance_may_start(shards_for("fast"), parallel, tier="fast")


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


def test_the_shard_plugin_counts_collected_tests_without_a_result_by_file() -> None:
    collected = [
        "tests/a.py::test_1",
        "tests/a.py::test_2",
        "tests/b.py::test_1",
        "tests/c.py::test_1",
        "tests/c.py::test_2",
    ]
    assert ci_shard_plugin.not_run(collected, set(collected)) == ("", [])
    summary, never = ci_shard_plugin.not_run(
        collected, {"tests/a.py::test_1", "tests/c.py::test_1"}
    )
    assert summary == (
        "Never ran: 1 files, and 2 more in part (3 of 5 collected tests have no result)"
    )
    assert never == ["tests/b.py"]


@pytest.mark.parametrize(("ends", "restarts"), [(False, 0), (True, 0), (True, 1)])
def test_a_worker_that_ends_leaves_the_files_it_never_ran_in_the_summary(
    tmp_path: Path, ends: bool, restarts: int
) -> None:
    """0.9.2: workers are not replaced (--max-worker-restart=0). On Linux an automation worker
    killed for memory stopped the run, and 27 files that never ran hid behind "8,197 passed"."""

    root = Path(__file__).resolve().parents[2]
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    end = "os._exit(1)" if ends else "pass"
    (tmp_path / "test_a.py").write_text(
        f"import os\n\n\ndef test_1():\n    pass\n\n\ndef test_2():\n    {end}\n\n\n"
        "def test_3():\n    pass\n",
        encoding="utf-8",
    )
    for name in ("b", "c"):
        (tmp_path / f"test_{name}.py").write_text("def test_1():\n    pass\n", encoding="utf-8")
    environment = {**os.environ, "PYTHONPATH": str(root)}
    environment.pop("PYTEST_ADDOPTS", None)
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "test_a.py",
            "test_b.py",
            "test_c.py",
            "-p",
            "scripts.ci_shard_plugin",
            "-n",
            "1",
            f"--max-worker-restart={restarts}",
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
    output = completed.stdout + completed.stderr
    log = tmp_path / "pytest.log"
    log.write_text(output, encoding="utf-8")
    if not ends:
        assert completed.returncode == 0, output
        assert run_test_matrix.never_ran(log) == ""
        return
    assert completed.returncode == 1, output
    if restarts:
        assert run_test_matrix.never_ran(log) == (
            "Never ran: 0 files, and 0 more in part (0 of 5 collected tests have no result); "
            "worker gw0 ended and was replaced"
        ), output
        assert "4 passed" in output
        return
    assert run_test_matrix.never_ran(log) == (
        "Never ran: 2 files, and 1 more in part (3 of 5 collected tests have no result); "
        "worker gw0 ended and was not replaced"
    )
    assert "  not started: test_b.py" in output and "  not started: test_c.py" in output


def test_the_runner_fails_and_names_a_shard_whose_tests_never_ran(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    lost = "Never ran: 27 files, and 1 more in part (1,111 of 9,405 collected tests have no result)"

    def record(root, evidence, shard, files, *, coverage):
        log = evidence / f"pytest-{shard.name}.log"
        # An exit code of 0 must not hide tests that never ran.
        log.write_text(f"8,197 passed\n{lost}\n" if shard.name == "unit-automation-2" else "")
        return shard.name, 0, log

    monkeypatch.setattr(run_test_matrix, "_run_shard", record)
    monkeypatch.setattr(sys, "argv", ["matrix", "--tier", "fast", "--output-dir", str(tmp_path)])
    assert run_test_matrix.main() == 1
    out = capsys.readouterr().out
    assert f"unit-automation-2: failed (1) - {lost} - " in out
    assert "unit-automation-1: passed - " in out
    assert run_test_matrix.never_ran(tmp_path / "missing.log") == ""
