"""0.7.94 (part A, P1): a pilot gate that does not fail on cover-fetch attention.

All 7 pilot gates of a series of tranches failed, none on a wrong tag write (9 reviewed covers
not applied for a provider error with their retry queued, 6 false "not embedded" flags, 1 walk
race). Each failed gate cost a manual check and a second rest tranche. Now only real write
failures count (``tranche_gate_counts``), a stopped job continues in place
(``operations.runs.resume`` with ``continue_after_gate``) and a clean pilot may go on by itself
(``tranche_pilot_auto_continue``).
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0782_tranche_jobs import UNOFFERED, Library

from beatneat.automation.runs import self_paused
from beatneat.automation.tranche_operations import TrancheOperations, gate_problem_class
from beatneat.db.tranche_repository import TrancheItemRow


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Library]:
    opened = Library(tmp_path, monkeypatch, "gate")
    try:
        yield opened
    finally:
        opened.close()


def _item(**fields: Any) -> TrancheItemRow:
    values: dict[str, Any] = {
        "tranche_id": "a" * 32,
        "index": 0,
        "path": "M:\\a.mp3",
        "current_path": "M:\\a.mp3",
        "inventory_record_id": 1,
        "decision": "candidate",
        "pilot": True,
        "batch": 1,
        "state": "written",
        "outcome": "applied",
        "verification": "failed",
        "unwritten_check": None,
        "frozen_sha256": None,
        "decision_document": {},
        "detail": {},
        "updated_at": "2026-11-01T00:00:00+00:00",
    }
    values.update(fields)
    return TrancheItemRow(**values)


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"verification": "passed"}, None),
        ({"verification": "already_as_decided"}, None),
        ({"detail": {"verification_problems": ["reviewed_cover_retry_pending"]}}, "attention"),
        (
            {"detail": {"verification_problems": ["reviewed_cover_not_applied: provider_error"]}},
            "attention",
        ),
        (
            {
                "detail": {
                    "verification_problems": [
                        "reviewed_cover_not_applied: reviewed_choice_unavailable"
                    ]
                }
            },
            "attention",
        ),
        ({"detail": {"verification_problems": ["album_change_deferred"]}}, "attention"),
        (
            {
                "detail": {
                    "verification_problems": ["reviewed_cover_not_applied: release_preserved"]
                }
            },
            "write_failure",
        ),
        (
            {
                "detail": {
                    "verification_problems": ["read_back_album: the file has 'A', the decision 'B'"]
                }
            },
            "write_failure",
        ),
        ({"detail": {"verification_problems": ["reviewed_cover_not_embedded"]}}, "write_failure"),
        (
            {
                "detail": {
                    "verification_problems": [
                        "reviewed_cover_retry_pending",
                        "read_back_title: the file has 'x', the decision 'y'",
                    ]
                }
            },
            "write_failure",
        ),
        (
            {
                "detail": {
                    "verification_problems": [
                        "read_back_failed: OSError: [WinError 1231] The network location cannot "
                        "be reached"
                    ]
                }
            },
            "transient",
        ),
        (
            {"state": "skipped", "outcome": "source_changed_since_review", "verification": None},
            "attention",
        ),
        ({"state": "skipped", "outcome": "source_missing", "verification": None}, "write_failure"),
        (
            {"state": "failed", "outcome": "failed", "detail": {"error": "record: refused"}},
            "write_failure",
        ),
        (
            {
                "state": "failed",
                "outcome": "failed",
                "detail": {
                    "error": "[WinError 64] The specified network name is no longer available"
                },
            },
            "transient",
        ),
    ],
)
def test_each_pilot_problem_has_its_class(fields: dict[str, Any], expected: str | None) -> None:
    kind, _problems = gate_problem_class(_item(**fields))
    assert kind == expected


def _attention_on_the_pilot(library: Library) -> None:
    """The pilot's reviewed cover could not be fetched: its tags are written and verified, a
    cover-only retry is queued (the 9 provider errors of those tranches)."""

    original = TrancheOperations._verify

    def verify(self: TrancheOperations, item: Any) -> list[str]:
        problems = original(self, item)
        return [*problems, "reviewed_cover_not_applied: provider_error"] if item.pilot else problems

    library.monkeypatch.setattr(TrancheOperations, "_verify", verify)


def test_an_attention_only_pilot_passes_the_gate(library: Library) -> None:
    library.service.update_settings({"tranche_pilot_size": 1})
    _attention_on_the_pilot(library)

    result = library.run(library.items())

    assert result["status"] == "completed", result["steps"]["gate"]
    gate = result["steps"]["gate"]["summary"]
    assert gate["result"] == "passed" and gate["failure_count"] == 0
    assert gate["counts"] == "write_failures"
    assert gate["problem_classes"] == {"write_failure": 0, "attention": 1, "transient": 0}
    assert gate["attention"][0]["problems"][-1] == "reviewed_cover_not_applied: provider_error"


def test_all_problems_counts_attention_as_before(library: Library) -> None:
    library.service.update_settings(
        {"tranche_pilot_size": 1, "tranche_gate_counts": "all_problems"}
    )
    _attention_on_the_pilot(library)

    stopped = library.run(library.items())

    assert stopped["status"] == "gate_failed"
    assert stopped["steps"]["gate"]["summary"]["failure_count"] == 1
    assert stopped["settings"]["gate_counts"] == "all_problems"  # bound into the job


def _failing_pilot(library: Library) -> list[dict[str, Any]]:
    items = library.items()
    # The reviewer named a release research does not offer: the decision cannot be recorded.
    items[1] = {
        "path": str(library.paths[1]),
        "decision": "candidate",
        "release_id": UNOFFERED,
        "note": "A release research never offered.",
        "pilot": True,
    }
    return items


def test_a_write_failure_still_fails_the_gate(library: Library) -> None:
    stopped = library.run(_failing_pilot(library))
    assert stopped["status"] == "gate_failed"
    gate = stopped["steps"]["gate"]["summary"]
    assert gate["failure_count"] == 1 and gate["problem_classes"]["write_failure"] == 1
    assert stopped["paused"] is True  # an operation run is stored paused
    assert self_paused(stopped) == "gate_failed"


def test_a_run_stopped_at_its_gate_continues_in_place(library: Library) -> None:
    items = _failing_pilot(library)
    preview = library.service.preview_tranche(items, name="gate-run")
    run = library.service.invoke(
        "operations.runs.submit",
        {
            "operation": "library.tranche.execute",
            "arguments": {
                "items": items,
                "confirmation_id": preview["confirmation_id"],
                "name": "gate-run",
            },
        },
    )
    assert run["status"] == "paused" and run["stop_reason"] == "gate_failed", run
    tranche_id = run["result"]["tranche_id"]

    with pytest.raises(ValueError, match="explicitly accept the pilot result"):
        library.service.invoke("operations.runs.resume", {"run_id": run["run_id"]})
    previews: list[Any] = []
    original = library.service.preview_tranche
    library.monkeypatch.setattr(
        library.service,
        "preview_tranche",
        lambda *args, **kwargs: previews.append(args) or original(*args, **kwargs),
    )

    resumed = library.service.invoke(
        "operations.runs.resume",
        {"run_id": run["run_id"], "arguments": {"continue_after_gate": True}},
    )

    assert resumed["status"] == "completed", resumed
    assert resumed["result"]["tranche_id"] == tranche_id  # the same job, no second tranche
    assert resumed["result"]["steps"]["gate"]["summary"]["result"] == "overridden"
    assert previews == []  # no second preview: the confirmation bound the document


def test_when_clean_goes_on_after_a_clean_pilot(library: Library) -> None:
    library.service.update_settings(
        {"tranche_pilot_size": 1, "tranche_pilot_auto_continue": "when_clean"}
    )
    result = library.run(library.items(), stop_after_pilot=True)
    assert result["status"] == "completed", result["steps"]["gate"]
    assert result["steps"]["gate"]["summary"]["auto_continued"] is True


def test_when_clean_still_pauses_a_pilot_with_attention(library: Library) -> None:
    library.service.update_settings(
        {"tranche_pilot_size": 1, "tranche_pilot_auto_continue": "when_clean"}
    )
    _attention_on_the_pilot(library)
    paused = library.run(library.items(), stop_after_pilot=True)
    assert paused["status"] == "paused" and paused["stop_reason"] == "pilot_review"
    assert self_paused(paused) == "pilot_review"


def test_never_keeps_the_visual_check(library: Library) -> None:
    library.service.update_settings({"tranche_pilot_size": 1})
    paused = library.run(library.items(), stop_after_pilot=True)
    assert paused["status"] == "paused" and paused["stop_reason"] == "pilot_review"
    assert "auto_continued" not in paused["steps"]["gate"]["summary"]
