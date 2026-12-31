"""0.8.13 part X: ``library.identification.repair.preview`` / ``.execute``.

Records a write reset before the fix read ``not_started``. The repair derives their state from
durable evidence (the latest identifying Review decision, the newest completed research run, a
reviewer decision that closed research) bound to the file's current audio, reports what it
cannot classify, binds the changes into a confirmation id, and on execute changes only rows still
in the planned state (database only, journaled in Activity, idempotent). Synthetic files only;
the old reset is reproduced by setting the state back to ``not_started`` as it did.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from sqlalchemy import select, update
from tests.integration.test_v08x_identification_state import (
    _FINGERPRINT,
    _OTHER_AUDIO,
    _apply,
    _library,
    _record,
    _research,
)

from beatneat.application.identification_repair import (
    Classification,
    Evidence,
    IdentificationRepairError,
    IdentificationRepairService,
    RecordFacts,
    classify,
)
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.db.engine import SessionFactory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import InventoryRecordModel, WorkflowActivityEventModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.pipeline import IdentificationState

_T = datetime(2026, 11, 1, tzinfo=UTC)


def _old_reset(factory: SessionFactory, path: Path) -> None:
    """What every write did before the fix: the identification state back to not_started, and
    the research no longer the song's own."""

    with factory.begin() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.path == str(path))
            .values(
                identification_state="not_started",
                identified_at=None,
                current_identification_run_id=None,
                candidate_count=0,
            )
        )


def _fingerprint(factory: SessionFactory, path: Path, payload: str = _FINGERPRINT) -> None:
    with factory.begin() as session:
        claimed = InventoryRepository(session).mark_fingerprint_running(path)
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=claimed.id,
            fingerprint_payload=payload,
            duration_seconds=180.0,
            generated_at=datetime.now(UTC),
            expected_size_bytes=claimed.size_bytes,
            expected_modified_time_ns=claimed.modified_time_ns,
        )


def _written(tmp_path: Path, *, fingerprint: str | None = _FINGERPRINT) -> tuple[Any, Path]:
    """An approved, applied file whose state the old code reset (then fingerprinted)."""

    factory, source = _library(tmp_path)
    candidate_id = _research(factory, source, 1)
    with factory.begin() as session:
        IdentificationReviewRepository(session).approve_candidate(source, candidate_id)
    target = _apply(factory, tmp_path, source, candidate_id)
    _old_reset(factory, target)
    if fingerprint is not None:
        _fingerprint(factory, target, fingerprint)
    else:
        with factory.begin() as session:
            session.execute(
                update(InventoryRecordModel)
                .where(InventoryRecordModel.path == str(target))
                .values(fingerprint_state="not_started", current_fingerprint_id=None)
            )
    return factory, target


# -- the classification ---------------------------------------------------------------------


def _facts(**overrides: Any) -> RecordFacts:
    values: dict[str, Any] = {
        "record_id": 1,
        "path": "song.mp3",
        "fingerprint_state": "ready",
        "current_fingerprint_id": 7,
        "current_fingerprint_algorithm": "chromaprint",
        "current_fingerprint_digest": "d" * 64,
    }
    values.update(overrides)
    return RecordFacts(**values)


def _run(outcome: str, *, fingerprint_id: int = 7, count: int = 1, minute: int = 0) -> Evidence:
    return Evidence(
        kind="run",
        at=_T.replace(minute=minute),
        outcome=outcome,
        fingerprint_id=fingerprint_id,
        fingerprint_algorithm="chromaprint",
        candidate_count=count,
        reviewer_values=outcome == "manual_values",
    )


def _reason(facts: RecordFacts, *evidence: Evidence) -> tuple[str, str | None]:
    result: Classification = classify(facts, evidence)
    return result.reason, result.state


def test_the_newest_bound_evidence_decides() -> None:
    approved = Evidence(
        kind="decision",
        at=_T.replace(minute=5),
        outcome="approved:full_auto",
        fingerprint_id=7,
        fingerprint_algorithm="chromaprint",
    )
    kept = Evidence(
        kind="decision",
        at=_T.replace(minute=5),
        outcome="kept_unresolved",
        fingerprint_id=7,
        fingerprint_algorithm="chromaprint",
    )
    values = Evidence(
        kind="decision",
        at=_T.replace(minute=5),
        outcome="approved:manual",
        fingerprint_id=3,
        fingerprint_algorithm="manual",
        reviewer_values=True,
    )
    closure = Evidence(
        kind="closure",
        at=_T.replace(minute=9),
        outcome="written",
        fingerprint_algorithm="chromaprint",
        fingerprint_digest="d" * 64,
    )

    assert _reason(_facts()) == ("no_evidence", None)
    assert _reason(_facts(), _run("review_required")) == ("research_one_candidate", "identified")
    assert _reason(_facts(), _run("review_required", count=3)) == (
        "research_several_candidates",
        "ambiguous",
    )
    assert _reason(_facts(), _run("unresolved", count=0)) == ("research_no_candidate", "unresolved")
    assert _reason(_facts(), _run("current_metadata")) == ("research_matched_tags", "identified")
    assert _reason(_facts(), _run("manual_values")) == ("research_reviewer_values", "identified")
    assert _reason(_facts(), _run("review_required", count=3), approved) == (
        "approved_full_auto",
        "identified",
    )
    assert _reason(_facts(), approved, _run("unresolved", count=0, minute=9)) == (
        "research_no_candidate",
        "unresolved",
    )
    assert _reason(_facts(), kept) == ("kept_unresolved", "unresolved")
    assert _reason(
        _facts(fingerprint_state="not_started", current_fingerprint_id=None), values
    ) == (
        "reviewer_values",
        "identified",
    )
    assert _reason(_facts(), approved, closure) == ("reviewer_decision_written", "identified")
    # Bound to the current audio, or reported.
    assert _reason(_facts(current_fingerprint_id=8), approved) == ("audio_changed", None)
    assert _reason(
        _facts(fingerprint_state="not_started", current_fingerprint_id=None), approved
    ) == ("not_fingerprinted", None)
    legacy = Evidence(kind="decision", at=_T, outcome="approved:manual")
    assert _reason(_facts(), legacy) == ("audio_unverified", None)
    assert _reason(_facts(current_fingerprint_digest="e" * 64), closure) == ("audio_changed", None)


# -- preview and execute --------------------------------------------------------------------


def test_preview_then_execute_repairs_a_written_file_once_and_journals_it(
    tmp_path: Path,
) -> None:
    factory, target = _written(tmp_path)
    service = IdentificationRepairService(factory)

    preview = service.preview()
    executed = service.execute(confirmation_id=preview["confirmation_id"])
    record = _record(factory, target)
    again = service.preview()
    with pytest.raises(IdentificationRepairError, match="preview again"):
        service.execute(confirmation_id=preview["confirmation_id"])
    with factory() as session:
        journal = session.scalars(
            select(WorkflowActivityEventModel).where(
                WorkflowActivityEventModel.operation_id == executed["operation_id"]
            )
        ).all()

    assert preview["examined"] == 1 and preview["changes"] == 1
    assert preview["by_reason"] == {"approved_manual": 1}
    assert preview["by_state"] == {"identified": 1, "ambiguous": 0, "unresolved": 0}
    assert preview["items"][0]["path"] == str(target)
    assert preview["items"][0]["to"] == "identified" and preview["media_changed"] is False
    assert executed["changed"] == 1 and executed["media_changed"] is False
    assert record.identification_state is IdentificationState.IDENTIFIED
    assert record.identified_at is not None
    assert again["changes"] == 0 and again["examined"] == 0
    assert [(row.operation_kind, row.event_type) for row in journal] == [
        ("research", "STARTED"),
        ("research", "COMPLETED"),
    ]
    assert "set 1 track(s)" in journal[1].message


def test_it_reports_what_it_cannot_classify_and_changes_nothing_there(tmp_path: Path) -> None:
    unfingerprinted_factory, unfingerprinted = _written(tmp_path / "a", fingerprint=None)
    changed_factory, changed = _written(tmp_path / "b", fingerprint=_OTHER_AUDIO)
    never_factory, never = _library(tmp_path / "c")

    reports = {
        name: IdentificationRepairService(factory).preview()
        for name, factory in (
            ("unfingerprinted", unfingerprinted_factory),
            ("changed", changed_factory),
            ("never", never_factory),
        )
    }

    assert reports["unfingerprinted"]["unclassified_by_reason"] == {"not_fingerprinted": 1}
    assert reports["changed"]["unclassified_by_reason"] == {"audio_changed": 1}
    assert reports["never"]["unclassified_by_reason"] == {"no_evidence": 1}
    assert all(report["changes"] == 0 for report in reports.values())
    assert reports["never"]["unclassified_items"][0]["path"] == str(never)
    for factory, path in (
        (unfingerprinted_factory, unfingerprinted),
        (changed_factory, changed),
        (never_factory, never),
    ):
        assert _record(factory, path).identification_state is IdentificationState.NOT_STARTED


def test_research_outcomes_and_a_keep_are_derived(tmp_path: Path) -> None:
    ambiguous_factory, ambiguous = _library(tmp_path / "a")
    _research(ambiguous_factory, ambiguous, 1, 2)
    _old_reset(ambiguous_factory, ambiguous)
    with ambiguous_factory.begin() as session:  # the old reset also cleared the Review row
        session.execute(
            update(InventoryRecordModel).values(
                current_identification_run_id=None, candidate_count=0, review_state="not_ready"
            )
        )
    kept_factory, kept = _library(tmp_path / "b")
    candidate_id = _research(kept_factory, kept, 1, 2)
    with kept_factory.begin() as session:
        IdentificationReviewRepository(session).keep_unresolved(
            kept, candidate_id, reason="Verified by the reviewer."
        )
        session.execute(
            update(InventoryRecordModel).values(
                identification_state="not_started",
                current_identification_run_id=None,
                candidate_count=0,
            )
        )

    ambiguous_preview = IdentificationRepairService(ambiguous_factory).preview()
    kept_preview = IdentificationRepairService(kept_factory).preview()

    assert ambiguous_preview["by_reason"] == {"research_several_candidates": 1}
    assert ambiguous_preview["by_state"]["ambiguous"] == 1
    assert kept_preview["by_reason"] == {"kept_unresolved": 1}
    IdentificationRepairService(kept_factory).execute(
        confirmation_id=kept_preview["confirmation_id"]
    )
    assert _record(kept_factory, kept).identification_state is IdentificationState.UNRESOLVED


def test_reasons_and_paths_narrow_the_repair_and_a_change_since_refuses(tmp_path: Path) -> None:
    factory, target = _written(tmp_path)
    service = IdentificationRepairService(factory)

    excluded = service.preview(reasons=["research_one_candidate"])
    other_path = service.preview(paths=[tmp_path / "library" / "elsewhere.mp3"])
    exact = service.preview(paths=[target])
    _fingerprint(factory, target, _OTHER_AUDIO)  # the audio changed after the preview
    with pytest.raises(IdentificationRepairError, match="preview again"):
        service.execute(confirmation_id=exact["confirmation_id"], paths=[target])
    with pytest.raises(IdentificationRepairError, match="reasons"):
        service.preview(reasons=["not_a_reason"])

    assert excluded["changes"] == 0 and excluded["excluded_by_reason"] == {"approved_manual": 1}
    assert other_path["examined"] == 0
    assert exact["changes"] == 1 and exact["scope"] == "paths"
    assert _record(factory, target).identification_state is IdentificationState.NOT_STARTED


def test_reviewer_values_for_a_track_never_researched_are_derived(tmp_path: Path) -> None:
    factory, source = _library(tmp_path)
    current = _record(factory, source)
    from beatneat.db.review_repository import ManualValuesApproval, ReviewDecisionValues

    with factory.begin() as session:
        IdentificationReviewRepository(session).approve_manual_values(
            source,
            ManualValuesApproval(
                values=ReviewDecisionValues(
                    title="Own title",
                    artist="Own artist",
                    album=None,
                    date=None,
                    genre=None,
                    composer=None,
                    producer=None,
                    publisher=None,
                ),
                evidence_note="A live bootleg; the reviewer names it.",
                supplied_fields=("title", "artist"),
                source_size_bytes=current.size_bytes,
                source_modified_time_ns=current.modified_time_ns,
            ),
            create_run_when_missing=True,
        )
        session.execute(
            update(InventoryRecordModel).values(
                identification_state="not_started",
                current_identification_run_id=None,
                candidate_count=0,
                review_state="not_ready",
            )
        )

    preview = IdentificationRepairService(factory).preview()
    assert preview["by_reason"] == {"reviewer_values": 1}


# -- the interfaces -------------------------------------------------------------------------


def test_the_catalog_declares_a_database_only_pair() -> None:
    catalog = {item.name: item for item in _CAPABILITIES}
    preview = catalog["library.identification.repair.preview"]
    execute = catalog["library.identification.repair.execute"]
    assert not (preview.mutates_media or preview.mutates_database or preview.uses_network)
    assert execute.mutates_database and not execute.mutates_media and not execute.uses_network
    assert execute.confirmation == "preview_id"


def test_the_service_reaches_it_through_invoke(tmp_path: Path) -> None:
    from beatneat.application.uat_seed import seed_synthetic_uat

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-identification-repair")
    service = AutomationService.open(seeded.app_paths)
    try:
        preview = service.invoke("library.identification.repair.preview", {"item_limit": 5})
        executed = service.invoke(
            "library.identification.repair.execute",
            {"confirmation_id": preview["confirmation_id"]},
        )
        with pytest.raises(ValueError):
            service.invoke("library.identification.repair.execute", {"confirmation_id": "x"})
    finally:
        service.close()
    assert executed["changed"] == preview["changes"]
    assert set(preview) >= {"examined", "by_reason", "unclassified_by_reason", "confirmation_id"}


def _mock_service() -> Any:
    service = Mock(spec=AutomationService)
    service.preview_identification_repair.return_value = {"confirmation_id": "c" * 64}
    service.execute_identification_repair.return_value = {"changed": 0}
    return service


@pytest.mark.allow_loopback
def test_http_forwards_the_preview_and_the_execute() -> None:
    service = _mock_service()
    client = TestClient(create_api_app(service, api_token="test-token"))
    headers = {"Authorization": "Bearer test-token"}

    preview = client.post(
        "/v1/library/identification/repair/preview",
        json={"reasons": ["approved_manual"], "item_limit": 3},
        headers=headers,
    )
    executed = client.post(
        "/v1/library/identification/repair/execute",
        json={"confirmation_id": "c" * 64, "paths": ["a.mp3"]},
        headers=headers,
    )
    refused = client.post(
        "/v1/library/identification/repair/execute", json={"paths": ["a.mp3"]}, headers=headers
    )
    unknown = client.post(
        "/v1/library/identification/repair/preview",
        json={"reasons": ["guess"]},
        headers=headers,
    )

    assert preview.status_code == 200 and executed.status_code == 200
    assert service.preview_identification_repair.call_args.kwargs == {
        "paths": None,
        "reasons": ["approved_manual"],
        "item_limit": 3,
    }
    assert service.execute_identification_repair.call_args.kwargs == {
        "confirmation_id": "c" * 64,
        "paths": [Path("a.mp3")],
        "reasons": None,
    }
    assert refused.status_code == 422 and unknown.status_code == 422


@pytest.mark.allow_loopback
def test_mcp_reaches_the_tools() -> None:
    service = _mock_service()
    server = create_mcp_server(service)

    async def exercise() -> None:
        async with Client(server) as mcp:
            await mcp.call_tool("library_identification_repair_preview", {"item_limit": 2})
            await mcp.call_tool(
                "library_identification_repair_execute", {"confirmation_id": "c" * 64}
            )

    asyncio.run(exercise())
    assert service.preview_identification_repair.call_args.kwargs["item_limit"] == 2
    assert service.execute_identification_repair.call_args.kwargs["confirmation_id"] == "c" * 64
