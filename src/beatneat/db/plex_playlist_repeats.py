"""Short-lived repeat confirmation and append-only Plex restoration evidence."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.plex_repair_journal import (
    JournalSpec,
    NewJournalEvent,
    RepairJournal,
)

RepeatAction = Literal["remove", "verify"]

_TRANSITIONS = frozenset(
    {
        ("STARTED", "SCRATCH_CREATED"),
        ("STARTED", "VERIFY_FAILED"),
        ("STARTED", "EDIT_STEP"),
        ("STARTED", "UNDO_STARTED"),
        ("SCRATCH_CREATED", "VERIFY_STEP"),
        ("SCRATCH_CREATED", "SCRATCH_DELETE"),
        ("SCRATCH_CREATED", "VERIFY_FAILED"),
        ("VERIFY_STEP", "VERIFY_FAILED"),
        ("VERIFY_STEP", "VERIFY_STEP"),
        ("VERIFY_STEP", "SCRATCH_DELETE"),
        ("SCRATCH_DELETE", "VERIFIED"),
        ("SCRATCH_DELETE", "VERIFY_FAILED"),
        ("EDIT_STEP", "EDIT_STEP"),
        ("EDIT_STEP", "EDITED"),
        ("EDIT_STEP", "UNDO_STARTED"),
        ("EDITED", "UNDO_STARTED"),
        ("UNDO_STARTED", "UNDO_STEP"),
        ("UNDO_STARTED", "UNDONE"),
        ("UNDO_STEP", "UNDO_STEP"),
        ("UNDO_STEP", "UNDONE"),
    }
)
REPEAT_SPEC = JournalSpec(
    table="plex_playlist_repeat_events",
    entry_column="edit_id",
    scope_column="server_scope",
    scope_chars=64,
    event_types=frozenset(state for pair in _TRANSITIONS for state in pair),
    transitions=_TRANSITIONS,
    terminal=frozenset({"VERIFY_FAILED", "VERIFIED", "UNDONE"}),
    label="Plex repeat change",
)


class PlaylistRepeatRepository:
    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory
        self.journal = RepairJournal(factory, REPEAT_SPEC)

    def issue(
        self, kind: RepeatAction, scope: str, playlist_key: str, confirmation_id: str
    ) -> None:
        now = datetime.now(UTC)
        with self._factory.begin() as session:
            session.execute(
                text("DELETE FROM plex_playlist_repeat_confirmations WHERE expires_at < :now"),
                {"now": int(now.timestamp())},
            )
            session.execute(
                text("""
                    INSERT INTO plex_playlist_repeat_confirmations
                        (kind, server_scope, playlist_key, confirmation_id, expires_at)
                    VALUES (:kind, :scope, :key, :confirmation, :expires)
                    ON CONFLICT (kind, server_scope, playlist_key) DO UPDATE
                    SET confirmation_id = excluded.confirmation_id,
                        expires_at = excluded.expires_at
                """),
                {
                    "kind": kind,
                    "scope": scope,
                    "key": playlist_key,
                    "confirmation": confirmation_id,
                    "expires": int((now + timedelta(hours=1)).timestamp()),
                },
            )

    def begin_confirmed(
        self,
        kind: RepeatAction,
        playlist_key: str,
        confirmation_id: str,
        start: NewJournalEvent,
        backup: tuple[NewJournalEvent, ...] = (),
    ) -> None:
        now = datetime.now(UTC)
        with self._factory.begin() as session:
            confirmation = session.execute(
                text("""
                    DELETE FROM plex_playlist_repeat_confirmations
                    WHERE kind = :kind AND server_scope = :scope AND playlist_key = :key
                      AND confirmation_id = :confirmation AND expires_at >= :now
                    RETURNING confirmation_id
                """),
                {
                    "kind": kind,
                    "scope": start.scope,
                    "key": playlist_key,
                    "confirmation": confirmation_id,
                    "now": int(now.timestamp()),
                },
            ).scalar_one_or_none()
            if confirmation is None:
                raise ValueError("That confirmation was replaced, expired or already used.")
            self.journal._append(session, start, now)
            for part in backup:
                if (part.entry_id, part.run_id, part.scope, part.event_type) != (
                    start.entry_id,
                    start.run_id,
                    start.scope,
                    "EDIT_STEP",
                ):
                    raise ValueError("The saved Plex playlist order is invalid.")
                self.journal._append(session, part, now)

    def verified_receipt(self, scope: str, fingerprint: str) -> str | None:
        """Only the latest attempt for this server and verification method can qualify."""
        with self._factory() as session:
            result: str | None = session.execute(
                text("""
                    SELECT head.edit_id
                    FROM plex_playlist_repeat_events head
                    WHERE head.edit_id = (
                        SELECT start.edit_id FROM plex_playlist_repeat_events start
                        WHERE start.server_scope = :scope AND start.event_type = 'STARTED'
                          AND json_extract(start.payload_document, '$.details.kind') = 'verify'
                          AND json_extract(start.payload_document, '$.details.fingerprint')
                              = :fingerprint
                        ORDER BY start.sequence DESC LIMIT 1
                    ) AND head.event_type = 'VERIFIED'
                      AND json_type(head.payload_document, '$.details.order_restored') = 'true'
                      AND json_type(head.payload_document, '$.details.scratch_deleted') = 'true'
                """),
                {"scope": scope, "fingerprint": fingerprint},
            ).scalar_one_or_none()
            return result

    def scoped_history(self, scope: str, limit: int = 50) -> list[str]:
        with self._factory() as session:
            return list(
                session.scalars(
                    text("""
                        SELECT edit_id FROM plex_playlist_repeat_events
                        WHERE server_scope = :scope
                        GROUP BY edit_id
                        ORDER BY MAX(sequence) DESC LIMIT :limit
                    """),
                    {"scope": scope, "limit": limit},
                )
            )
