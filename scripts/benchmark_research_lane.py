r"""Measure the research lane beside writes with a synthetic provider (0.7.78, roadmap item 16).

A library-wide run researched (50.2 h) and wrote (37.7 h) its 29 groups one after the other:
the batch driver researched group N+1 only after group N had been written. The roadmap's upper bound
for overlapping them is "up to 30 of 88 h (34%)". This benchmark measures what the 0.7.78 lanes
(``automation/lanes.py``) and runs (``automation/runs.py``) actually give, on a real
``AutomationService`` with a real database, the writer lease and its guard as a server holds
them, the real run manager and the real process-wide provider rate limiter:

* research: ``library.deep_research`` runs through the real six-lane dispatch; each track's
  processor makes ``--requests`` provider requests through one shared limiter at MusicBrainz's
  rate (1/s in production time), each with ``--latency`` seconds of network time, and stores each
  answer in the provider cache (one short write transaction each, as research does);
* writes: ``library.full_auto.execute`` runs a Full Auto stand-in with 0.7.68's measured shape
  per track: preparation (1.2 s, one provider request through the same limiter), apply (3.1 s, of
  which ``--apply-transaction`` seconds inside a write transaction with three journal-like rows)
  and Plex (4.9 s of waiting, no database).

Times are production seconds divided by ``--scale`` (default 25: one production minute is 2.4
s). Three schedules over the same ``--groups`` x ``--tracks``:

* ``sequential``: research a group, then write it, then the next (the batch driver's order);
* ``pipelined``: research group N+1 as a run beside the write run of group N (setting on);
* ``pipelined_setting_off``: the same driver with ``research_lane_concurrent`` off (the research
  run waits queued for the write: the lanes take turns).

    uv run python scripts/benchmark_research_lane.py --output research-lane.json

The work folder is created new under the system temporary folder (or ``--work-root``) and
removed afterwards unless ``--keep``. No media, provider or network is touched.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

# Production seconds per track (0.7.68: measured on a production library's batches).
PRODUCTION = {
    "requests_per_research_track": 12,  # 11.6 MusicBrainz cache misses per deep track
    "provider_latency_seconds": 0.25,
    "write_preparation_seconds": 1.2,
    "write_apply_seconds": 3.1,
    "write_plex_seconds": 4.9,
    "write_apply_transaction_seconds": 0.25,
    # Provider requests a written track's preparation makes (Full Auto researches a track whose
    # retry is due and discovers its cover): 1 is pessimistic for tracks researched just before.
    "provider_requests_per_written_track": 1,
}
# The roadmap's figures (its concurrency estimate for the library-wide run above).
ROADMAP = {"research_hours": 50.2, "write_hours": 37.7, "upper_bound_saving_hours": 30.0}
_LIMITER = "musicbrainz-benchmark"


class _Research:
    """A Deep Research stand-in: provider requests through the shared limiter, cached answers."""

    def __init__(self, session_factory: Any, config: dict[str, Any], limiter: Any) -> None:
        from beatneat.application.provider_runtime import TransactionalProviderCache

        self._cache = TransactionalProviderCache(session_factory)
        self._config = config
        self._limiter = limiter

    def identify(self, path: Path, *, is_cancelled: Any = None) -> Any:
        from beatneat.application.identification_service import IdentificationOutcome

        scale = float(self._config["scale"])
        for request in range(int(self._config["requests"])):
            self._limiter.acquire()
            time.sleep(float(self._config["latency"]) / scale)
            self._cache.upsert(
                provider="benchmark-research",
                key=f"{path.name}:{request}",
                payload={"request": request},
            )
        return IdentificationOutcome(
            disposition="review_required", candidate_count=1, run_id="benchmark", summary="ok"
        )


class _WriteGate:
    """Orders a pipelined group's runs (0.7.83): the write run starts, the next group's research
    run is submitted beside it, and only then does the write proceed.

    Without it a write run of a few tenths of a second could finish before the research run was
    submitted, so with ``research_lane_concurrent`` off nothing ever queued and
    ``research_queued_seconds`` came back empty (a flaky test). The wait is the driver's own
    submit call, so the measured schedules are unchanged.
    """

    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()

    def arm(self) -> None:
        self.started.clear()
        self.release.clear()

    def open(self) -> None:
        self.release.set()

    def enter(self) -> None:
        self.started.set()
        if not self.release.wait(timeout=120.0):
            raise TimeoutError("the benchmark driver never released the write run")


def _fake_full_auto(
    service: Any, config: dict[str, Any], limiter: Any, gate: _WriteGate
) -> Callable[..., dict[str, Any]]:
    from beatneat.application.provider_runtime import TransactionalProviderCache
    from beatneat.db.repositories import ProviderCacheRepository

    cache = TransactionalProviderCache(service.session_factory)
    scale = float(config["scale"])

    def execute_full_auto(
        paths: list[Path],
        *,
        confirmation_id: str,
        is_cancelled: Callable[[], bool] | None = None,
        event_callback: Callable[[dict[str, Any]], None] | None = None,
        progress: Callable[..., None] | None = None,
        **_options: Any,
    ) -> dict[str, Any]:
        items = []
        gate.enter()
        for index, path in enumerate(paths):
            if is_cancelled is not None and is_cancelled():
                return {"items": items, "cancelled": True, "stop_reason": "requested"}
            if event_callback is not None:
                event_callback({"event": "track_started", "path": str(path), "completed": index})
            # Preparation: provider requests through the shared limiter, cached.
            for request in range(int(config["write_requests"])):
                limiter.acquire()
                cache.upsert(
                    provider="benchmark-write", key=f"{path.name}:prep:{request}", payload={}
                )
            time.sleep(float(config["write_preparation"]) / scale)
            # Apply: three journal-like rows in one write transaction, then the file I/O.
            with service.session_factory.begin() as session:
                repository = ProviderCacheRepository(session)
                for step in range(3):
                    repository.upsert(
                        provider="benchmark-write",
                        key=f"{path.name}:journal:{step}",
                        payload={"step": step},
                    )
                time.sleep(float(config["apply_transaction"]) / scale)
            remaining = float(config["write_apply"]) - float(config["apply_transaction"])
            time.sleep(max(0.0, remaining) / scale)
            # Plex: waiting for the server, no database.
            time.sleep(float(config["write_plex"]) / scale)
            item = {"path": str(path), "outcome": "written", "metadata_operation_id": "bench"}
            items.append(item)
            if event_callback is not None:
                event_callback({"event": "track_completed", **item, "completed": index + 1})
        return {"items": items, "cancelled": False, "operation_id": confirmation_id}

    return execute_full_auto


def _paths(base: Path, group: int, tracks: int, kind: str) -> list[str]:
    return [str(base / f"{kind}-g{group:02d}-t{track:03d}.mp3") for track in range(tracks)]


def _seed_inventory(service: Any, paths: Sequence[str]) -> None:
    from beatneat.db.models import InventoryRecordModel
    from beatneat.db.repositories import normalize_path

    now = datetime.now(UTC)
    with service.session_factory.begin() as session:
        for index, path in enumerate(paths):
            session.add(
                InventoryRecordModel(
                    path=path,
                    normalized_path=normalize_path(Path(path)),
                    filename=Path(path).name,
                    size_bytes=1,
                    modified_time_ns=1,
                    status="ok",
                    discovered_at=now,
                    title=f"Song {index}",
                    artist=f"Artist {index}",
                )
            )


def _wait(service: Any, run_id: str, timeout: float = 3_600.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        document: dict[str, Any] = service.get_operation_run(run_id, items_limit=0, wait_seconds=2)
        if document["status"] in {"completed", "failed", "cancelled", "interrupted", "paused"}:
            return document
        if time.monotonic() > deadline:
            raise TimeoutError(f"run {run_id} did not finish")


def _run_interval(document: dict[str, Any]) -> tuple[datetime, datetime]:
    started = datetime.fromisoformat(str(document["started_at"]))
    finished = datetime.fromisoformat(str(document["finished_at"]))
    return started, finished


def _seconds(document: dict[str, Any]) -> float:
    started, finished = _run_interval(document)
    return round((finished - started).total_seconds(), 3)


def _submit(service: Any, operation: str, paths: list[str]) -> dict[str, Any]:
    arguments: dict[str, Any] = {"paths": paths}
    if operation == "library.full_auto.execute":
        arguments["confirmation_id"] = "benchmark"
    result: dict[str, Any] = service.submit_operation_run(operation, arguments, transport="bench")
    return result


def _schedule(
    service: Any,
    research: list[list[str]],
    writes: list[list[str]],
    *,
    pipelined: bool,
    gate: _WriteGate,
) -> dict[str, Any]:
    """Run one schedule; returns its wall time and every run's own duration."""

    overlap_seconds = 0.0
    research_times: list[float] = []
    write_times: list[float] = []
    queued_seconds: list[float] = []
    started = time.monotonic()
    if not pipelined:
        for group in range(len(research)):
            research_times.append(
                _seconds(
                    _wait(
                        service,
                        _submit(service, "library.deep_research", research[group])["run_id"],
                    )
                )
            )
            gate.arm()
            gate.open()
            write_times.append(
                _seconds(
                    _wait(
                        service,
                        _submit(service, "library.full_auto.execute", writes[group])["run_id"],
                    )
                )
            )
    else:
        research_times.append(
            _seconds(
                _wait(service, _submit(service, "library.deep_research", research[0])["run_id"])
            )
        )
        for group in range(len(writes)):
            gate.arm()
            write_run = _submit(service, "library.full_auto.execute", writes[group])
            # The write runs before the next research is submitted beside it (see _WriteGate).
            if not gate.started.wait(timeout=120.0):
                raise TimeoutError("the write run never started")
            research_run = (
                _submit(service, "library.deep_research", research[group + 1])
                if group + 1 < len(research)
                else None
            )
            gate.open()
            write_done = _wait(service, write_run["run_id"])
            write_times.append(_seconds(write_done))
            if research_run is not None:
                done = _wait(service, research_run["run_id"])
                research_times.append(_seconds(done))
                write_started, write_finished = _run_interval(write_done)
                research_started, research_finished = _run_interval(done)
                overlap_started = max(write_started, research_started)
                overlap_finished = min(write_finished, research_finished)
                overlap_seconds += max(0.0, (overlap_finished - overlap_started).total_seconds())
                if research_run["status"] == "queued":
                    queued_seconds.append(
                        round(
                            (
                                research_started
                                - datetime.fromisoformat(str(research_run["submitted_at"]))
                            ).total_seconds(),
                            3,
                        )
                    )
    wall = round(time.monotonic() - started, 3)
    return {
        "wall_seconds": wall,
        "research_run_seconds": research_times,
        "write_run_seconds": write_times,
        "research_queued_seconds": queued_seconds,
        "lanes_overlap_seconds": round(overlap_seconds, 3),
    }


def _ideal_pipelined(research: Sequence[float], writes: Sequence[float]) -> float:
    """The pipelined wall time with no contention, from the sequential runs' own durations."""

    total = research[0]
    for group, write in enumerate(writes):
        following = research[group + 1] if group + 1 < len(research) else 0.0
        total += max(write, following)
    return total


def run(
    *,
    groups: int = 6,
    tracks: int = 24,
    scale: float = 25.0,
    requests: int = PRODUCTION["requests_per_research_track"],
    latency: float = PRODUCTION["provider_latency_seconds"],
    write_preparation: float = PRODUCTION["write_preparation_seconds"],
    write_apply: float = PRODUCTION["write_apply_seconds"],
    write_plex: float = PRODUCTION["write_plex_seconds"],
    apply_transaction: float = PRODUCTION["write_apply_transaction_seconds"],
    write_requests: int = PRODUCTION["provider_requests_per_written_track"],
    work_root: Path | None = None,
    keep: bool = False,
) -> dict[str, Any]:
    """Measure the three schedules (see the module) and return the report."""

    import beatneat.automation.service as automation_module
    from beatneat import cli
    from beatneat.application.provider_runtime import _shared_rate_limiter
    from beatneat.automation.service import AutomationService
    from beatneat.config import AppPaths

    config = {
        "groups": groups,
        "tracks": tracks,
        "scale": scale,
        "requests": requests,
        "latency": latency,
        "write_preparation": write_preparation,
        "write_apply": write_apply,
        "write_plex": write_plex,
        "apply_transaction": apply_transaction,
        "write_requests": write_requests,
        "musicbrainz_requests_per_second_production": 1.0,
    }
    root = Path(tempfile.mkdtemp(prefix="mp3-cleaner-research-lane-", dir=work_root))
    limiter = _shared_rate_limiter(_LIMITER, 1.0 * scale)
    original_factory = automation_module.create_deep_research_service
    automation_module.create_deep_research_service = (  # type: ignore[assignment]
        lambda session_factory, _settings: _Research(session_factory, config, limiter)
    )
    service = AutomationService.open(AppPaths.from_base(root / "app"))
    lease = None
    try:
        lease = cli._start_writer_lease(service, "automation API server", "research-lane benchmark")
        assert service.writer_readiness is not None and service.writer_readiness.wait_for_recovery(
            60
        )
        service.operation_runs.serve()
        gate = _WriteGate()
        service.execute_full_auto = _fake_full_auto(service, config, limiter, gate)  # type: ignore[method-assign]
        media = root / "media"
        results: dict[str, Any] = {}
        for name, pipelined, concurrent in (
            ("sequential", False, True),
            ("pipelined", True, True),
            ("pipelined_setting_off", True, False),
        ):
            service.update_settings({"research_lane_concurrent": concurrent})
            research = [_paths(media / name, group, tracks, "r") for group in range(groups)]
            writes = [_paths(media / name, group, tracks, "w") for group in range(groups)]
            _seed_inventory(service, [path for group in research for path in group])
            results[name] = _schedule(service, research, writes, pipelined=pipelined, gate=gate)
        failed = service.list_operation_runs(status="failed")["total"]
    finally:
        automation_module.create_deep_research_service = original_factory  # type: ignore[assignment]
        if lease is not None:
            lease.stop()
        service.close()
        if not keep:
            shutil.rmtree(root, ignore_errors=True)
    sequential = results["sequential"]
    pipelined_result = results["pipelined"]
    ideal = _ideal_pipelined(sequential["research_run_seconds"], sequential["write_run_seconds"])
    saved = sequential["wall_seconds"] - pipelined_result["wall_seconds"]
    ideal_saved = sequential["wall_seconds"] - ideal
    efficiency = 0.0 if ideal_saved <= 0 else saved / ideal_saved

    def mean(values: Sequence[float]) -> float:
        return sum(values) / len(values) if values else 0.0

    report = {
        "config": config,
        "schedules": results,
        "failed_runs": failed,
        "saving": {
            "seconds": round(saved, 3),
            "percent": round(100.0 * saved / sequential["wall_seconds"], 1),
            "ideal_pipelined_seconds": round(ideal, 3),
            "ideal_percent": round(100.0 * ideal_saved / sequential["wall_seconds"], 1),
            "overlap_efficiency": round(efficiency, 3),
            "setting_off_percent": round(
                100.0
                * (sequential["wall_seconds"] - results["pipelined_setting_off"]["wall_seconds"])
                / sequential["wall_seconds"],
                1,
            ),
        },
        "lane_slowdown": {
            "research": round(
                mean(pipelined_result["research_run_seconds"][1:])
                / max(1e-9, mean(sequential["research_run_seconds"][1:])),
                3,
            ),
            "write": round(
                mean(pipelined_result["write_run_seconds"])
                / max(1e-9, mean(sequential["write_run_seconds"])),
                3,
            ),
        },
        "production_projection": {
            **ROADMAP,
            "projected_saving_hours": round(ROADMAP["upper_bound_saving_hours"] * efficiency, 1),
            "projected_percent_of_88_hours": round(
                100.0
                * ROADMAP["upper_bound_saving_hours"]
                * efficiency
                / (ROADMAP["research_hours"] + ROADMAP["write_hours"]),
                1,
            ),
        },
    }
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("--groups", type=int, default=6)
    parser.add_argument("--tracks", type=int, default=24, help="tracks per group and lane")
    parser.add_argument("--scale", type=float, default=25.0, help="production seconds per second")
    parser.add_argument("--requests", type=int, default=PRODUCTION["requests_per_research_track"])
    parser.add_argument("--latency", type=float, default=PRODUCTION["provider_latency_seconds"])
    parser.add_argument(
        "--apply-transaction",
        type=float,
        default=PRODUCTION["write_apply_transaction_seconds"],
        help="production seconds of each apply's write transaction",
    )
    parser.add_argument(
        "--write-requests",
        type=int,
        default=PRODUCTION["provider_requests_per_written_track"],
        help="provider requests of each written track's preparation (shared limiter)",
    )
    parser.add_argument("--work-root", type=Path, default=None)
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)
    report = run(
        groups=args.groups,
        tracks=args.tracks,
        scale=args.scale,
        requests=args.requests,
        latency=args.latency,
        apply_transaction=args.apply_transaction,
        write_requests=args.write_requests,
        work_root=args.work_root,
        keep=args.keep,
    )
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.output is not None:
        args.output.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if report["failed_runs"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
