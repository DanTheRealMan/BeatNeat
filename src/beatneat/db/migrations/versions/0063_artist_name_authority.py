"""Artist-name authority and its journal (0.7.46).

Revision ID: 0063_artist_name_authority
Revises: 0062_plex_playlist_carry_events

``artist_name_authority`` holds one canonical exact spelling per artist identity (its
``artist_spelling_key``): a user override (``source = 'user_override'``) or the spelling a
confirmed unification wrote, with the source that chose it (``plex``, ``musicbrainz`` or
``majority``). Normal metadata writes read it, so a spelling that folds equal to the canonical one
is written as the canonical one. The seed row is a user override:
Bachman<U+2013>Turner Overdrive with an en dash (U+2013), Plex's artist name.

``artist_name_events`` is the append-only journal of unifications (``unify``: ``STARTED``, then
``WRITTEN`` or ``FAILED``, then ``COMPLETED``), their Undo (``unify_undo``), Plex artist merges
(``plex_artist_merge``: ``STARTED``, ``MERGED`` or ``FAILED``, then ``VERIFIED`` or ``UNVERIFIED``)
and override changes (``override``: one ``SET`` or ``REMOVED`` event). The transition guard below
must agree with ``db/artist_name_repository.TRANSITIONS``.

It follows v0.7.45's migration 0062 (Plex playlist carry).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "0063_artist_name_authority"
down_revision = "0062_plex_playlist_carry_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SEED_KEY = "bachmanturneroverdrive"
SEED_NAME = "Bachman\N{EN DASH}Turner Overdrive"
SEED_NOTE = "Plex's artist item name, spelled with an en dash (U+2013)."
_SOURCES = "'user_override','plex','musicbrainz','majority'"
_KINDS = "'unify','unify_undo','plex_artist_merge','override'"
_EVENT_TYPES = (
    "'STARTED','WRITTEN','COMPLETED','FAILED','MERGED','VERIFIED','UNVERIFIED','SET','REMOVED'"
)
_FIRST = (
    "'unify>STARTED','unify_undo>STARTED','plex_artist_merge>STARTED',"
    "'override>SET','override>REMOVED'"
)
_TRANSITIONS = (
    "'unify:STARTED>WRITTEN','unify:STARTED>FAILED','unify:WRITTEN>COMPLETED',"
    "'unify_undo:STARTED>COMPLETED','unify_undo:STARTED>FAILED',"
    "'plex_artist_merge:STARTED>MERGED','plex_artist_merge:STARTED>FAILED',"
    "'plex_artist_merge:MERGED>VERIFIED','plex_artist_merge:MERGED>UNVERIFIED'"
)


def upgrade() -> None:
    """Create the authority with its seed override and the append-only journal."""

    authority = op.create_table(
        "artist_name_authority",
        sa.Column("spelling_key", sa.String(length=500), primary_key=True),
        sa.Column("canonical_name", sa.Text(), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("musicbrainz_artist_id", sa.String(length=128), nullable=True),
        sa.Column("plex_guid", sa.String(length=512), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("operation_id", sa.String(length=32), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "length(spelling_key) BETWEEN 1 AND 500 AND "
            "length(canonical_name) BETWEEN 1 AND 500 AND "
            "canonical_name = trim(canonical_name) AND instr(canonical_name, char(0)) = 0 AND "
            f"source IN ({_SOURCES}) AND "
            "(musicbrainz_artist_id IS NULL OR length(musicbrainz_artist_id) BETWEEN 1 AND 128) "
            "AND (plex_guid IS NULL OR length(plex_guid) BETWEEN 1 AND 512) AND "
            "(note IS NULL OR length(note) BETWEEN 1 AND 1000) AND "
            "(operation_id IS NULL OR (length(operation_id) = 32 AND "
            "operation_id NOT GLOB '*[^0-9a-f]*'))",
            name="ck_artist_name_authority_shape",
        ),
    )
    op.bulk_insert(
        authority,
        [
            {
                "spelling_key": SEED_KEY,
                "canonical_name": SEED_NAME,
                "source": "user_override",
                "musicbrainz_artist_id": None,
                "plex_guid": None,
                "note": SEED_NOTE,
                "operation_id": None,
                "updated_at": datetime(2026, 10, 3, tzinfo=UTC),
            }
        ],
    )
    op.create_table(
        "artist_name_events",
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("operation_id", sa.String(length=32), nullable=False),
        sa.Column("event_index", sa.Integer(), nullable=False),
        sa.Column("operation_kind", sa.String(length=20), nullable=False),
        sa.Column("event_type", sa.String(length=16), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("payload_document", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' AND "
            f"operation_kind IN ({_KINDS}) AND event_type IN ({_EVENT_TYPES}) AND "
            "event_index >= 1 AND length(subject) BETWEEN 1 AND 1100 AND "
            "length(payload_document) BETWEEN 2 AND 262144 AND "
            "json_valid(payload_document) AND json_type(payload_document) = 'object' AND "
            "COALESCE(json_type(payload_document, '$.message'), '') = 'text' AND "
            "length(json_extract(payload_document, '$.message')) BETWEEN 1 AND 4096",
            name="ck_artist_name_event_shape",
        ),
        sa.UniqueConstraint(
            "operation_id", "event_index", name="uq_artist_name_event_operation_index"
        ),
    )
    op.create_index(
        "ix_artist_name_event_operation", "artist_name_events", ["operation_id", "event_index"]
    )
    op.create_index(
        "ix_artist_name_event_kind", "artist_name_events", ["operation_kind", "sequence"]
    )
    op.execute(
        f"""
        CREATE TRIGGER artist_name_events_insert_guard
        BEFORE INSERT ON artist_name_events
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN NEW.event_index != COALESCE(
                (SELECT MAX(event_index) + 1 FROM artist_name_events
                 WHERE operation_id = NEW.operation_id), 1)
                THEN RAISE(ABORT, 'artist name event index is not contiguous') END;
            SELECT CASE WHEN NEW.event_index = 1
                AND NEW.operation_kind || '>' || NEW.event_type NOT IN ({_FIRST})
                THEN RAISE(ABORT, 'artist name operation has an invalid initial state') END;
            SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS(
                SELECT 1 FROM artist_name_events previous
                WHERE previous.operation_id = NEW.operation_id
                  AND previous.event_index = NEW.event_index - 1
                  AND previous.operation_kind = NEW.operation_kind
                  AND previous.subject = NEW.subject
                  AND NEW.operation_kind || ':' || previous.event_type || '>' || NEW.event_type
                      IN ({_TRANSITIONS}))
                THEN RAISE(ABORT, 'illegal artist name event transition') END;
        END
        """  # nosec B608 # only the fixed _TRANSITIONS module literal is interpolated
    )
    op.execute(
        """
        CREATE TRIGGER artist_name_events_update_guard
        BEFORE UPDATE ON artist_name_events
        BEGIN SELECT RAISE(ABORT, 'artist name events are append-only'); END
        """
    )
    op.execute(
        """
        CREATE TRIGGER artist_name_events_delete_guard
        BEFORE DELETE ON artist_name_events
        BEGIN SELECT RAISE(ABORT, 'artist name events are append-only'); END
        """
    )


def downgrade() -> None:
    """Refuse to discard recorded decisions; an untouched authority is dropped."""

    bind = op.get_bind()
    journal = bind.execute(sa.text("SELECT operation_id FROM artist_name_events LIMIT 1")).first()
    decisions = bind.execute(
        sa.text(
            "SELECT spelling_key FROM artist_name_authority WHERE NOT "
            "(spelling_key = :key AND canonical_name = :name AND source = 'user_override') "
            "LIMIT 1"
        ),
        {"key": SEED_KEY, "name": SEED_NAME},
    ).first()
    if journal is not None or decisions is not None:
        raise RuntimeError(
            "Artist-name decisions or their journal are present; downgrade would discard the "
            "canonical spellings, the overrides and the record of what was unified and merged."
        )
    op.execute("DROP TRIGGER IF EXISTS artist_name_events_delete_guard")
    op.execute("DROP TRIGGER IF EXISTS artist_name_events_update_guard")
    op.execute("DROP TRIGGER IF EXISTS artist_name_events_insert_guard")
    op.drop_index("ix_artist_name_event_kind", table_name="artist_name_events")
    op.drop_index("ix_artist_name_event_operation", table_name="artist_name_events")
    op.drop_table("artist_name_events")
    op.drop_table("artist_name_authority")
