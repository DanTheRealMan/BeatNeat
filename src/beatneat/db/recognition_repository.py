"""Immutable paid recognition receipts and attributed Review evidence."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TypedDict, cast

from sqlalchemy import CursorResult, select, text
from sqlalchemy.orm import Session

from beatneat.application.mutation_plan import PathIdentity
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.db.moved_places import earlier_files
from beatneat.domain.pipeline import IdentificationState

_HELD_USD_SPENDING = """
    SELECT COALESCE(SUM(a.cost_microunits), 0)
    FROM track_recognition_attempts a
    LEFT JOIN track_recognition_results r USING (track_id, track_discovered_at)
    WHERE a.provider = 'audd_prepaid' AND a.currency = 'USD' AND r.charged IS NOT 0
"""


@dataclass(frozen=True, slots=True)
class RecognitionTrack:
    track_id: int
    discovered_at: datetime
    path: Path
    size_bytes: int
    modified_time_ns: int
    unidentified: bool

    def matches(self, source: PathIdentity) -> bool:
        return (
            self.path == source.path
            and self.size_bytes == source.size_bytes
            and self.modified_time_ns == source.modified_time_ns
        )

    def key(self) -> dict[str, int | str]:
        return {
            "track_id": self.track_id,
            "discovered_at": self.discovered_at.isoformat(" ", timespec="microseconds"),
        }


class RecognitionEvidence(TypedDict):
    provider: str
    state: str
    charged: bool | None
    title: str | None
    artist: str | None
    cost_microunits: int
    currency: str


class RecognitionRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_track(self, path: Path) -> RecognitionTrack | None:
        row = self._session.scalar(
            select(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path == normalize_path(path)
            )
        )
        if row is None:
            return None
        return RecognitionTrack(
            row.id,
            row.discovered_at,
            Path(row.path),
            row.size_bytes,
            row.modified_time_ns,
            row.identification_state == IdentificationState.UNRESOLVED.value
            and row.candidate_count == 0,
        )

    def already_attempted(
        self, track: RecognitionTrack, *, source_sha256: str | None = None
    ) -> bool:
        return bool(
            self._session.execute(
                text(
                    "SELECT EXISTS (SELECT 1 FROM track_recognition_attempts "
                    "WHERE (track_id = :track_id AND track_discovered_at = :discovered_at) "
                    "OR source_sha256 = :source_sha256)"
                ),
                {**track.key(), "source_sha256": source_sha256},
            ).scalar_one()
        )

    def held_spending_microunits(self) -> int:
        return int(self._session.execute(text(_HELD_USD_SPENDING)).scalar_one())

    def month_held_microunits(self, month: str) -> int:
        """UTC reservation month, counting unanswered attempts until explicitly released."""
        return int(
            self._session.execute(
                text(_HELD_USD_SPENDING + " AND substr(a.reserved_at, 1, 7) = :month"),
                {"month": month},
            ).scalar_one()
        )

    def reserve(
        self,
        track: RecognitionTrack,
        *,
        source: PathIdentity,
        clip_sha256: str,
        cost_microunits: int,
        cost_cap_microunits: int,
        quote_source: str,
        quote_date: str | None,
        currency: str,
        terms_version: str,
    ) -> bool:
        cursor = self._session.execute(
            text("""
                INSERT INTO track_recognition_attempts (
                    track_id, track_discovered_at, source_path, source_size_bytes,
                    source_modified_time_ns, source_sha256, clip_sha256, provider,
                    cost_microunits, cost_cap_microunits, currency, terms_version,
                    quote_source, quote_date
                )
                SELECT id, discovered_at, :path, :size, :mtime, :source_sha256, :clip_sha256,
                    'audd_prepaid', :cost, :cap, :currency, :terms, :quote_source, :quote_date
                FROM inventory_records
                WHERE id = :track_id AND discovered_at = :discovered_at
                    AND path = :path AND size_bytes = :size AND modified_time_ns = :mtime
                    AND identification_state = :state AND candidate_count = 0
                """),
            {
                **track.key(),
                "path": str(source.path),
                "size": source.size_bytes,
                "mtime": source.modified_time_ns,
                "source_sha256": source.sha256_hex,
                "clip_sha256": clip_sha256,
                "cost": cost_microunits,
                "cap": cost_cap_microunits,
                "currency": currency,
                "terms": terms_version,
                "quote_source": quote_source,
                "quote_date": quote_date,
                "state": IdentificationState.UNRESOLVED.value,
            },
        )
        return cast("CursorResult[object]", cursor).rowcount == 1

    def record_result(
        self,
        track: RecognitionTrack,
        *,
        state: str,
        charged: bool | None,
        title: str | None,
        artist: str | None,
    ) -> None:
        self._session.execute(
            text("""
                INSERT INTO track_recognition_results (
                    track_id, track_discovered_at, state, charged, title, artist
                ) VALUES (:track_id, :discovered_at, :state, :charged, :title, :artist)
                """),
            {
                **track.key(),
                "state": state,
                "charged": None if charged is None else int(charged),
                "title": title,
                "artist": artist,
            },
        )

    def read_evidence(self, track: RecognitionTrack) -> RecognitionEvidence | None:
        row = self._session.execute(
            text("""
                SELECT r.state, r.charged, r.title, r.artist, a.cost_microunits, a.currency,
                       a.source_path, a.source_modified_time_ns, a.source_sha256
                FROM track_recognition_attempts a
                LEFT JOIN track_recognition_results r USING (track_id, track_discovered_at)
                WHERE a.track_id = :track_id AND a.track_discovered_at = :discovered_at
                    AND a.source_size_bytes = :size AND a.provider = 'audd_prepaid'
                """),
            {**track.key(), "size": track.size_bytes},
        ).one_or_none()
        if row is None:
            return None
        same_place = (row.source_path, row.source_modified_time_ns) == (
            str(track.path),
            track.modified_time_ns,
        )
        if not same_place and not any(
            old.record == track.track_id
            and old.current_time == track.modified_time_ns
            and old.path == row.source_path
            and old.modified == row.source_modified_time_ns
            and old.digest == row.source_sha256
            and old.size == track.size_bytes
            for old in earlier_files(self._session, [normalize_path(track.path)])
        ):
            return None
        return RecognitionEvidence(
            provider="AudD",
            state=str(row.state or "unavailable"),
            charged=None if row.charged is None else bool(row.charged),
            title=row.title,
            artist=row.artist,
            cost_microunits=int(row.cost_microunits),
            currency=str(row.currency),
        )

    def evidence_for_path(self, path: Path) -> RecognitionEvidence | None:
        track = self.get_track(path)
        return None if track is None else self.read_evidence(track)
