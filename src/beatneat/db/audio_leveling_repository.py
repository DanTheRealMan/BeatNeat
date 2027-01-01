"""Durable read-only measurement checkpoints and atomic leveling-plan claims."""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Final
from uuid import uuid4

from sqlalchemy import text

from beatneat.audio.loudness import LoudnessMeasurement
from beatneat.db.engine import SessionFactory

_PREVIEW_TTL: Final = timedelta(hours=1)


@dataclass(frozen=True, slots=True)
class LevelingAlbumBatch:
    album_id: str
    run_id: str
    operation_ids: tuple[str, ...]
    state: str


def _album_batch(album_id: str, run_id: str, operation_ids: str, state: str) -> LevelingAlbumBatch:
    return LevelingAlbumBatch(album_id, run_id, tuple(json.loads(operation_ids)), state)


class AudioLevelingStore:
    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    def measurements(self, run_id: str, sources: Sequence[str]) -> dict[str, str]:
        with self._sessions() as session:
            rows = session.execute(
                text(
                    "SELECT source_path, measurement_document FROM audio_leveling_measurements "
                    "WHERE run_id = :run AND source_path IN (SELECT value FROM json_each(:keys))"
                ),
                {"run": run_id, "keys": json.dumps(list(sources))},
            )
            return {str(path): str(document) for path, document in rows}

    def sources_match(self, run_id: str, expected: set[str]) -> bool:
        """Compare every checkpoint key without opening the measurement documents."""
        with self._sessions() as session:
            keys = session.scalars(
                text("SELECT source_path FROM audio_leveling_measurements WHERE run_id = :run"),
                {"run": run_id},
            )
            return all(key in expected for key in keys) and session.scalar(
                text("SELECT count(*) FROM audio_leveling_measurements WHERE run_id = :run"),
                {"run": run_id},
            ) == len(expected)

    def readings(
        self,
        run_id: str,
        *,
        sources: Sequence[str] | None = None,
        summary: bool = False,
        offset: int = 0,
        limit: int | None = None,
    ) -> Iterator[tuple[str, str]]:
        """Stream a page or bounded batches of exact keys. Never fetch all blocks at once."""
        # Both projections are fixed. Paths are bound as JSON, including in filtered batches.
        column = (
            "json_replace(measurement_document, '$.loudness.blocks', json('[]'))"
            if summary
            else "measurement_document"
        )
        query = (
            "SELECT source_path, "  # nosec B608
            + column
            + " FROM audio_leveling_measurements WHERE run_id = :run "
        )
        with self._sessions() as session:
            if sources is None:
                rows = session.execute(
                    text(query + "ORDER BY source_path LIMIT :limit OFFSET :offset"),
                    {"run": run_id, "limit": -1 if limit is None else limit, "offset": offset},
                )
                for path, document in rows:
                    yield str(path), str(document)
                return
            statement = text(
                query + "AND source_path IN (SELECT value FROM json_each(:keys)) "  # nosec B608
                "ORDER BY source_path"
            )
            for start in range(0, len(sources), 256):
                rows = session.execute(
                    statement, {"run": run_id, "keys": json.dumps(sources[start : start + 256])}
                )
                for path, document in rows:
                    yield str(path), str(document)

    def levels(self, run_id: str, *, after: int = 0) -> tuple[int, list[float]]:
        """How loud the tracks are that were measured since the row ``after``, and the last row.
        A measurement saved before 0.9.10 has no such number."""

        with self._sessions() as session:
            rows = session.execute(
                text(
                    "SELECT rowid, json_extract(measurement_document, '$.integrated_lufs') "
                    "FROM audio_leveling_measurements WHERE run_id = :run AND rowid > :after "
                    "ORDER BY rowid"
                ),
                {"run": run_id, "after": after},
            ).all()
        last = int(rows[-1][0]) if rows else after
        return last, [float(level) for _row, level in rows if level is not None]

    def histograms(self, run_id: str, sources: Sequence[str]) -> list[LoudnessMeasurement]:
        """The full loudness of these tracks, for the one gain of their album."""

        found = []
        with self._sessions() as session:
            for source in sources:
                document = session.execute(
                    text(
                        "SELECT json_extract(measurement_document, '$.loudness') "
                        "FROM audio_leveling_measurements "
                        "WHERE run_id = :run AND source_path = :source"
                    ),
                    {"run": run_id, "source": source},
                ).scalar_one_or_none()
                if document is None:
                    continue
                loudness = json.loads(document)
                found.append(
                    LoudnessMeasurement(
                        tuple((int(level), int(count)) for level, count in loudness["blocks"]),
                        float(loudness["peak"]),
                    )
                )
        return found

    def library_files(
        self, run_id: str, sources: Sequence[str] | None = None
    ) -> dict[str, tuple[int, int]]:
        """The size and modification time of each measured file as the Library knows it now. A
        file that is gone is left out."""

        with self._sessions() as session:
            query = (
                "SELECT m.source_path, r.size_bytes, r.modified_time_ns "
                "FROM audio_leveling_measurements AS m "
                "JOIN inventory_records AS r ON r.normalized_path = m.source_path "
                "WHERE m.run_id = :run AND r.status <> 'unavailable'"
            )
            if sources is None:
                rows = session.execute(text(query), {"run": run_id})
                return {str(path): (int(size), int(modified)) for path, size, modified in rows}
            # The added clause is constant. The caller supplies only bound paths.
            statement = text(
                query + " AND m.source_path IN (SELECT value FROM json_each(:keys))"  # nosec B608
            )
            found: dict[str, tuple[int, int]] = {}
            for start in range(0, len(sources), 256):
                rows = session.execute(
                    statement, {"run": run_id, "keys": json.dumps(sources[start : start + 256])}
                )
                found.update(
                    (str(path), (int(size), int(modified))) for path, size, modified in rows
                )
            return found

    def save_measurement(self, run_id: str, source: str, document: str) -> None:
        self.save_measurements(run_id, {source: document})

    def save_measurements(self, run_id: str, documents: dict[str, str]) -> None:
        with self._sessions.begin() as session:
            session.execute(
                text(
                    "INSERT INTO audio_leveling_measurements "
                    "(run_id, source_path, measurement_document) VALUES (:run, :source, :doc) "
                    "ON CONFLICT(run_id, source_path) DO NOTHING"
                ),
                [{"run": run_id, "source": key, "doc": doc} for key, doc in documents.items()],
            )

    def retain_plan(self, document: str) -> str:
        # Preserve the exact ordered document, including unknown fields. Two identical
        # previews remain independently single-use.
        document = json.dumps([uuid4().hex, document], ensure_ascii=False)
        confirmation = sha256(document.encode()).hexdigest()
        now = datetime.now(UTC)
        with self._sessions.begin() as session:
            session.execute(
                text(
                    "DELETE FROM audio_leveling_plans WHERE claimed_run IS NULL "
                    "AND created_at < :cutoff"
                ),
                {"cutoff": int((now - _PREVIEW_TTL).timestamp())},
            )
            session.execute(
                text(
                    "INSERT INTO audio_leveling_plans "
                    "(confirmation_id, plan_document, created_at) VALUES (:id, :doc, :now)"
                ),
                {"id": confirmation, "doc": document, "now": int(now.timestamp())},
            )
        return confirmation

    def load_plan(self, confirmation: str, *, run_id: str | None = None) -> str:
        cutoff = int((datetime.now(UTC) - _PREVIEW_TTL).timestamp())
        with self._sessions.begin() as session:
            if run_id is None:
                document = session.execute(
                    text(
                        "SELECT plan_document FROM audio_leveling_plans WHERE "
                        "confirmation_id = :id AND claimed_run IS NULL AND created_at >= :cutoff"
                    ),
                    {"id": confirmation, "cutoff": cutoff},
                ).scalar_one_or_none()
            else:
                document = session.execute(
                    text(
                        "UPDATE audio_leveling_plans SET claimed_run = :run WHERE "
                        "confirmation_id = :id AND (claimed_run = :run OR "
                        "(claimed_run IS NULL AND created_at >= :cutoff)) RETURNING plan_document"
                    ),
                    {"id": confirmation, "cutoff": cutoff, "run": run_id},
                ).scalar_one_or_none()
            if document is None or sha256(document.encode()).hexdigest() != confirmation:
                raise ValueError("The leveling preview expired or was already used. Preview again.")
            return str(json.loads(document)[1])

    def claimed_by(self, confirmation: str) -> str | None:
        """The run that took this plan, or None."""

        with self._sessions() as session:
            run = session.execute(
                text("SELECT claimed_run FROM audio_leveling_plans WHERE confirmation_id = :id"),
                {"id": confirmation},
            ).scalar_one_or_none()
        return None if run is None else str(run)

    def album_batch(self, album_id: str) -> LevelingAlbumBatch | None:
        with self._sessions() as session:
            row = session.execute(
                text(
                    "SELECT album_id, run_id, operation_ids, state "
                    "FROM audio_leveling_album_batches WHERE album_id = :id"
                ),
                {"id": album_id},
            ).one_or_none()
        return _album_batch(*row) if row is not None else None

    def pending_albums(self) -> tuple[LevelingAlbumBatch, ...]:
        with self._sessions() as session:
            rows = session.execute(
                text(
                    "SELECT album_id, run_id, operation_ids, state "
                    "FROM audio_leveling_album_batches "
                    "WHERE state IN ('pending', 'aborting') ORDER BY album_id"
                )
            )
            return tuple(_album_batch(*row) for row in rows)

    def register_album(self, album_id: str, run_id: str, operation_ids: tuple[str, ...]) -> None:
        document = json.dumps(operation_ids, separators=(",", ":"))
        with self._sessions.begin() as session:
            session.execute(
                text(
                    "INSERT INTO audio_leveling_album_batches "
                    "(album_id, run_id, operation_ids, state) SELECT :id, :run, :doc, 'pending' "
                    "WHERE NOT EXISTS (SELECT 1 FROM audio_leveling_album_batches "
                    "WHERE album_id = :id)"
                ),
                {"id": album_id, "run": run_id, "doc": document},
            )
            saved_run, saved_operation_ids = session.execute(
                text(
                    "SELECT run_id, operation_ids FROM audio_leveling_album_batches "
                    "WHERE album_id = :id"
                ),
                {"id": album_id},
            ).one()
            if (saved_run, saved_operation_ids) != (run_id, document):
                raise ValueError("That leveling album already binds different receipts.")

    def advance_album(self, album_id: str, *, prior: str, state: str) -> None:
        with self._sessions.begin() as session:
            state_changed = session.execute(
                text(
                    "UPDATE audio_leveling_album_batches SET state = :state "
                    "WHERE album_id = :id AND state = :prior RETURNING album_id"
                ),
                {"id": album_id, "prior": prior, "state": state},
            ).scalar_one_or_none()
        if state_changed is None:
            raise ValueError("The leveling album state changed before it could be settled.")
