"""Measure Review in a browser on a large synthetic sandbox (0.8.62, T0913; developer tool).

The design's gates on the reference machine: the first 50 rows within 2 s p95 cold and 500 ms
p95 warm, pages, filters and details within 400 ms p95, a decision showing its outcome within
500 ms p95, and 50 ms p95 event-loop delay under load. This tool measures them over real HTTP
requests to the real listener, app and service, on a **copy** of a sandbox made by
``scripts/seed_scale_sandbox.py`` (never the sandbox itself, never production):

    uv run python -I scripts/browser_review_scale.py SANDBOX_ROOT --copy COPY_ROOT
        [--trials 20] [--cold 5] [--json OUT.json]

``SANDBOX_ROOT`` and ``COPY_ROOT`` must be ``mp3-cleaner-uat-*`` folders under the test
sandbox parent. The copy holds the database only (the media stay where the sandbox put them and
are only read). The report lists every timing's p50, p95, p99 and maximum, the index build
time, the event-loop delay idle and under load (concurrent decisions and Python work on other
threads), peak memory, the row and candidate counts and the first page's query plan.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import ctypes
import http.client
import json
import os
import platform
import sqlite3
import statistics
import sys
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

ALLOWED_PARENT = Path(r"C:\Temp\mp3-cleaner-test-temp")
PREFIX = "mp3-cleaner-uat-"
DATABASE = Path("DanTheRealMan") / "MP3 Cleaner" / "v0" / "data" / "inventory.sqlite3"


def _guard(root: Path) -> Path:
    resolved = root.resolve()
    if not resolved.name.startswith(PREFIX) or ALLOWED_PARENT.resolve() not in resolved.parents:
        raise SystemExit(f"{root}: use an {PREFIX}* folder under {ALLOWED_PARENT}")
    return resolved


def _copy_database(sandbox: Path, copy: Path) -> Path:
    from beatneat.db.engine import register_sqlite_validation_functions

    source = sandbox / DATABASE
    target = copy / DATABASE
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        return target
    with (
        contextlib.closing(sqlite3.connect(f"{source.as_uri()}?mode=ro", uri=True)) as read,
        contextlib.closing(sqlite3.connect(target)) as write,
    ):
        register_sqlite_validation_functions(read)
        register_sqlite_validation_functions(write)
        read.backup(write, pages=65_536)
    return target


_STARTED = time.perf_counter()


def _say(text: str) -> None:
    print(f"[{time.perf_counter() - _STARTED:7.1f} s] {text}", file=sys.stderr, flush=True)


def _percentiles(values: list[float]) -> dict[str, float]:
    if not values:
        return {}
    ordered = sorted(values)

    def at(share: float) -> float:
        return ordered[min(len(ordered) - 1, max(0, round(share * (len(ordered) - 1))))]

    return {
        "n": len(ordered),
        "p50_ms": round(at(0.50) * 1000, 1),
        "p95_ms": round(at(0.95) * 1000, 1),
        "p99_ms": round(at(0.99) * 1000, 1),
        "max_ms": round(ordered[-1] * 1000, 1),
        "mean_ms": round(statistics.fmean(ordered) * 1000, 1),
    }


def _peak_memory_mb() -> float | None:
    if sys.platform != "win32":
        import resource

        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)

    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_ulong),
            ("PageFaultCount", ctypes.c_ulong),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    counters = Counters()
    counters.cb = ctypes.sizeof(Counters)
    handle = ctypes.windll.kernel32.GetCurrentProcess()
    if not ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
        return None
    return round(counters.PeakWorkingSetSize / 1024 / 1024, 1)


class Busy(Exception):
    """The server answered 503 busy (it could not get a worker or a read in time)."""


class Client:
    """A signed-in browser stand-in: the exact Host, Origin, cookie and proof."""

    last_timing = ""

    def __init__(self, port: int) -> None:
        self.port = port
        self.host = f"127.0.0.1:{port}"
        self.origin = f"http://{self.host}"
        self.cookie = ""
        self.proof = ""

    def request(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=900)
        headers = {"Host": self.host, "Accept": "application/json"}
        if self.cookie:
            headers["Cookie"] = f"mp3c_review={self.cookie}"
        if self.proof:
            headers["X-Review-Proof"] = self.proof
        data = None
        if method == "POST":
            data = json.dumps(body or {}).encode()
            headers.update(
                {
                    "Origin": self.origin,
                    "Sec-Fetch-Site": "same-origin",
                    "Content-Type": "application/json",
                    "Content-Length": str(len(data)),
                }
            )
        try:
            connection.request(method, path, body=data, headers=headers)
            response = connection.getresponse()
            raw = response.read()
            for name, value in response.getheaders():
                if name.lower() == "set-cookie" and value.startswith("mp3c_review="):
                    self.cookie = value.split(";", 1)[0].split("=", 1)[1]
            self.last_timing = response.getheader("server-timing") or ""
            if response.status == 503:
                raise Busy(self.last_timing)
            if response.status != 200:
                raise RuntimeError(f"{method} {path}: HTTP {response.status} {raw[:200]!r}")
            content = response.getheader("content-type") or ""
            return json.loads(raw) if content.startswith("application/json") else raw
        finally:
            connection.close()

    def timed(
        self, method: str, path: str, body: dict[str, Any] | None = None
    ) -> tuple[float, Any]:
        started = time.perf_counter()
        result = self.request(method, path, body)
        seconds = time.perf_counter() - started
        if seconds > 1:
            _say(f"slow {method} {path[:80]}: {seconds:.1f} s [{self.last_timing}]")
        return seconds, result


class LoopLag:
    """Event-loop delay of the Review server's loop: how late a 20 ms sleep wakes."""

    def __init__(self) -> None:
        self.samples: list[float] = []
        self.recording = False
        self.stop = False

    async def run(self) -> None:
        while not self.stop:
            started = time.perf_counter()
            await asyncio.sleep(0.02)
            if self.recording:
                self.samples.append(max(0.0, time.perf_counter() - started - 0.02))

    def take(self) -> list[float]:
        samples, self.samples = self.samples, []
        return samples


def _serve(runtime: Any, bound: Any, lag: LoopLag) -> tuple[threading.Thread, Any]:
    from beatneat.automation.browser_review.app import create_browser_review_app
    from beatneat.automation.browser_review.listener import review_server

    server = review_server(create_browser_review_app(runtime), bound)

    async def main() -> None:
        monitor = asyncio.create_task(lag.run())
        try:
            await server.serve(sockets=list(bound.sockets))
        finally:
            lag.stop = True
            monitor.cancel()

    thread = threading.Thread(target=lambda: asyncio.run(main()), daemon=True)
    thread.start()
    return thread, server


def _sign_in(runtime: Any, client: Client) -> None:
    import re

    page = client.request("GET", "/review")
    nonce = re.search(rb'name="mp3c-bootstrap" content="([^"]+)"', page)
    assert nonce is not None
    code = runtime.launch("ipv4")["url"].split("#launch=", 1)[1]
    client.proof = client.request(
        "POST", "/review/session/exchange", {"code": code, "nonce": nonce.group(1).decode()}
    )["proof"]


def _query(state: str = "decide", **extra: str) -> str:
    return "/review/api/queue?" + urlencode({"state": state, **extra})


def _plan(service: Any) -> list[str]:
    from beatneat.db.review_repository import _build_queue_statement

    statement = _build_queue_statement(
        limit=51,
        offset=0,
        normalized_path=None,
        damaged_only=False,
        undecided_only=False,
        state="decide",
        after=None,
    )
    with service.session_factory() as session:
        compiled = statement.compile(
            dialect=session.bind.dialect, compile_kwargs={"literal_binds": True}
        )
        rows = session.connection().exec_driver_sql(f"EXPLAIN QUERY PLAN {compiled}").fetchall()
    return [str(row[-1]) for row in rows]


def _counts(database: Path) -> dict[str, int]:
    with contextlib.closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as db:
        return {
            table: int(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0])
            for table in ("inventory_records", "identification_candidates", "review_decisions")
        }


def _open(copy: Path) -> tuple[Any, Any, Any]:
    from beatneat.automation.browser_review.app import BrowserReviewRuntime
    from beatneat.automation.browser_review.listener import bind_review_listener
    from beatneat.automation.browser_review.sessions import authentication_generation
    from beatneat.automation.service import AutomationService
    from beatneat.config import AppPaths

    service = AutomationService.open(AppPaths.from_base(copy))
    service.update_settings({"browser_review_mode": "decisions"})
    bound = bind_review_listener(0, ipv6=False)
    runtime = BrowserReviewRuntime(
        service, generation=authentication_generation("scale-harness"), bound=bound
    )
    return service, runtime, bound


def _measure(copy: Path, trials: int, cold: int) -> dict[str, Any]:
    report: dict[str, Any] = {}
    # Cold: a fresh service, runtime and listener per trial, before any index. "warmed": the
    # server's start-up warming (the genre spellings and the default state's walk, about two
    # seconds) has run, as it has by the time a browser asks after a start; "unwarmed": the
    # page is asked for at once, and reads bounded prefixes of the walk.
    for warmed in (True, False):
        cold_samples: list[float] = []
        warm_seconds: list[float] = []
        for _trial in range(cold):
            service, runtime, bound = _open(copy)
            lag = LoopLag()
            thread, server = _serve(runtime, bound, lag)
            client = Client(bound.addresses[0].port)
            _wait_ready(client)
            _sign_in(runtime, client)
            if warmed:
                started = time.perf_counter()
                runtime.model.warm()
                warm_seconds.append(time.perf_counter() - started)
            seconds, page = client.timed("GET", _query())
            assert len(page["rows"]) == 50, len(page["rows"])
            cold_samples.append(seconds)
            server.should_exit = True
            thread.join(timeout=30)
            service.close()
        name = "first_page_cold" if warmed else "first_page_cold_unwarmed"
        _say(name)
        report[name] = _percentiles(cold_samples)
        if warmed:
            report["start_up_warming"] = _percentiles(warm_seconds)

    service, runtime, bound = _open(copy)
    lag = LoopLag()
    thread, server = _serve(runtime, bound, lag)
    client = Client(bound.addresses[0].port)
    _wait_ready(client)
    _sign_in(runtime, client)
    report["query_plan_first_page"] = _plan(service)
    # As the server does when Review starts listening (the index is built below).
    runtime.model.warm()
    runtime.warm_decisions()
    warm = [client.timed("GET", _query())[0] for _ in range(trials)]
    _say("first_page_warm")
    report["first_page_warm"] = _percentiles(warm)
    # Next and deep pages along the keyset (20 pages of 50).
    cursor_times: list[float] = []
    page = client.request("GET", _query())
    seen = {row["ref"] for row in page["rows"]}
    for _page in range(20):
        if not page["cursor"]:
            break
        seconds, page = client.timed("GET", _query(cursor=page["cursor"]))
        cursor_times.append(seconds)
        refs = {row["ref"] for row in page["rows"]}
        assert not refs & seen, "a row was repeated across pages"
        seen |= refs
    _say("next_pages")
    report["next_pages"] = _percentiles(cursor_times)
    # The index of the whole queue (filters, search, orders), built as the server would,
    # while the first page keeps being asked for: the event loop's delay during the build.
    lag.take()
    lag.recording = True
    building = threading.Thread(target=runtime.model.build_now, daemon=True)
    started = time.perf_counter()
    building.start()
    during: list[float] = []
    while building.is_alive():
        during.append(client.timed("GET", _query())[0])
    _say("index_build_seconds")
    report["index_build_seconds"] = round(time.perf_counter() - started, 1)
    report["event_loop_during_index_build"] = _percentiles(lag.take())
    report["first_page_during_index_build"] = _percentiles(during)
    lag.recording = False
    index = runtime.model.current_index()
    assert index is not None
    report["index_rows"] = index.rows
    filters = [
        {"state": "decide", "facets": "issue:low"},
        {"state": "decide", "facets": "change:album,change:title"},
        {"state": "all", "facets": "evidence:fingerprint,issue:damaged"},
        {"state": "decide", "facets": "queue:strong"},
        {"state": "all", "q": "synthetic"},
        {"state": "all", "q": "zz-no-such-words-qq"},
        {"state": "decide", "sort": "artist"},
        {"state": "all", "sort": "title", "desc": "1"},
        {"state": "decide", "facets": "change:album", "sort": "album"},
    ]
    filter_times: list[float] = []
    count_times: list[float] = []
    for _round in range(max(2, trials // len(filters))):
        for params in filters:
            seconds, _page = client.timed("GET", _query(**params))
            filter_times.append(seconds)
            seconds, counts = client.timed("GET", "/review/api/counts?" + urlencode(params))
            count_times.append(seconds)
            assert counts.get("loading") is False
    _say("filters_and_orders")
    report["filters_and_orders"] = _percentiles(filter_times)
    report["counts"] = _percentiles(count_times)
    # Details: the Proposal and Why of rows on the first page.
    rows = client.request("GET", _query())["rows"]
    detail_times: list[float] = []
    why_times: list[float] = []
    for row in rows[: max(10, trials)]:
        detail_times.append(client.timed("GET", f"/review/api/rows/{row['ref']}")[0])
        why_times.append(client.timed("GET", f"/review/api/rows/{row['ref']}/why")[0])
    _say("details")
    report["details"] = _percentiles(detail_times)
    report["why"] = _percentiles(why_times)
    # Decisions: Approve and Undo decision round trips, each showing its persisted outcome.
    decision_times: list[float] = []
    for row in rows[: max(5, trials // 2)]:
        detail = client.request("GET", f"/review/api/rows/{row['ref']}")
        if not detail.get("decidable"):
            continue
        seconds, result = client.timed(
            "POST",
            "/review/api/decide",
            {"ref": row["ref"], "action": "approve", "precondition": detail["precondition"]},
        )
        decision_times.append(seconds)
        assert result["result"] == "approved"
        undo = client.request("GET", f"/review/api/rows/{row['ref']}")
        seconds, result = client.timed(
            "POST",
            "/review/api/decide",
            {"ref": row["ref"], "action": "undo", "precondition": undo["precondition"]},
        )
        decision_times.append(seconds)
    _say("decisions")
    report["decisions"] = _percentiles(decision_times)
    # Event-loop delay idle, then under load: decisions and Python work on other threads.
    lag.recording = True
    time.sleep(3)
    _say("event_loop_idle")
    report["event_loop_idle"] = _percentiles(lag.take())
    report.update(_load(service, runtime, client, lag, rows, filters, LOAD_SECONDS))
    lag.recording = False
    report["peak_memory_mb"] = _peak_memory_mb()
    server.should_exit = True
    thread.join(timeout=30)
    service.close()
    return report


LOAD_SECONDS = 20.0


def _load(
    service: Any,
    runtime: Any,
    client: Client,
    lag: LoopLag,
    rows: list[dict[str, Any]],
    filters: list[dict[str, str]],
    seconds: float,
) -> dict[str, Any]:
    """Requests while two threads spin Python and a third approves and withdraws decisions."""

    stop = threading.Event()
    loaded: list[float] = []
    busy: list[float] = []

    def busy_python() -> None:
        while not stop.is_set():
            sum(value * value for value in range(20_000))

    def writer() -> None:
        while not stop.is_set():
            for row in rows[:10]:
                if stop.is_set():
                    return
                with contextlib.suppress(Exception):
                    item = runtime.model.item(runtime.refs.row_id(row["ref"]))
                    if item is not None:
                        service.approve(Path(item.path), item.top_candidate_id)
                        service.unapprove(Path(item.path))

    load = [threading.Thread(target=busy_python, daemon=True) for _ in range(2)]
    load.append(threading.Thread(target=writer, daemon=True))
    lag.take()
    lag.recording = True
    for worker in load:
        worker.start()
    deadline = time.perf_counter() + seconds
    while time.perf_counter() < deadline:
        for path in [_query(**params) for params in filters[:4]] + [_query()]:
            started = time.perf_counter()
            try:
                client.request("GET", path)
                loaded.append(time.perf_counter() - started)
            except Busy:
                busy.append(time.perf_counter() - started)
            _say(
                f"load {path[17:70]}: {time.perf_counter() - started:.2f} s [{client.last_timing}]"
            )
    stop.set()
    for worker in load:
        worker.join(timeout=30)
    _say("event_loop_under_load")
    return {
        "event_loop_under_load": _percentiles(lag.take()),
        "requests_under_load": _percentiles(loaded),
        "busy_answers_under_load": _percentiles(busy),
    }


def _load_only(copy: Path) -> dict[str, Any]:
    """The load phase alone, after warming and the index (for finding slow requests)."""

    service, runtime, bound = _open(copy)
    lag = LoopLag()
    thread, server = _serve(runtime, bound, lag)
    client = Client(bound.addresses[0].port)
    _wait_ready(client)
    _sign_in(runtime, client)
    runtime.model.warm()
    runtime.warm_decisions()
    if not os.environ.get("BROWSER_REVIEW_LOAD_NO_INDEX"):
        runtime.model.build_now()
    rows = client.request("GET", _query())["rows"]
    filters = [
        {"state": "decide", "facets": "issue:low"},
        {"state": "decide", "facets": "change:album,change:title"},
        {"state": "all", "facets": "evidence:fingerprint,issue:damaged"},
        {"state": "decide", "facets": "queue:strong"},
    ]
    report = _load(service, runtime, client, lag, rows, filters, LOAD_SECONDS)
    report["reads_in_workers"] = bool(runtime.model._offload)
    report["switch_interval_ms"] = round(sys.getswitchinterval() * 1000, 3)
    server.should_exit = True
    thread.join(timeout=30)
    service.close()
    return report


def _wait_ready(client: Client) -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            client.request("GET", "/review")
            return
        except (OSError, RuntimeError):
            time.sleep(0.05)
    raise RuntimeError("the Review listener did not answer")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("sandbox", type=Path)
    parser.add_argument("--copy", type=Path, required=True)
    parser.add_argument("--trials", type=int, default=20)
    parser.add_argument("--cold", type=int, default=5)
    parser.add_argument("--load-only", action="store_true", help="only the load phase")
    parser.add_argument("--json", type=Path, default=None, dest="output")
    args = parser.parse_args(argv)
    from beatneat.application.interpreter_lock import answer_while_working

    # As the automation API server does: requests are answered while Python works.
    answer_while_working()
    sandbox = _guard(args.sandbox)
    copy = _guard(args.copy)
    if copy == sandbox:
        raise SystemExit("--copy must be another folder than the sandbox")
    database = _copy_database(sandbox, copy)
    started = time.perf_counter()
    report: dict[str, Any] = {
        "machine": {
            "platform": platform.platform(),
            "processor": platform.processor(),
            "cpus": os.cpu_count(),
            "python": platform.python_version(),
        },
        "sandbox": str(sandbox),
        "rows": _counts(database),
    }
    from beatneat import __version__

    report["package_version"] = __version__
    report.update(_load_only(copy) if args.load_only else _measure(copy, args.trials, args.cold))
    report["seconds"] = round(time.perf_counter() - started, 1)
    text = json.dumps(report, indent=2, sort_keys=True)
    print(text)
    if args.output is not None:
        args.output.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
