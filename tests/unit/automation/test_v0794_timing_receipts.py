"""0.7.94 (part A, F9): timing in every Full Auto batch, planned run and tranche receipt."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0782_tranche_jobs import Library

from beatneat.application import phase_timing
from beatneat.automation.batched_operations import run_timing_document
from beatneat.automation.tranche_operations import receipt_timing


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Library]:
    opened = Library(tmp_path, monkeypatch, "timing")
    try:
        yield opened
    finally:
        opened.close()


PHASE_FIELDS = {f"{name}_seconds" for name in phase_timing.PHASES} | {
    "recovery_walks",
    "recovery_walk_waits",
    "transactions",
    "artwork_fetches",
    "sqlite_seconds",
}


def test_a_full_auto_batch_reports_each_phase(library: Library) -> None:
    service = library.service
    batches: list[dict[str, Any]] = []
    original = service.execute_full_auto

    def keep(paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        result = original(paths, **kwargs)
        batches.append(result)
        return result

    library.monkeypatch.setattr(service, "execute_full_auto", keep)
    plan = service.preview_full_auto_batches(library.paths[:2])
    result = service.execute_full_auto_batches(
        plan["batches"], confirmation_id=plan["confirmation_id"]
    )

    assert batches, result
    timing = batches[0]["timing"]
    assert set(timing) >= PHASE_FIELDS, sorted(PHASE_FIELDS - set(timing))
    assert timing["sqlite_busy_wait_seconds"] is None  # not measurable with sqlite3
    assert timing["preview_seconds"] > 0  # the confirmation preview ran
    assert timing["decision_seconds"] > 0
    assert timing["sqlite_statements"] > 0
    # The batch's phases on its own thread never exceed its wall time.
    exclusive = sum(timing[f"{name}_seconds"] for name in phase_timing.PHASES)
    assert exclusive <= timing["total_seconds"] + 1.0
    # The planned run keeps each batch's timing and their sums.
    run = result["timing"]
    assert run["batch_count"] == len(result["batches"])
    assert run["track_count"] == 2
    assert run["decision_seconds"] == pytest.approx(
        sum(batch["timing"]["decision_seconds"] for batch in result["batches"]), abs=0.01
    )
    assert run["per_track"]["decision_seconds"] == pytest.approx(
        run["decision_seconds"] / 2, abs=0.01
    )


def test_the_run_timing_sums_its_batches() -> None:
    timings = [
        {
            "total_seconds": 10.0,
            "recovery_wait_seconds": 4.0,
            "recovery_walks": 1,
            "track_count": 2,
        },
        {"total_seconds": 6.0, "recovery_wait_seconds": 0.5, "recovery_walks": 0, "track_count": 2},
    ]
    document = run_timing_document(timings)
    assert document is not None
    assert document["batch_count"] == 2
    assert document["total_seconds"] == 16.0
    assert document["recovery_wait_seconds"] == 4.5
    assert document["recovery_walks"] == 1
    assert document["per_track"] == {"total_seconds": 4.0, "recovery_wait_seconds": 1.125}
    assert run_timing_document([]) is None


def test_a_tranche_receipt_has_timing_per_step_and_per_written_track(library: Library) -> None:
    library.service.update_settings({"tranche_pilot_size": 1})

    result = library.run(library.items())

    assert result["status"] == "completed", result
    steps = result["steps"]
    for step in ("pilot_write", "write"):
        timing = steps[step].get("timing")
        if timing is None:
            continue
        assert timing["plan_count"] >= 1 and timing["plan_seconds"] >= 0
    receipt = result["receipt"]["timing"]
    # 0.7.96 part C adds the whole job per written track (the plex step apart).
    assert set(receipt) == {
        "steps",
        "writes",
        "written_count",
        "per_written_track",
        "per_written_track_all_steps",
    }
    assert receipt["steps"]["freeze"]["elapsed_seconds"] >= 0
    pilot = receipt["steps"]["pilot_write"]
    assert pilot["plan_seconds"] >= 0 and pilot["batch_count"] >= 1
    assert "decision_seconds" in pilot and "recovery_wait_seconds" in pilot
    writes = receipt["writes"]
    assert writes["decision_seconds"] == pytest.approx(
        sum(
            receipt["steps"][step].get("decision_seconds", 0.0)
            for step in ("pilot_write", "write", "finish")
            if step in receipt["steps"]
        ),
        abs=0.01,
    )
    if receipt["written_count"]:
        assert receipt["per_written_track"]["decision_seconds"] == pytest.approx(
            writes["decision_seconds"] / receipt["written_count"], abs=0.01
        )


def test_receipt_timing_sums_the_write_steps() -> None:
    steps = {
        "freeze": {"elapsed_seconds": 2.0},
        "pilot_write": {"elapsed_seconds": 30.0, "timing": {"plan_seconds": 5.0, "track_count": 2}},
        "write": {
            "elapsed_seconds": 90.0,
            "timing": {"plan_seconds": 10.0, "track_count": 6, "per_track": {"x": 1}},
        },
        "receipt": {"elapsed_seconds": 1.0},
    }
    document = receipt_timing(steps, written_count=8)
    assert document["steps"]["freeze"] == {"elapsed_seconds": 2.0}
    assert "receipt" not in document["steps"]
    assert document["writes"] == {"elapsed_seconds": 120.0, "plan_seconds": 15.0, "track_count": 8}
    assert document["per_written_track"] == {"elapsed_seconds": 15.0, "plan_seconds": 1.875}
