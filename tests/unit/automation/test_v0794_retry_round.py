"""0.7.94 (part A, P2): an automatic retry round inside the tranche.

After a NAS outage a 66-row retry tranche was built by hand (32 rows stayed standing refusals)
and two later tranches needed the same for about 154 rows. Now the finish
step plans the rows that failed or were refused for a transient reason once more
(``tranche_retry_round``), after a storage and Plex re-check; a file changed since its freeze is
still skipped.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0782_tranche_jobs import UNOFFERED, Library

from beatneat.automation.tranche_operations import TrancheOperations, _Context
from beatneat.db.tranche_repository import TrancheItemRow


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Library]:
    opened = Library(tmp_path, monkeypatch, "retry")
    try:
        yield opened
    finally:
        opened.close()


def _plan_leaves_out_once(library: Library, monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    """The first plan leaves ``path`` out (its item fails ``not_planned``), as a concurrent
    change or an outage can; later plans are normal."""

    original = library.service.preview_full_auto_batches
    calls = [0]

    def plan(paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        calls[0] += 1
        if calls[0] == 1:
            kept = [item for item in paths if Path(item) != path]
            if not kept:
                return {"batches": [], "confirmation_id": None}
            return original(kept, **kwargs)
        return original(paths, **kwargs)

    monkeypatch.setattr(library.service, "preview_full_auto_batches", plan)


def _by_index(document: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {int(item["index"]): item for item in document["items"]}


def test_a_transient_failure_is_retried_and_written(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    library.service.update_settings({"tranche_pilot_size": 0})
    _plan_leaves_out_once(library, monkeypatch, library.paths[0])

    result = library.run(library.items())

    assert result["status"] == "completed", result
    item = _by_index(result)[0]
    assert item["state"] == "written" and item["outcome"] == "applied"
    assert item["detail"]["retry_round"] == {"class": "not_planned", "previous": "not_planned"}
    retry = result["receipt"]["retry_round"]
    assert retry["retried"] == 1 and retry["written"] == 1 and retry["still_failed"] == []
    assert retry["classes"] == {"not_planned": 1}


def test_off_leaves_the_failure_for_a_retry_tranche(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    library.service.update_settings({"tranche_pilot_size": 0, "tranche_retry_round": "off"})
    _plan_leaves_out_once(library, monkeypatch, library.paths[0])

    result = library.run(library.items())

    assert _by_index(result)[0]["outcome"] == "not_planned"
    assert result["receipt"]["retry_round"] is None


def test_a_non_transient_failure_is_not_retried(library: Library) -> None:
    library.service.update_settings({"tranche_pilot_size": 0})
    items = library.items()
    items[1] = {
        "path": str(library.paths[1]),
        "decision": "candidate",
        "release_id": UNOFFERED,
        "note": "A release research never offered.",
    }

    result = library.run(items)

    assert _by_index(result)[1]["outcome"] == "decision_not_recorded"
    assert result["receipt"]["retry_round"] is None


def test_a_stale_source_is_still_skipped(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    library.service.update_settings({"tranche_pilot_size": 0})
    _plan_leaves_out_once(library, monkeypatch, library.paths[0])
    original = TrancheOperations._step_plex

    def change_then_check(self: TrancheOperations, context: _Context) -> dict[str, Any]:
        # Another program changed the file the plan left out, after its freeze.
        with library.paths[0].open("ab") as handle:
            handle.write(b"\x00" * 16)
        return original(self, context)

    monkeypatch.setattr(TrancheOperations, "_step_plex", change_then_check)

    result = library.run(library.items())

    item = _by_index(result)[0]
    assert item["state"] == "skipped" and item["outcome"] == "source_changed_since_review"
    retry = result["receipt"]["retry_round"]
    assert retry["retried"] == 0 and retry["skipped_stale"] == [0]


def _row(**fields: Any) -> TrancheItemRow:
    values: dict[str, Any] = {
        "tranche_id": "a" * 32,
        "index": 0,
        "path": "M:\\a.mp3",
        "current_path": "M:\\a.mp3",
        "inventory_record_id": 1,
        "decision": "candidate",
        "pilot": False,
        "batch": 1,
        "state": "failed",
        "outcome": "failed",
        "verification": None,
        "unwritten_check": None,
        "frozen_sha256": None,
        "decision_document": {},
        "detail": {},
        "updated_at": "2026-11-01T00:00:00+00:00",
    }
    values.update(fields)
    return TrancheItemRow(**values)


def test_the_retry_classes(library: Library) -> None:
    operations = TrancheOperations(library.service)
    context = _Context(
        tranche_id="a" * 32,
        settings={},
        continue_after_gate=False,
        stop_after_pilot=False,
        progress=None,
        is_cancelled=None,
        outages=[{"at": "2026-10-31T17:30:00+00:00", "waited_seconds": 120.0}],
    )

    def why(**fields: Any) -> str | None:
        return operations._retryable(context, _row(**fields))

    assert why(outcome="not_planned") == "not_planned"
    assert why(outcome="batch_preview_failed") == "batch_preview_failed"
    assert why(outcome="batch_changed") == "batch_changed"
    assert (
        why(detail={"error": "[WinError 1231] The network location cannot be reached"})
        == "transient_failure"
    )
    assert why(detail={"error": "The tag writer refused this file."}) is None
    assert why(outcome="decision_not_recorded", detail={"error": "record: refused"}) is None
    assert why(state="skipped", outcome="source_changed_since_review") is None
    assert why(outcome="not_planned", detail={"retry_round": {"class": "x"}}) is None
    refused = {"state": "not_written", "outcome": "standing_refusal"}
    # A refusal code alone is no outage (a damaged file is refused the same way).
    assert why(**refused, detail={"refusal": "source_recovery_required"}) is None
    assert (
        why(
            **refused,
            detail={
                "refusal": "source_recovery_required",
                "refusal_detail": {"message": "[WinError 64] The network name is no longer"},
            },
        )
        == "standing_refusal_outage"
    )
    assert (
        why(
            **refused,
            detail={
                "refusal": "write_refused",
                "refusal_detail": {"last_seen": "2026-10-31T17:33:00+00:00"},
            },
        )
        == "standing_refusal_outage"
    )
    assert (
        why(
            **refused,
            detail={
                "refusal": "write_refused",
                "refusal_detail": {
                    "message": "a frame the writer cannot keep",
                    "last_seen": "2026-10-30T09:00:00+00:00",
                },
            },
        )
        is None
    )
