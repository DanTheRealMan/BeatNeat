"""A synthetic library of decided research proposals for the accuracy report and the refit.

Every track has one research run with two candidates; the lead carries a chosen stored evidence
confidence (confident on every field, or on none), and a person's decision: approved as proposed,
other values (a corrected title, album or date), kept tags, or a hold. Temporary databases only.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import select, text, update

from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import (
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
    ReviewDecisionModel,
)
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal, EvidenceItem

NOW = datetime(2026, 12, 1, 4, 0, tzinfo=UTC)
CONFIDENT = {
    "v": 1,
    "model": "synthetic",
    "values": {"song": 0.99, "album": 0.98, "date": 0.97},
    "supports": {
        "song": ["fingerprint", "musicbrainz"],
        "album": ["discogs", "musicbrainz"],
        "date": ["discogs", "musicbrainz"],
    },
    "confident": ["song", "album", "date"],
}
UNSURE = {
    "v": 1,
    "model": "synthetic",
    "values": {"song": 0.8, "album": 0.6, "date": 0.5},
    "supports": {"song": ["musicbrainz"], "album": ["musicbrainz"], "date": []},
    "confident": [],
}


@dataclass(frozen=True, slots=True)
class Track:
    """One decided proposal: ``outcome`` is approved, title, album, date, kept or held."""

    confident: bool = True
    outcome: str = "approved"
    days_ago: int = 3
    genre: str | None = "Rock"
    decided_genre: str | None = None


def _proposal(index: int, rank: int, genre: str | None, when: datetime) -> CandidateProposal:
    return CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id=f"rec-{index}-{rank}",
        provider_release_id=f"rel-{index}",
        title=f"Song {index}",
        artist="Synthetic Artist",
        album=f"Album {index}",
        release_group_id=f"rg-{index}",
        release_date="1991-05-01",
        original_release_date=None,
        edition=None,
        source_url=None,
        confidence_score=0.97 - rank / 100,
        rank=rank,
        query_summary="Deep Research used filename and MusicBrainz indexed search.",
        retrieved_at=when,
        genre=genre,
        evidence=(
            EvidenceItem(
                source="MusicBrainz",
                kind="recording_search_hit",
                supports=True,
                weight=0.6,
                summary="MusicBrainz lists the recording.",
                source_url=None,
                retrieved_at=when,
            ),
            EvidenceItem(
                source="AcoustID",
                kind="fingerprint_match",
                supports=rank == 1,
                weight=0.6,
                summary="recording score 0.95",
                source_url=None,
                retrieved_at=when,
            ),
        ),
    )


def _stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S.%f")


def build_library(
    tmp_path: Path,
    tracks: Sequence[Track],
    *,
    now: datetime = NOW,
    name: str = "accuracy.sqlite3",
    keep_stored_confidence: bool = True,
) -> SessionFactory:
    """A temporary database with one decided proposal per ``tracks`` item."""

    factory = create_session_factory(create_database(tmp_path / name))
    created = now - timedelta(days=400)
    for index, track in enumerate(tracks):
        path = tmp_path / f"{index:03d} Synthetic Artist - Song {index}.mp3"
        with factory() as session:
            inventory = InventoryRepository(session).upsert_discovered_file(
                path=path, size_bytes=1000 + index, modified_time_ns=5678, status="ok"
            )
            fingerprint = IdentificationWorkRepository(session).attach_fingerprint(
                inventory_record_id=inventory.id,
                fingerprint_payload=f"fingerprint-{index}",
                duration_seconds=200.0,
                generated_at=created,
            )
            run_id = f"run-{index:04d}"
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
                    created_at=created,
                )
            )
            session.flush()
            IdentificationReviewRepository(session).replace_candidates(
                path,
                (
                    _proposal(index, 1, track.genre, created),
                    _proposal(index, 2, track.genre, created),
                ),
                identification_run_id=run_id,
            )
            record = session.get(InventoryRecordModel, inventory.id)
            assert record is not None
            record.current_identification_run_id = run_id
            lead = session.scalars(
                select(IdentificationCandidateModel).where(
                    IdentificationCandidateModel.identification_run_id == run_id,
                    IdentificationCandidateModel.rank == 1,
                )
            ).one()
            if keep_stored_confidence:
                document = CONFIDENT if track.confident else UNSURE
                lead.evidence_confidence_json = json.dumps(document)
                lead.evidence_confidence = document["values"]["date"]
            _decide(session, inventory.id, path, lead, track, now - timedelta(days=track.days_ago))
            session.commit()
    if not keep_stored_confidence:
        with factory.begin() as session:
            session.execute(
                update(IdentificationCandidateModel).values(
                    evidence_confidence=None, evidence_confidence_json=None
                )
            )
    return factory


def _decide(
    session: Any,
    record_id: int,
    path: Path,
    lead: IdentificationCandidateModel,
    track: Track,
    when: datetime,
) -> None:
    values = {
        "title": lead.title,
        "artist": lead.artist,
        "album": lead.album,
        "date": lead.release_date,
    }
    if track.outcome in {"kept", "held"}:
        document = (
            {"kept": {"title": "Kept Title", "artist": "Someone Else", "album": None}}
            if track.outcome == "kept"
            else {}
        )
        session.execute(
            text(
                "INSERT INTO reviewer_decisions (id, inventory_record_id, kind, document, note, "
                "path, source_size_bytes, source_modified_time_ns, decided_at) VALUES (:id, "
                ":record, :kind, :document, :note, :path, 1000, 5678, :at)"
            ),
            {
                "id": str(uuid4()),
                "record": record_id,
                "kind": "keep" if track.outcome == "kept" else "hold",
                "document": json.dumps(document),
                "note": "Kept as it is" if track.outcome == "kept" else "Held for listening",
                "path": str(path),
                "at": _stamp(when),
            },
        )
        return
    provider, candidate = lead.provider, lead.id
    if track.outcome != "approved":
        provider, candidate = "manual-values", f"manual-values:{uuid4().hex}"
        if track.outcome == "title":
            values["title"] = "A Different Song"
        elif track.outcome == "album":
            values["album"] = "Another Album"
        elif track.outcome == "date":
            values["date"] = "2004"
    session.add(
        ReviewDecisionModel(
            id=str(uuid4()),
            batch_id=str(uuid4()),
            inventory_record_id=record_id,
            candidate_id=candidate,
            path=str(path),
            decision="approved",
            reason=None,
            provider=provider,
            proposed_title=values["title"],
            proposed_artist=values["artist"],
            proposed_album=values["album"],
            proposed_date=values["date"],
            proposed_genre=track.decided_genre or track.genre,
            confidence_score=0.96,
            decided_at=when,
            origin="manual",
        )
    )
    session.flush()


__all__ = ["CONFIDENT", "NOW", "UNSURE", "Track", "build_library"]
