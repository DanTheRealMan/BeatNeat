"""A frame trim's receipt before its swap; why an original stays in recovery (0.8.64).

Revision ID: 0165_repair_receipt_pending
Revises: 0161_approval_restore_events

**The frame trim's receipt before the swap.** ``audio_repair_receipts`` (0054) had no pending
state, so the truncated-frame trim (``application/truncated_frame_repair``) wrote its receipt only
after the swap. A hard stop in the middle of the swap left the original in two places, the
private ``.{operation}.frame-retired`` folder beside the file and the verified backup, with no
receipt that named either. An Undo's own swap had the same gap. The table gets four columns:

* ``state``: ``pending`` (written before the swap: the trim may or may not have taken the name),
  ``done`` (the trim finished; every row written before this revision), ``rolled_back`` (settled
  without the trim: the original is at its name, or the file the swap moved aside is back there;
  ``undone_at`` is set too, so every reader that skips undone receipts skips it) or
  ``undo_pending`` (an Undo's swap began: the repaired file or the original has the name);
* ``projection_pending``: 1 while the Library row still has to follow the file (its size and time,
  with its evidence) and the backup has to be released after it;
* ``before_modified_time_ns``, ``after_modified_time_ns``: the file's modification times before the
  trim and before its Undo: the Library row keeps its evidence only when it still knows that file.

``uq_audio_repair_receipts_open`` allows one open receipt (``pending`` or ``undo_pending``) per
file.

The trim writes its receipt as ``pending`` before it moves anything and finishes it after the
swap. Start-up recovery ("Recover interrupted work") and Undo resolve a pending receipt from the
receipt's own evidence (both SHA-256 values, the trimmed bytes and where they began): they finish
it, or put the original back, or leave it pending when that proves neither. Readers of finished
repairs read ``state = 'done'`` only.

**A kept original's reason.** When a lossless repair, an MP2 conversion or a RIFF remux cannot
publish its new file (another file took the name) and cannot put the original back either, the
entry stays at ``ORIGINAL_RECOVERED`` for Undo. Nothing was journaled at that point, so the entry
showed no reason. The insert guards of ``audio_repair_events``, ``mp2_container_events`` and
``riff_mp3_repair_events`` (0089, 0078, 0081) now allow ``ORIGINAL_RECOVERED`` to follow itself:
the second event says, in plain words, why the original is still in recovery. Every other guard
(contiguous index, initial state, run and scope) is unchanged.

**A retry always completes.** SQLite runs this DDL outside a transaction, so each step checks
what is already there: a column is added only when missing, and the index and each guard are
dropped (if present) and made again.

**Downgrade.** It refuses while a receipt is open or owes its projection (Undo or the next start
resolves it first): the columns that mark it are what tells it from a finished repair. A
rolled-back receipt changed nothing, so it is deleted (before this revision such a trim left no
receipt at all); the index and the columns are dropped (SQLite 3.35 and later). The three guards
go back to their former transitions; events already journaled stay as they are. Plain SQL only
(SQLite 3.37.2, the portability floor).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text
from sqlalchemy.engine import Connection

# The revision's number, in this one place (a renumber at a merge changes this line, the file's
# name and ``down_revision``); the tests find the revision by its name.
NUMBER = "0165"
NAME = "repair_receipt_pending"
revision = f"{NUMBER}_{NAME}"
down_revision = "0161_approval_restore_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# db/engine.py: no foreign key column changes; the downgrade deletes only rolled-back receipts,
# which nothing references.
FOREIGN_KEY_CHECK_AFTER = False

RECEIPTS = "audio_repair_receipts"
STATES = ("pending", "done", "rolled_back", "undo_pending")
OPEN_INDEX = "uq_audio_repair_receipts_open"
OPEN = "state IN ('pending', 'undo_pending')"
# (column, its definition): added in this order, dropped in the other.
COLUMNS = (
    ("state", f"TEXT NOT NULL DEFAULT 'done' CHECK (state IN ('{"','".join(STATES)}'))"),
    (
        "projection_pending",
        "INTEGER NOT NULL DEFAULT 0 CHECK (projection_pending IN (0, 1))",
    ),
    ("before_modified_time_ns", "INTEGER"),
    ("after_modified_time_ns", "INTEGER"),
)
KEPT = "ORIGINAL_RECOVERED>ORIGINAL_RECOVERED"

# (table, entry column, scope column, label, transitions before this revision)
_JOURNALS: tuple[tuple[str, str, str, str, tuple[str, ...]], ...] = (
    (
        "audio_repair_events",
        "repair_id",
        "source_path",
        "audio repair",
        (
            "STARTED>STAGED",
            "STARTED>FAILED",
            "STAGED>ORIGINAL_RECOVERED",
            "STAGED>FAILED",
            "ORIGINAL_RECOVERED>REPAIRED",
            "ORIGINAL_RECOVERED>FAILED",
            "ORIGINAL_RECOVERED>UNDONE",
            "ORIGINAL_RECOVERED>UNDO_FAILED",
            "REPAIRED>UNDONE",
            "REPAIRED>UNDO_FAILED",
            "UNDO_FAILED>UNDONE",
            "UNDO_FAILED>UNDO_FAILED",
        ),
    ),
    (
        "mp2_container_events",
        "conversion_id",
        "source_path",
        "mp2 container",
        (
            "STARTED>STAGED",
            "STARTED>RENAMED",
            "STARTED>FAILED",
            "STAGED>ORIGINAL_RECOVERED",
            "STAGED>FAILED",
            "ORIGINAL_RECOVERED>CONVERTED",
            "ORIGINAL_RECOVERED>FAILED",
            "ORIGINAL_RECOVERED>UNDONE",
            "CONVERTED>UNDONE",
            "CONVERTED>UNDO_FAILED",
            "RENAMED>UNDONE",
            "RENAMED>UNDO_FAILED",
            "UNDO_FAILED>UNDONE",
            "UNDO_FAILED>UNDO_FAILED",
        ),
    ),
    (
        "riff_mp3_repair_events",
        "repair_id",
        "source_path",
        "riff mp3 repair",
        (
            "STARTED>STAGED",
            "STARTED>FAILED",
            "STAGED>ORIGINAL_RECOVERED",
            "STAGED>FAILED",
            "ORIGINAL_RECOVERED>REPAIRED",
            "ORIGINAL_RECOVERED>FAILED",
            "ORIGINAL_RECOVERED>UNDONE",
            "ORIGINAL_RECOVERED>UNDO_FAILED",
            "REPAIRED>UNDONE",
            "REPAIRED>UNDO_FAILED",
            "UNDO_FAILED>UNDONE",
            "UNDO_FAILED>UNDO_FAILED",
        ),
    ),
)


def _quoted(values: Sequence[str]) -> str:
    return ",".join(f"'{value}'" for value in values)


def _insert_guard(
    table: str, entry: str, scope: str, label: str, transitions: Sequence[str]
) -> None:
    """The journal's insert guard (as 0078, 0081 and 0089 made it) with ``transitions``."""

    op.execute(f"DROP TRIGGER IF EXISTS {table}_insert_guard")
    op.execute(
        f"""
        CREATE TRIGGER {table}_insert_guard
        BEFORE INSERT ON {table}
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN NEW.event_index != COALESCE(
                (SELECT MAX(event_index) + 1 FROM {table} WHERE {entry} = NEW.{entry}), 1)
                THEN RAISE(ABORT, '{label} event index is not contiguous') END;
            SELECT CASE WHEN NEW.event_index = 1 AND NEW.event_type != 'STARTED'
                THEN RAISE(ABORT, '{label} has an invalid initial state') END;
            SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS(
                SELECT 1 FROM {table} previous
                WHERE previous.{entry} = NEW.{entry}
                  AND previous.event_index = NEW.event_index - 1
                  AND previous.run_id = NEW.run_id
                  AND previous.{scope} = NEW.{scope}
                  AND previous.event_type || '>' || NEW.event_type IN ({_quoted(transitions)}))
                THEN RAISE(ABORT, 'illegal {label} transition') END;
        END
        """  # nosec B608 # only fixed module literals are interpolated
    )


def _columns(bind: Connection) -> set[str]:
    return {str(row[1]) for row in bind.exec_driver_sql(f"PRAGMA table_info({RECEIPTS})")}


def upgrade() -> None:
    present = _columns(op.get_bind())
    for name, definition in COLUMNS:
        if name not in present:
            op.execute(f"ALTER TABLE {RECEIPTS} ADD COLUMN {name} {definition}")
    op.execute(f"DROP INDEX IF EXISTS {OPEN_INDEX}")
    op.execute(f"CREATE UNIQUE INDEX {OPEN_INDEX} ON {RECEIPTS} (path) WHERE {OPEN}")
    for table, entry, scope, label, transitions in _JOURNALS:
        _insert_guard(table, entry, scope, label, (*transitions, KEPT))


def refuse_downgrade(bind: Connection) -> None:
    """An open receipt, or one that owes its projection, refuses the downgrade (checked before a
    downgrade's first step too): without its marks it would read as a finished repair whose Undo
    checks the wrong bytes."""

    present = _columns(bind)
    if "state" not in present:
        return
    owed = " OR projection_pending = 1" if "projection_pending" in present else ""
    pending = bind.execute(
        text(f"SELECT count(*) FROM {RECEIPTS} WHERE {OPEN}{owed}")  # nosec B608
    ).scalar_one()
    if pending:
        raise RuntimeError(
            f"{pending} truncated-frame repair(s) stopped in the middle (of their swap, of their "
            "Undo, or before the Library followed) and are not resolved yet. Start MP3 Cleaner "
            "once (Recover interrupted work finishes or undoes them), or Undo them, then "
            "downgrade."
        )


def downgrade() -> None:
    bind = op.get_bind()
    refuse_downgrade(bind)
    for table, entry, scope, label, transitions in _JOURNALS:
        _insert_guard(table, entry, scope, label, transitions)
    op.execute(f"DROP INDEX IF EXISTS {OPEN_INDEX}")
    present = _columns(bind)
    if "state" in present:
        op.execute(f"DELETE FROM {RECEIPTS} WHERE state = 'rolled_back'")  # nosec B608
    for name, _definition in reversed(COLUMNS):
        if name in present:
            op.execute(f"ALTER TABLE {RECEIPTS} DROP COLUMN {name}")
