"""Durable read-only measurement checkpoints and atomic leveling-plan claims."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final
from uuid import uuid4

from sqlalchemy import text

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

    def measurements(self, run_id: str) -> dict[str, str]:
        with self._sessions() as session:
            rows = session.execute(
                text(
                    "SELECT source_path, measurement_document FROM audio_leveling_measurements "
                    "WHERE run_id = :run ORDER BY source_path"
                ),
                {"run": run_id},
            )
            return {str(path): str(document) for path, document in rows}

    def save_measurement(self, run_id: str, source: str, document: str) -> None:
        with self._sessions.begin() as session:
            session.execute(
                text(
                    "INSERT INTO audio_leveling_measurements "
                    "(run_id, source_path, measurement_document) VALUES (:run, :source, :doc) "
                    "ON CONFLICT(run_id, source_path) DO NOTHING"
                ),
                {"run": run_id, "source": source, "doc": document},
            )

    def retain_plan(self, document: str) -> str:
        confirmation = uuid4().hex + uuid4().hex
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
        if document is None:
            raise ValueError("The leveling preview expired or was already used. Preview again.")
        return str(document)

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
