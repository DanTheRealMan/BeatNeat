"""A research run beside a real media write in one server process (0.7.78).

The synthetic UAT sandbox, the writer lease and startup recovery as a server takes them, and
two lanes at once: research runs (``library.deep_research`` with a fake processor that queues
on a shared provider rate limiter and writes provider-cache rows in short transactions, as
research does) beside a real, reviewed ``review.apply.execute`` (a verified file transaction with
its journal and receipt), slowed so the lanes overlap. Both lanes' receipts stay intact, every
evidence row is written, nothing is refused as busy, and a research run on the file being
written waits until the write has finished.
"""

from __future__ import annotations

import shutil
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text

import beatneat.automation.service as automation_module
from beatneat import cli
from beatneat.application.identification_service import IdentificationOutcome
from beatneat.application.provider_runtime import (
    TransactionalProviderCache,
    _shared_rate_limiter,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.id3_reader import inspect_mp3
from beatneat.automation.service import AutomationService

REQUESTS_PER_TRACK = 6


class _Research:
    """Deep Research stand-in: provider requests through a shared limiter, cached evidence."""

    def __init__(self, session_factory: Any, written: list[str]) -> None:
        self._cache = TransactionalProviderCache(session_factory)
        self._limiter = _shared_rate_limiter("v0778-lane-test", 200.0)
        self._written = written

    def identify(self, path: Path, *, is_cancelled: Any = None) -> IdentificationOutcome:
        for request in range(REQUESTS_PER_TRACK):
            self._limiter.acquire()
            time.sleep(0.01)  # the provider's latency
            key = f"{path.name}:{request}"
            self._cache.upsert(provider="v0778-lane-test", key=key, payload={"request": request})
            self._written.append(key)
        return IdentificationOutcome(
            disposition="review_required", candidate_count=1, run_id="fake", summary="ok"
        )


def _until(condition: Any, timeout: float = 30.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return bool(condition())


def test_research_runs_beside_a_real_apply_and_both_receipts_stay_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-research-lane")
    copies = []
    for index in range(4):
        copy = seeded.media_directory / f"Research Copy {index}.mp3"
        shutil.copyfile(seeded.source_path, copy)
        copies.append(copy)
    service = AutomationService.open(seeded.app_paths)
    lease = None
    try:
        service.scan(selected_files=copies)
        service.approve(seeded.source_path, seeded.candidate_id)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        lease = cli._start_writer_lease(service, "automation API server", "lane test")
        assert service.writer_readiness is not None
        assert service.writer_readiness.wait_for_recovery(30)
        service.operation_runs.serve()
        written: list[str] = []
        monkeypatch.setattr(
            automation_module,
            "create_deep_research_service",
            lambda session_factory, _settings: _Research(session_factory, written),
        )
        apply_started = threading.Event()
        release_apply = threading.Event()
        original_apply = service.execute_review_apply

        def slow_apply(*args: Any, **kwargs: Any) -> dict[str, Any]:
            apply_started.set()
            assert release_apply.wait(30)  # the write lane is busy for a while
            return original_apply(*args, **kwargs)

        monkeypatch.setattr(service, "execute_review_apply", slow_apply)

        write = service.submit_operation_run(
            "review.apply.execute",
            {
                "path": str(seeded.source_path),
                "candidate_id": seeded.candidate_id,
                "confirmation_id": str(preview["confirmation_id"]),
            },
            transport="http",
        )
        assert write["status"] == "running" and write["lane"] == "write"
        assert apply_started.wait(10)
        # Disjoint research starts at once beside the write ...
        research = service.submit_operation_run(
            "library.deep_research", {"paths": [str(path) for path in copies]}, transport="http"
        )
        # ... research of the file being written waits for it.
        same_file = service.submit_operation_run(
            "library.deep_research", {"paths": [str(seeded.source_path)]}, transport="http"
        )
        assert research["status"] == "running"
        assert same_file["status"] == "queued"
        assert same_file["progress"]["waiting_for"]["error"] == "lane_conflict"
        lanes = service.system_activity()["lanes"]
        assert lanes["concurrent_now"] is True
        assert research["run_id"] in lanes["research"]["runs"]
        assert write["run_id"] in lanes["write"]["runs"]
        assert _until(
            lambda: service.get_operation_run(research["run_id"])["status"] == "completed"
        )
        assert service.get_operation_run(same_file["run_id"])["status"] == "queued"
        release_apply.set()
        assert _until(lambda: service.get_operation_run(write["run_id"])["status"] == "completed")
        assert _until(
            lambda: service.get_operation_run(same_file["run_id"])["status"] == "completed"
        )

        applied = service.get_operation_run(write["run_id"])
        receipt = applied["result"]
        operation_id = str(receipt["operation_id"])
        assert inspect_mp3(seeded.source_path).metadata.title == "Synthetic Verified Title"
        with service.engine.connect() as connection:
            events = connection.execute(
                text(
                    "SELECT event_type FROM file_transaction_events WHERE operation_id = :o "
                    "ORDER BY sequence"
                ),
                {"o": operation_id},
            ).scalars()
            event_types = list(events)
            cached = connection.execute(
                text(
                    "SELECT count(*) FROM provider_cache_entries WHERE provider = 'v0778-lane-test'"
                )
            ).scalar_one()
        assert event_types[-1] == "COMMITTED"
        assert cached == len(written) == REQUESTS_PER_TRACK * (len(copies) + 1)
        researched = service.get_operation_run(research["run_id"])
        assert [item["state"] for item in researched["items"]] == ["completed"] * len(copies)
        waited = service.get_operation_run(same_file["run_id"])
        assert waited["started_at"] >= applied["finished_at"]
        assert not service.list_operation_runs(status="failed")["total"]
        # Undo still finds the receipt the run kept.
        undo = service.undo_review_apply(operation_id)
        assert undo["parent_receipt"]["operation_id"] == operation_id
    finally:
        if lease is not None:
            lease.stop()
        service.close()
