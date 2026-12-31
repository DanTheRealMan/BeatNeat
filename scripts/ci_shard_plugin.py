"""Small pytest plugin for deterministic case-level CI sharding."""

from __future__ import annotations

import hashlib
import json
import os
import time
from collections import Counter
from collections.abc import Collection, Generator, Sequence
from pathlib import Path
from typing import Any

import pytest
from scripts.ci_test_plan import NOT_RUN_PREFIX, shard_for, timing_balanced_shards
from scripts.ci_test_timings import load_durations

_QT_FILES = pytest.StashKey[tuple[str, ...]]()


def _qt_remainder(item: pytest.Item) -> str:
    """The files still to start in this serial shard, after collection and deselection."""

    files = item.session.stash.get(_QT_FILES, ())
    if not files:
        files = tuple(dict.fromkeys(test.nodeid.partition("::")[0] for test in item.session.items))
        item.session.stash[_QT_FILES] = files
    index = files.index(item.nodeid.partition("::")[0])
    return "Files not started: " + (", ".join(files[index + 1 :]) or "none") + "\n"


def pytest_addoption(parser: Any) -> None:
    parser.addoption("--ci-qt-partition", default="", help="record this Qt batch assignment")
    group = parser.getgroup("mp3-cleaner-ci-sharding")
    group.addoption("--ci-shard-index", type=int, default=0)
    group.addoption("--ci-shard-count", type=int, default=1)
    group.addoption("--ci-shard-durations", type=str, default="")
    group.addoption(
        "--ci-current-test-file",
        type=str,
        default="",
        help="record the running test here, one file per pytest process",
    )


def current_test_path(base: str, worker: str | None) -> Path:
    """The file one pytest process (an xdist worker or the only process) records into."""

    return Path(f"{base}-{worker or 'main'}.txt")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item: Any, nextitem: Any) -> Generator[None, None, None]:
    """Keep the running test's node id on disk, so a killed shard can name it (0.7.56).

    Runs in the process that executes the test (an xdist worker, never the controller). The
    file holds the node id, start time and watchdog deadline while the test runs.
    """

    base = str(item.config.getoption("--ci-current-test-file") or "").strip()
    if not base:
        yield
        return
    path = current_test_path(base, os.environ.get("PYTEST_XDIST_WORKER"))
    started = time.strftime("%Y-%m-%dT%H:%M:%S")
    marker = item.get_closest_marker("timeout")
    if marker is None:
        timeout = item.config.getoption("timeout") or 0
    else:
        timeout = marker.args[0] if marker.args else marker.kwargs.get("timeout", 0)
    deadline = time.monotonic() + max(
        float(item.config.getini("faulthandler_timeout") or 0), float(timeout or 0)
    )
    remainder = _qt_remainder(item) if item.nodeid.startswith("tests/ui/") else ""
    path.write_text(f"{item.nodeid}\t{started}\t{deadline}\n{remainder}", encoding="utf-8")
    try:
        yield
    finally:
        path.write_text("", encoding="utf-8")


@pytest.hookimpl(optionalhook=True)
def pytest_handlecrashitem(crashitem: str, report: Any, sched: Any) -> None:
    """Say how long the test had run when its xdist worker ended (0.8.64).

    pytest-timeout ends a worker whose test runs past ``--timeout`` (``os._exit``), and the
    stacks it prints never reach the run's output (a worker's error output is the controller's,
    captured while the workers start): xdist then reports only "worker 'gw5' crashed". Twice in
    the 0.8.64 unit lane that was its slowest test running past 180 s, not a crash. Runs in the
    controller, from the worker's record of its running test; it never changes the outcome.
    """

    try:
        worker = report.node
        base = str(worker.config.getoption("--ci-current-test-file") or "").strip()
        if not base:
            return
        record = current_test_path(base, worker.gateway.id).read_text(encoding="utf-8")
        nodeid, _, times = record.strip().partition("\t")
        started = times.partition("\t")[0]
        if nodeid != crashitem or not started:
            return
        ran = time.time() - time.mktime(time.strptime(started, "%Y-%m-%dT%H:%M:%S"))
        limit = float(worker.config.getoption("timeout", default=0) or 0)
    except (AttributeError, OSError, TypeError, ValueError):
        return  # a hint only: the report stays as xdist wrote it
    hint = f"; it had run for {ran:.0f} s"
    if limit and ran >= limit - 1:
        hint += (
            f", past this run's --timeout of {limit:.0f} s (unless the test sets its own): "
            "pytest-timeout ends a worker that way, and its stack dump does not reach this output"
        )
    report.longrepr = f"{report.longrepr}{hint}"


def not_run(
    collected: Sequence[str], reported: Collection[str], *, worker_ended: bool = False
) -> tuple[str, list[str]]:
    """The collected tests without any result, by file: a summary line ("" when every test
    reported and no worker ended) and the files none of whose tests reported.

    A shard's workers run with ``--max-worker-restart=0``: once one ends (killed for memory,
    or past ``--timeout``), xdist stops the run and the tests still queued never start. The
    0.9.2 Linux trial hid 27 automation files that way behind "8,197 passed".
    """

    total = Counter(nodeid.partition("::")[0] for nodeid in collected)
    ran = Counter(nodeid.partition("::")[0] for nodeid in collected if nodeid in reported)
    missing = sum(total.values()) - sum(ran.values())
    if not missing and not worker_ended:
        return "", []
    never = [path for path in total if not ran[path]]
    partly = sum(1 for path in total if 0 < ran[path] < total[path])
    summary = (
        f"{NOT_RUN_PREFIX}{len(never)} files, and {partly} more in part "
        f"({missing:,} of {sum(total.values()):,} collected tests have no result)"
    )
    return summary, never


class _NotRun:
    """In the process that reports (the xdist controller, or the only process)."""

    def __init__(self) -> None:
        self.collected: list[str] = []
        self.reported: set[str] = set()
        self.ended: list[str] = []
        self.replaced: set[str] = set()

    @pytest.hookimpl(optionalhook=True)
    def pytest_configure_node(self, node: Any) -> None:
        # xdist configures the initial workers before processing any worker exits.
        # After a crash it configures the replacement immediately after testnodedown.
        if self.ended:
            self.replaced.add(self.ended[-1])

    @pytest.hookimpl(optionalhook=True)
    def pytest_xdist_node_collection_finished(self, node: Any, ids: Sequence[str]) -> None:
        if not self.collected:
            self.collected = list(ids)

    def pytest_collection_finish(self, session: pytest.Session) -> None:
        if not self.collected:
            self.collected = [item.nodeid for item in session.items]

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        self.reported.add(report.nodeid)

    @pytest.hookimpl(optionalhook=True)
    def pytest_testnodedown(self, node: Any, error: object | None) -> None:
        if error is not None:
            self.ended.append(str(getattr(getattr(node, "gateway", None), "id", "a worker")))

    def pytest_terminal_summary(self, terminalreporter: Any) -> None:
        summary, never = not_run(self.collected, self.reported, worker_ended=bool(self.ended))
        if not summary:
            return
        if not self.collected:
            summary = f"{NOT_RUN_PREFIX}file count unknown because collection did not finish"
        for worker in self.ended:
            outcome = "was replaced" if worker in self.replaced else "was not replaced"
            summary += f"; worker {worker} ended and {outcome}"
        terminalreporter.write_sep("=", "tests that never ran")
        terminalreporter.write_line(summary)
        for path in never:
            terminalreporter.write_line(f"  not started: {path}")


def pytest_itemcollected(item: pytest.Item) -> None:
    """Fail before -m deselects a scale proof the dedicated process would miss."""
    if (
        not item.nodeid.startswith("tests/performance/")
        and item.get_closest_marker("performance") is not None
    ):
        raise pytest.UsageError(f"Move the performance test to tests/performance/: {item.nodeid}")


def pytest_configure(config: pytest.Config) -> None:
    if not hasattr(config, "workerinput"):
        config.pluginmanager.register(_NotRun(), "ci-shard-not-run")


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config: Any, items: list[Any]) -> None:
    """Keep this shard's share of the tests that will run.

    Last (0.7.78): ``-m`` and ``-k`` deselect first, so a test another lane runs never counts
    here. Before, the 213 s million-entry performance proof weighed in the serial lane and, once
    the stateful tests got faster, left stateful-1 with no test at all (pytest exit 5).
    """

    shard_index = config.getoption("--ci-shard-index")
    shard_count = config.getoption("--ci-shard-count")
    if shard_count < 1 or not 0 <= shard_index < shard_count:
        raise pytest.UsageError(
            f"invalid CI shard {shard_index + 1} of {shard_count}; index is zero-based"
        )
    if shard_count == 1:
        return
    durations_path = str(config.getoption("--ci-shard-durations") or "").strip()
    if durations_path:
        try:
            durations = load_durations(Path(durations_path))
        except (OSError, TypeError, ValueError) as exc:
            raise pytest.UsageError(f"invalid CI duration baseline: {exc}") from exc
        assignment = timing_balanced_shards([item.nodeid for item in items], shard_count, durations)
        selected = [item for item in items if assignment[item.nodeid] == shard_index]
        report = config.getoption("--ci-qt-partition", default="")
        if report:
            if len(assignment) != len(items):
                raise pytest.UsageError("Duplicate Qt case IDs")
            counts = Counter(assignment.values())
            payload = json.dumps(assignment, sort_keys=True).encode()
            Path(report).write_text(
                json.dumps(
                    {
                        "ci_assignment": hashlib.sha256(payload).hexdigest(),
                        "ci_partition": ",".join(str(counts[i]) for i in range(shard_count)),
                        "ci_shard_index": str(shard_index),
                    }
                ),
                encoding="utf-8",
            )
    else:
        selected = [item for item in items if shard_for(item.nodeid, shard_count) == shard_index]
    selected_nodeids = {item.nodeid for item in selected}
    deselected = [item for item in items if item.nodeid not in selected_nodeids]
    config.hook.pytest_deselected(items=deselected)
    items[:] = selected
