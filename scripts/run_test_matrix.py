"""Run the repository's fast or exhaustive safety-preserving test matrix locally."""

from __future__ import annotations

import argparse
import os
import re
import stat
import subprocess
import sys
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from pathlib import Path

try:
    from scripts.ci_test_plan import (
        NOT_RUN_PREFIX,
        TEST_SHARDS,
        TestShard,
        files_by_shard,
        plan,
        validate,
    )
except ModuleNotFoundError:  # Direct ``python scripts/run_test_matrix.py`` execution.
    from ci_test_plan import (
        NOT_RUN_PREFIX,
        TEST_SHARDS,
        TestShard,
        files_by_shard,
        plan,
        validate,
    )


# Scale proofs (pytest marker ``performance``) are slow and time-bound. The concurrent shards
# deselect them and the full tier runs them on their own, so each test still runs exactly once
# while the million-entry proof never competes with the parallel (xdist) shards for CPU.
# 0.7.78 (part B): they start once the parallel shards have passed, beside the serial stateful
# and Qt tail (one process each), instead of after every shard: the proofs bound memory, not
# time (each measures its peak in its own interpreter), and the 210 s they took after the
# slowest Qt shard was the matrix's last stage.
PERFORMANCE_SHARD = TestShard("performance", "performance", 0)
CONCURRENT_MARKER = "not performance"
PERFORMANCE_MARKER = "performance"


def performance_may_start(
    selected: tuple[TestShard, ...], finished: dict[str, int], *, tier: str
) -> bool:
    """Whether the full tier's performance proofs may start now (0.7.78 part B).

    ``finished`` maps each finished shard's name to its return code. They start when every
    parallel (xdist) shard has finished and no shard has failed so far.
    """

    if tier != "full" or any(returncode for returncode in finished.values()):
        return False
    return all(shard.name in finished for shard in selected if shard.workers)


def take_ready_shards(
    waiting: list[TestShard], finished: dict[str, int], *, tier: str, jobs: int = 2
) -> list[TestShard]:
    """Keep the private runner grouping at one or two slots. Fill larger local requests."""
    selected = shards_for(tier)
    active = [s for s in selected if s not in waiting and s.name not in finished]
    units_done = all(s.name in finished for s in selected if s.lane == "parallel-unit")
    ready: list[TestShard] = []
    one_per_group = jobs <= 2
    for lanes in (("parallel-unit", "serial-stateful"), ("parallel-integration", "serial-qt")):
        if one_per_group and any(s.lane in lanes for s in active):
            continue
        for shard in waiting.copy():
            if len(active) + len(ready) >= jobs:
                return ready
            if shard.lane in lanes and (shard.lane != "serial-stateful" or units_done):
                ready.append(shard)
                waiting.remove(shard)
                if one_per_group:
                    break
    return ready


def shards_for(tier: str) -> tuple[TestShard, ...]:
    if tier == "fast":
        return tuple(shard for shard in TEST_SHARDS if shard.lane.startswith("parallel-"))
    if tier == "full":
        return TEST_SHARDS
    raise ValueError(f"unknown test tier: {tier}")


def _console_safe_text(value: str, *, encoding: str | None) -> str:
    """Preserve failure-log output even when the Windows console is not UTF-8."""

    selected = encoding or "utf-8"
    return value.encode(selected, errors="replace").decode(selected)


SHARD_PROCESS_TIMEOUT_SECONDS = 90 * 60
# Faulthandler dumps stacks at 600 s even when a test is permitted to run longer. Give the
# current test its full budget and a grace period before stopping the process tree.
WATCHDOG_GRACE_SECONDS = 120
SHARD_POLL_SECONDS = 15
_WATCHDOG_DUMP = re.compile(r"^Timeout \(\d+:\d{2}:\d{2}\)!", re.MULTILINE)


def watchdog_dumped(log: Path) -> bool:
    """True once faulthandler's watchdog has dumped the stacks of a blocked test into ``log``."""

    try:
        return bool(_WATCHDOG_DUMP.search(log.read_text(encoding="utf-8", errors="replace")))
    except OSError:
        return False


def current_test_base(junit: Path) -> Path:
    """Where a shard's pytest processes record their running test (``<base>-<worker>.txt``)."""

    return junit.with_name(junit.stem.replace("junit-", "current-test-", 1))


def running_tests(base: Path, *, overdue_at: float | None = None) -> list[str]:
    """The tests a shard's pytest processes were running (0.7.56), one entry per process."""

    running = []
    for path in sorted(base.parent.glob(f"{base.name}-*.txt")):
        try:
            record = path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if not record:
            continue
        first, _, remainder = record.partition("\n")
        nodeid, _, times = first.partition("\t")
        started, _, deadline = times.partition("\t")
        if overdue_at is not None:
            try:
                eligible = overdue_at >= float(deadline) + WATCHDOG_GRACE_SECONDS
            except ValueError:
                continue
            if not eligible:
                continue
        worker = path.stem.removeprefix(f"{base.name}-")
        detail = f"\n{remainder}" if remainder else ""
        running.append(f"{nodeid} (process {worker}, started {started or 'unknown'}){detail}")
    return running


def never_ran(log: Path) -> str:
    """The shard plugin's line about collected tests without a result, or "" (0.9.2).

    Workers run with ``--max-worker-restart=0``, so one that ends (killed for memory or past
    ``--timeout``) stops the run: its queue never starts, while the summary still counts only
    what passed. The 0.9.2 Linux trial hid 27 automation files behind "8,197 passed".
    """

    try:
        lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return next((line for line in lines if line.startswith(NOT_RUN_PREFIX)), "")


def timeout_report(running: list[str], *, watchdog: bool = False) -> str:
    """The lines a shard's log ends with when it was stopped."""

    named = "; ".join(running) if running else "no test (between tests)"
    reason = (
        "A test exceeded its watchdog budget after the faulthandler watchdog dumped every "
        "thread's stack (above); the shard was stopped."
        if watchdog
        else f"Shard exceeded its {SHARD_PROCESS_TIMEOUT_SECONDS // 60}-minute process timeout."
    )
    return f"\n{reason}\nRunning when it was stopped: {named}\n"


def _stop_process_tree(process: subprocess.Popen[bytes]) -> None:
    """Stop pytest and its xdist workers; ``Popen.kill`` alone would leave the workers running."""

    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(process.pid)],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        process.kill()
    try:
        process.wait(timeout=60)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def pytest_command(
    shard: TestShard,
    *,
    argument_file: Path,
    junit: Path,
    coverage: bool,
    marker: str,
) -> list[str]:
    """Build one shard's pytest command line (``marker`` is a ``-m`` expression)."""

    command = [
        sys.executable,
        "-m",
        "pytest",
        f"@{argument_file}",
        "-m",
        marker,
        "--timeout=180",
        "--durations=50",
        "--durations-min=0.10",
        f"--junitxml={junit}",
        "-p",
        "scripts.ci_shard_plugin",
        f"--ci-shard-index={shard.shard_index}",
        f"--ci-shard-count={shard.shard_count}",
        "--ci-shard-durations=.github/ci-test-durations.json",
        f"--ci-current-test-file={current_test_base(junit)}",
        "-q",
        "-p",
        "no:cacheprovider",
    ]
    # Raising a timeout inside a Qt callback can leave the coverage lock held on Linux.
    if shard.lane == "serial-qt":
        command.append("--timeout-method=thread")
    if coverage:
        command.extend(("--cov=beatneat", "--cov-branch", "--cov-report="))
    if shard.workers:
        command.extend(("-n", str(shard.workers), "--dist", "worksteal", "--max-worker-restart=0"))
    return command


def _run_shard(
    root: Path,
    evidence: Path,
    shard: TestShard,
    lane_paths: list[str],
    *,
    coverage: bool,
    marker: str = CONCURRENT_MARKER,
) -> tuple[str, int, Path]:
    argument_file = evidence / f"test-files-{shard.name}.txt"
    argument_file.write_text("\n".join(lane_paths) + "\n", encoding="utf-8")
    junit = evidence / f"junit-{shard.name}.xml"
    log = evidence / f"pytest-{shard.name}.log"
    command = pytest_command(
        shard, argument_file=argument_file, junit=junit, coverage=coverage, marker=marker
    )
    environment = os.environ.copy()
    for name in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "PYTEST_DISABLE_PLUGIN_AUTOLOAD"):
        environment.pop(name, None)
    environment["QT_QPA_PLATFORM"] = "offscreen"
    environment["COVERAGE_FILE"] = str(evidence / f".coverage.{shard.name}")
    base = current_test_base(junit)
    for stale in base.parent.glob(f"{base.name}-*.txt"):
        stale.unlink()
    with log.open("w", encoding="utf-8") as stream:
        process = subprocess.Popen(
            command, cwd=root, env=environment, stdout=stream, stderr=subprocess.STDOUT
        )
        deadline = time.monotonic() + SHARD_PROCESS_TIMEOUT_SECONDS
        dumped_at: float | None = None
        while True:
            try:
                returncode = process.wait(timeout=SHARD_POLL_SECONDS)
                break
            except subprocess.TimeoutExpired:
                now = time.monotonic()
                if dumped_at is None and watchdog_dumped(log):
                    dumped_at = now
                blocked = (
                    dumped_at is not None
                    and now - dumped_at >= WATCHDOG_GRACE_SECONDS
                    and bool(running_tests(base, overdue_at=now))
                )
                if now < deadline and not blocked:
                    continue
                running = running_tests(base)
                _stop_process_tree(process)
                stream.flush()
                stream.write(timeout_report(running, watchdog=blocked))
                return shard.name, 124, log
        if returncode and shard.lane == "serial-qt":
            for record in running_tests(base):
                stream.write(f"\nInterrupted during {record}\n")
    return shard.name, returncode, log


def _run_checked(command: list[str], *, root: Path, environment: dict[str, str]) -> None:
    result = subprocess.run(command, cwd=root, env=environment, check=False)
    if result.returncode:
        raise SystemExit(result.returncode)


def _evidence_stamp(path: Path) -> tuple[int, int, int] | None:
    """Identify a nonempty result in a possibly reused local output directory."""
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or not info.st_size:
        return None
    return info.st_ino, info.st_size, info.st_mtime_ns


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tier", choices=("fast", "full"), default="fast")
    parser.add_argument(
        "--jobs",
        type=int,
        help="Concurrent test shards (1 to 8). Defaults to the CPU count capped at 2.",
    )
    parser.add_argument("--output-dir", type=Path, default=Path("dist/test-evidence"))
    args = parser.parse_args()
    jobs = min(2, os.cpu_count() or 1) if args.jobs is None else args.jobs
    if not 1 <= jobs <= 8:
        parser.error("--jobs must be between 1 and 8")

    root = Path(__file__).resolve().parents[1]
    lane_plan = plan(root)
    validate(lane_plan, root)
    files = files_by_shard(lane_plan)
    evidence = (root / args.output_dir).resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    selected = shards_for(args.tier)
    coverage = args.tier == "full"
    expected = (*selected, PERFORMANCE_SHARD) if coverage else ()
    junit = [evidence / f"junit-{shard.name}.xml" for shard in expected]
    data = [evidence / f".coverage.{shard.name}" for shard in expected]
    previous = {path: _evidence_stamp(path) for path in (*junit, *data)}
    print(f"Running {len(selected)} {args.tier} test shard(s) with concurrency {jobs}...")
    if args.jobs is not None:
        print(
            f"With --jobs {jobs}, allow several GiB of memory per concurrent shard "
            "including its pytest workers.",
            flush=True,
        )

    failures: list[tuple[str, int, Path]] = []
    finished: dict[str, int] = {}
    performance_started = False

    def start_performance(executor: ThreadPoolExecutor) -> Future[tuple[str, int, Path]]:
        print("Running the performance proofs beside the serial shards...", flush=True)
        return executor.submit(
            _run_shard,
            root,
            evidence,
            PERFORMANCE_SHARD,
            ["tests"],
            coverage=coverage,
            marker=PERFORMANCE_MARKER,
        )

    # One worker more than --jobs: the performance proofs run beside the serial tail.
    with ThreadPoolExecutor(max_workers=jobs + 1, thread_name_prefix="pytest-shard") as executor:
        waiting = list(selected)
        pending: set[Future[tuple[str, int, Path]]] = set()
        while waiting or pending:
            for shard in take_ready_shards(waiting, finished, tier=args.tier, jobs=jobs):
                pending.add(
                    executor.submit(
                        _run_shard, root, evidence, shard, files[shard.name], coverage=coverage
                    )
                )
            if not pending:
                raise RuntimeError("A test group is waiting for an unscheduled unit shard.")
            done, pending = wait(pending, return_when=FIRST_COMPLETED)
            for future in done:
                name, returncode, log = future.result()
                lost = never_ran(log)
                # Tests that never ran fail the shard even if pytest's exit code says otherwise.
                returncode = returncode or int(bool(lost))
                print(
                    f"{name}: {'passed' if returncode == 0 else f'failed ({returncode})'}"
                    f"{f' - {lost}' if lost else ''} - {log}",
                    flush=True,
                )
                finished[name] = returncode
                if returncode:
                    failures.append((name, returncode, log))
            if not performance_started and performance_may_start(
                selected, finished, tier=args.tier
            ):
                performance_started = True
                pending.add(start_performance(executor))
            if (
                not waiting
                and not pending
                and not performance_started
                and not failures
                and args.tier == "full"
            ):
                performance_started = True
                pending.add(start_performance(executor))
    if failures:
        for name, _returncode, log in failures:
            print(f"\n--- {name} failure log ---")
            print(
                _console_safe_text(
                    log.read_text(encoding="utf-8", errors="replace"),
                    encoding=sys.stdout.encoding,
                )
            )
        return 1
    if not coverage:
        print("Fast tier passed. This omits serial stateful/Qt and coverage release evidence.")
        return 0

    invalid = [
        path.name
        for path, before in previous.items()
        if (after := _evidence_stamp(path)) is None or after == before
    ]
    if invalid:
        raise SystemExit(f"Missing, empty or stale matrix evidence: {', '.join(invalid)}")

    environment = os.environ.copy()
    environment["COVERAGE_FILE"] = str(evidence / ".coverage")
    _run_checked(
        [sys.executable, "-m", "coverage", "combine", "--keep", *(str(path) for path in data)],
        root=root,
        environment=environment,
    )
    _run_checked(
        [sys.executable, "-m", "coverage", "report", "--show-missing"],
        root=root,
        environment=environment,
    )
    coverage_json = evidence / "coverage.json"
    _run_checked(
        [sys.executable, "-m", "coverage", "json", "-o", str(coverage_json)],
        root=root,
        environment=environment,
    )
    _run_checked(
        [sys.executable, "scripts/verify_coverage.py", str(coverage_json)],
        root=root,
        environment=environment,
    )
    _run_checked(
        [
            sys.executable,
            "scripts/ci_test_timings.py",
            *(str(path) for path in junit),
            "--previous",
            ".github/ci-test-durations.json",
            "--output",
            str(evidence / "ci-test-durations-next.json"),
            "--source",
            "local exhaustive matrix",
        ],
        root=root,
        environment=environment,
    )
    print(f"Full behavior, branch coverage, and next timing evidence passed in {evidence}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
