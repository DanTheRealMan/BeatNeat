"""A later start settles a conversion that an earlier one could not (0.9.9).

Revision ID: 0201_conversion_settled_later
Revises: 0199_cover_facts_matroska_reread

When the drive went away between "the original is removed" and "the new file is in place", the
conversion ended ``RECOVERY_REQUIRED``. No step could follow it, so no later start put the song
back, Undo was refused, and the row did not say where the original was. An Undo that stopped after
the new file was removed ended ``UNDO_FAILED`` and waited for a second Undo in the same way.

The insert guard of ``format_conversion_events`` (0110) now allows these steps too:

* ``RECOVERY_REQUIRED`` to ``STAGED`` (the new file is in place, and the conversion goes on), to
  ``FAILED`` (the original is back) and to itself (why it still can't be settled, in plain words);
* ``UNDO_FAILED`` to itself, for the same reason. Its way on, ``UNDO_STARTED``, was allowed before.

Every other rule of the guard (index, first state, run and path) is unchanged, and so are the
guards of the playlist files (0131). The downgrade puts the former guard back. Events that were
already written stay as they are. Plain SQL only (SQLite 3.37.2, the portability floor).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from beatneat.db.migrations.atomic import atomic_step

# The revision's number, in this one place (a renumber at a merge changes this line, the file's
# name and ``down_revision``); the tests find the revision by its name.
NUMBER = "0201"
NAME = "conversion_settled_later"
revision = f"{NUMBER}_{NAME}"
down_revision = "0199_cover_facts_matroska_reread"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Only a trigger is made again. No table or reference changes.
FOREIGN_KEY_CHECK_AFTER = False

_TABLE = "format_conversion_events"
_BEFORE = (
    "STARTED>STAGED",
    "STARTED>FAILED",
    "STARTED>RECOVERY_REQUIRED",
    "STAGED>COMMITTED",
    "STAGED>FAILED",
    "STAGED>RECOVERY_REQUIRED",
    "COMMITTED>UNDO_STARTED",
    "UNDO_STARTED>UNDONE",
    "UNDO_STARTED>UNDO_FAILED",
    "UNDO_FAILED>UNDO_STARTED",
)
_LATER = (
    "RECOVERY_REQUIRED>STAGED",
    "RECOVERY_REQUIRED>FAILED",
    "RECOVERY_REQUIRED>RECOVERY_REQUIRED",
    "UNDO_FAILED>UNDO_FAILED",
)


def _insert_guard(transitions: Sequence[str]) -> None:
    """The guard as 0110 made it, with these steps."""

    allowed = ",".join(f"'{step}'" for step in transitions)
    op.execute(f"DROP TRIGGER IF EXISTS {_TABLE}_insert_guard")
    op.execute(
        f"""
        CREATE TRIGGER {_TABLE}_insert_guard
        BEFORE INSERT ON {_TABLE}
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN NEW.event_index != COALESCE(
                (SELECT MAX(event_index) + 1 FROM {_TABLE}
                 WHERE conversion_id = NEW.conversion_id), 1)
                THEN RAISE(ABORT, 'format conversion event index is not contiguous') END;
            SELECT CASE WHEN NEW.event_index = 1 AND NEW.event_type != 'STARTED'
                THEN RAISE(ABORT, 'format conversion has an invalid initial state') END;
            SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS(
                SELECT 1 FROM {_TABLE} previous
                WHERE previous.conversion_id = NEW.conversion_id
                  AND previous.event_index = NEW.event_index - 1
                  AND previous.run_id = NEW.run_id
                  AND previous.source_path = NEW.source_path
                  AND previous.event_type || '>' || NEW.event_type IN ({allowed}))
                THEN RAISE(ABORT, 'illegal format conversion transition') END;
        END
        """  # nosec B608 # only fixed module literals are interpolated
    )


@atomic_step
def upgrade() -> None:
    _insert_guard((*_BEFORE, *_LATER))


@atomic_step
def downgrade() -> None:
    _insert_guard(_BEFORE)
