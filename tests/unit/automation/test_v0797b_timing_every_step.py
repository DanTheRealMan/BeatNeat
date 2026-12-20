"""0.7.97 part B, P3-9 of the analysis's pass 3: F9 timing for every step, each
batch's Plex sub-phases kept, provider waits as their own phase, preview downloads counted."""

from __future__ import annotations

import time
from typing import Any

from beatneat.application import phase_timing
from beatneat.automation.batched_operations import (
    BATCH_DETAIL_KEYS,
    batch_timing_document,
    run_timing_document,
)
from beatneat.automation.tranche_operations import (
    STEPS,
    _ensure_step_timing,
    _merge_step_batches,
    receipt_timing,
)
from beatneat.providers import http


def test_provider_waits_are_a_phase_of_the_batch_not_its_decision() -> None:
    assert "provider_wait" in phase_timing.PHASES
    assert "preview_downloads" in phase_timing.COUNTERS
    with phase_timing.timing_scope() as timing, phase_timing.phase("decision"):
        with http._queued_for_provider_slot(None):
            time.sleep(0.05)
        phase_timing.count("preview_downloads", 3)
    snapshot = timing.snapshot()
    assert snapshot["provider_wait_seconds"] >= 0.04
    assert snapshot["decision_seconds"] < snapshot["provider_wait_seconds"]
    assert snapshot["preview_downloads"] == 3
    # Outside a batch nothing is measured (and nothing fails).
    with http._queued_for_provider_slot(None):
        pass


def _batch(plex_tail: float, settle: float, provider: float) -> dict[str, Any]:
    return {
        "timing": {
            "total_seconds": plex_tail + 10,
            "plex_tail_seconds": plex_tail,
            "plex_settle_wait_seconds": settle,
            "plex_scan_wait_seconds": 2.0,
            "provider_wait_seconds": provider,
            "provider_wait_all_callers_seconds": provider + 1,
            "preview_downloads": 4,
        }
    }


def test_each_batch_keeps_its_plex_sub_phases() -> None:
    first = batch_timing_document(_batch(30.0, 20.0, 1.5), track_count=10)
    second = batch_timing_document(_batch(90.0, 45.0, 0.0), track_count=12)
    assert first["provider_wait_all_callers_seconds"] == 2.5
    document = run_timing_document([first, second])
    assert document is not None
    assert document["plex_tail_seconds"] == 120.0  # the sum, as before
    batches = document["batches"]
    assert [entry["batch"] for entry in batches] == [1, 2]
    assert batches[1]["plex_tail_seconds"] == 90.0
    assert batches[1]["plex_settle_wait_seconds"] == 45.0
    assert batches[0]["provider_wait_seconds"] == 1.5
    assert set(batches[0]) <= {"batch", *BATCH_DETAIL_KEYS}
    assert "batches" not in document["per_track"]


def test_every_tranche_step_is_timed_and_the_receipt_keeps_the_batches() -> None:
    steps: dict[str, Any] = {}
    for step in STEPS:
        state: dict[str, Any] = {"status": "completed", "elapsed_seconds": 1.0}
        if step == "freeze":
            state["timing"] = {"hash_seconds": 0.4, "hash_count": 3}
        if step == "write":
            _merge_step_batches(state, [{"batch": 1, "plex_tail_seconds": 30.0}])
            _merge_step_batches(state, [{"batch": 2, "plex_tail_seconds": 90.0}])
        _ensure_step_timing(state, 0.75)
        _ensure_step_timing(state, 0.25)  # a resumed step sums its runs
        steps[step] = state

    receipt = receipt_timing(steps, written_count=4)

    for step in STEPS:
        if step == "receipt":
            continue
        assert receipt["steps"][step]["step_seconds"] == 1.0, step
    assert receipt["steps"]["freeze"]["hash_count"] == 3
    assert [entry["plex_tail_seconds"] for entry in receipt["steps"]["write"]["batches"]] == [
        30.0,
        90.0,
    ]
    assert "batches" not in receipt["writes"]
