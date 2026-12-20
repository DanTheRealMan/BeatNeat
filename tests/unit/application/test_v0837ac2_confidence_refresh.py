"""0.8.37 part AC2: ``library.evidence_confidence.refresh`` works out the evidence confidence of
every track's current research candidates stored before it (counted scope, batches, a stop
between them, a Continue that selects what is still missing)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select, update

from beatneat.application import evidence_confidence_refresh as refresh_module
from beatneat.application.evidence_confidence import default_model
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import (
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
)
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal, EvidenceItem

_NOW = datetime(2026, 11, 22, tzinfo=UTC)


def _proposal(rank: int, provider: str = "musicbrainz-deep-research") -> CandidateProposal:
    return CandidateProposal(
        provider=provider,
        provider_recording_id=f"rec-{rank}",
        provider_release_id="rel-1",
        title="Plush",
        artist="Stone Temple Pilots",
        album="Core",
        release_group_id="rg-1",
        release_date="1992-09-29",
        original_release_date=None,
        edition=None,
        source_url=None,
        confidence_score=0.9 - rank / 100,
        rank=rank,
        query_summary="Deep Research used filename and MusicBrainz indexed search.",
        retrieved_at=_NOW,
        evidence=(
            EvidenceItem(
                source="Apple Music catalog",
                kind="original_album_web_search",
                supports=True,
                weight=0.6,
                summary="Apple lists the album.",
                source_url=None,
                retrieved_at=_NOW,
            ),
        ),
    )


def _library(tmp_path: Path, tracks: int = 3) -> Any:
    factory = create_session_factory(create_database(tmp_path / "library.sqlite3"))
    for index in range(tracks):
        path = tmp_path / f"{index:02d} Stone Temple Pilots - Plush.mp3"
        with factory() as session:
            inventory = InventoryRepository(session).upsert_discovered_file(
                path=path, size_bytes=1000 + index, modified_time_ns=5678, status="ok"
            )
            fingerprint = IdentificationWorkRepository(session).attach_fingerprint(
                inventory_record_id=inventory.id,
                fingerprint_payload=f"fingerprint-{index}",
                duration_seconds=313.0,
                generated_at=_NOW,
            )
            run_id = f"run-{index}"
            session.add(
                IdentificationRunModel(
                    id=run_id,
                    inventory_record_id=inventory.id,
                    fingerprint_id=getattr(fingerprint, "id", fingerprint),
                    source_size_bytes=1000 + index,
                    source_modified_time_ns=5678,
                    resolver_version="test",
                    scoring_policy_version="test",
                    status="completed",
                    created_at=_NOW,
                )
            )
            session.flush()
            IdentificationReviewRepository(session).replace_candidates(
                path,
                (_proposal(1), _proposal(2), _proposal(3, provider="manual-values")),
                identification_run_id=run_id,
            )
            record = session.get(InventoryRecordModel, inventory.id)
            assert record is not None
            record.current_identification_run_id = run_id
            session.commit()
    # As stored before 0.8.37: no evidence confidence.
    with factory.begin() as session:
        session.execute(
            update(IdentificationCandidateModel).values(
                evidence_confidence=None, evidence_confidence_json=None
            )
        )
    return factory


def test_the_refresh_counts_its_scope_and_fills_research_candidates_only(tmp_path: Path) -> None:
    factory = _library(tmp_path)
    with factory() as session:
        assert refresh_module.count(session) == 6  # two research candidates a track
    seen: list[tuple[int, int]] = []
    result = refresh_module.refresh(
        factory, progress=lambda done, total, _text: seen.append((done, total))
    )
    assert result["selected"] == result["refreshed"] == 6
    assert result["remaining"] == 0 and result["stopped"] is False
    assert result["model"] == default_model().name
    assert seen[0] == (0, 6) and seen[-1] == (6, 6)
    with factory() as session:
        rows = session.execute(
            select(
                IdentificationCandidateModel.provider,
                IdentificationCandidateModel.evidence_confidence,
            )
        ).all()
    assert all(value is not None for provider, value in rows if provider != "manual-values")
    assert all(value is None for provider, value in rows if provider == "manual-values")
    # Nothing left: a second run selects nothing; all_current works every one out again.
    assert refresh_module.refresh(factory)["selected"] == 0
    assert refresh_module.refresh(factory, all_current=True)["refreshed"] == 6


def test_a_stop_between_batches_and_a_continue(tmp_path: Path, monkeypatch: Any) -> None:
    factory = _library(tmp_path)
    monkeypatch.setattr(refresh_module, "BATCH", 2)
    calls = {"n": 0}

    def cancelled() -> bool:
        calls["n"] += 1
        return calls["n"] > 1  # one batch, then stop

    first = refresh_module.refresh(factory, is_cancelled=cancelled)
    assert first["stopped"] is True and first["refreshed"] == 2 and first["remaining"] == 4
    second = refresh_module.refresh(factory)
    assert second["selected"] == 4 and second["remaining"] == 0


def test_limit_bounds_one_run(tmp_path: Path) -> None:
    factory = _library(tmp_path)
    result = refresh_module.refresh(factory, limit=3)
    assert result["refreshed"] == 3 and result["remaining"] == 3
