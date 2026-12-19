"""Run the repository's fast or exhaustive safety-preserving test matrix locally."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path

try:
    from scripts.ci_test_plan import plan, validate
except ModuleNotFoundError:  # Direct ``python scripts/run_test_matrix.py`` execution.
    from ci_test_plan import plan, validate


@dataclass(frozen=True, slots=True)
class TestShard:
    name: str
    lane: str
    workers: int
    shard_index: int = 0
    shard_count: int = 1


TEST_SHARDS = (
    TestShard("unit", "parallel-unit", 6),
    TestShard("integration", "parallel-integration", 4),
    TestShard("stateful-1", "serial-stateful", 0, 0, 2),
    TestShard("stateful-2", "serial-stateful", 0, 1, 2),
    TestShard("qt-1", "serial-qt", 0, 0, 4),
    TestShard("qt-2", "serial-qt", 0, 1, 4),
    TestShard("qt-3", "serial-qt", 0, 2, 4),
    TestShard("qt-4", "serial-qt", 0, 3, 4),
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
    waiting: list[TestShard], finished: dict[str, int], *, tier: str
) -> list[TestShard]:
    """Release each shard once. The timing tests only wait for unit to finish."""
    defer_stateful = tier == "full" and "unit" not in finished
    ready = [s for s in waiting if not defer_stateful or s.lane != "serial-stateful"]
    waiting[:] = [s for s in waiting if s not in ready]
    return ready


def shards_for(tier: str) -> tuple[TestShard, ...]:
    if tier == "fast":
        return TEST_SHARDS[:2]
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
        command.extend(("-n", str(shard.workers), "--dist", "worksteal"))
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


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tier", choices=("fast", "full"), default="fast")
    parser.add_argument("--jobs", type=int, default=min(8, os.cpu_count() or 1))
    parser.add_argument("--output-dir", type=Path, default=Path("dist/test-evidence"))
    args = parser.parse_args()
    if not 1 <= args.jobs <= 8:
        parser.error("--jobs must be between 1 and 8")

    root = Path(__file__).resolve().parents[1]
    lane_plan = plan(root)
    validate(lane_plan, root)
    evidence = (root / args.output_dir).resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    selected = shards_for(args.tier)
    coverage = args.tier == "full"
    print(f"Running {len(selected)} {args.tier} test shard(s) with concurrency {args.jobs}...")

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
    with ThreadPoolExecutor(
        max_workers=args.jobs + 1, thread_name_prefix="pytest-shard"
    ) as executor:
        waiting = list(selected)
        pending: set[Future[tuple[str, int, Path]]] = set()
        while waiting or pending:
            for shard in take_ready_shards(waiting, finished, tier=args.tier):
                pending.add(
                    executor.submit(
                        _run_shard, root, evidence, shard, lane_plan[shard.lane], coverage=coverage
                    )
                )
            if not pending:
                raise RuntimeError("A test group is waiting for an unscheduled unit shard.")
            done, pending = wait(pending, return_when=FIRST_COMPLETED)
            for future in done:
                name, returncode, log = future.result()
                print(
                    f"{name}: {'passed' if returncode == 0 else f'failed ({returncode})'} - {log}",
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

    environment = os.environ.copy()
    environment["COVERAGE_FILE"] = str(evidence / ".coverage")
    _run_checked(
        [sys.executable, "-m", "coverage", "combine", "--keep", str(evidence)],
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
    junit = sorted(evidence.glob("junit-*.xml"))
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
