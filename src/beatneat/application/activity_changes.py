"""Whether Activity's rows can have changed since they were read (0.8.69).

Reading Activity's rows takes 1 to 3 seconds on a large library. Other programs write to the same
database (the automation server for an AI app or a script), so the desktop asks this first, on a
worker, whenever Activity opens and every few seconds while it is open.

Nearly all rows come from journals that only grow: every table whose primary key is its running
``sequence`` is one, and its newest number says whether anything was added (38 journals together:
0.06 ms with 1.4 million file events). New journals count by themselves. The few other tables the
rows come from change in place or have no running number; each has its own short question. What a
withdrawn approval changes has no cheap answer for a whole library (no index: 0.3 to 3 s with
300,000 songs), so ``still_waiting`` asks only about the approvals that the page shows as waiting.

``tests/unit/application/test_v0869_activity_changes.py`` asks SQLite which tables the rows are
read from, and fails when one of them is not watched here.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from itertools import batched
from typing import Final

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel

type NewestNumbers = tuple[object, ...]

# The tables behind the rows that are no journal with a running ``sequence``: what tells a change.
OTHER_TABLES: Final[dict[str, str]] = {
    # Scans change their row in place.
    "scan_jobs": "SELECT count(*), max(updated_at) FROM scan_jobs",
    # A row shows a server run only once it is interrupted.
    "operation_runs": (
        "SELECT count(*), max(updated_at) FROM operation_runs WHERE status = 'interrupted'"
    ),
    # Without the old tags kept for Undo: up to 8 MB for each song, and never changed. SQLite
    # would read them all to reach ``updated_at`` (1 s for 5,000 songs, each time). And without
    # what the Inbox run keeps for each song on its way: no list shows it.
    "app_settings": (
        "SELECT count(*), max(updated_at) FROM ("
        "SELECT updated_at FROM app_settings WHERE key < 'inbox.' UNION ALL "
        "SELECT updated_at FROM app_settings WHERE key >= 'inbox/' AND key < 'review.tags.' "
        "UNION ALL "
        "SELECT updated_at FROM app_settings WHERE key >= 'review.tags/')"
    ),
    "audio_repair_receipts": (
        "SELECT count(*), max(undone_at), sum(state = 'pending'), sum(state = 'undo_pending'), "
        "sum(projection_pending), sum(backup_path IS NULL) FROM audio_repair_receipts"
    ),
    "bulk_write_runs": "SELECT count(*), max(rowid) FROM bulk_write_runs",
    # Their guards let rows only be added.
    "filename_recovery_events": "SELECT count(*) FROM filename_recovery_events",
    "album_cover_group_members": "SELECT count(*) FROM album_cover_group_members",
    "playlist_additions": "SELECT max(rowid) FROM playlist_additions",
    "playlist_addition_targets": "SELECT count(*) FROM playlist_addition_targets",
    "playlist_addition_results": "SELECT count(*) FROM playlist_addition_results",
    "inbox_folders": "SELECT count(*), max(id) FROM inbox_folders",
    "inbox_arrivals": (
        "SELECT count(*), max(id), max(changed), sum(state = 'working'), sum(state = 'undone') "
        "FROM (SELECT id, changed, state FROM inbox_arrivals ORDER BY id DESC LIMIT 1000)"
    ),
}
# Read for the rows too, and changed only together with a journal (its triggers keep it), or asked
# about by ``still_waiting``.
FOLLOWING_TABLES: Final = frozenset(
    {
        "pending_file_recovery",
        "inventory_records",
        # The journal's sequence tracks the original intent, recovery notices and commits.
        # The immutable plan, receipt and claimed album are fixed with the original intent.
        "album_move_plans",
        "rename_batch_receipts",
        "rename_batch_albums",
        # Saved together with the result of an addition.
        "playlist_addition_songs",
        # Which older choices still count for a song. A takeover of a moved folder and its Undo
        # write their own entry in the journal of Activity at the same time.
        "music_folder_moves",
        "music_folder_move_songs",
    }
)
_PATHS_AT_ONCE: Final = 500


def journals(session: Session) -> tuple[str, ...]:
    """Every table whose primary key is its running ``sequence``, by name."""

    return tuple(
        str(name)
        for (name,) in session.execute(
            text(
                "SELECT tables.name FROM sqlite_master AS tables "
                "JOIN pragma_table_info(tables.name) AS columns "
                "WHERE tables.type = 'table' GROUP BY tables.name "
                "HAVING sum(columns.pk > 0) = 1 "
                "AND max(CASE WHEN columns.pk = 1 THEN columns.name END) = 'sequence' "
                "ORDER BY tables.name"
            )
        )
    )


def newest_numbers(session: Session) -> NewestNumbers:
    """What identifies the state of everything Activity's rows are read from."""

    names = journals(session)
    newest = session.execute(
        text(
            " UNION ALL ".join(
                # The names come from the database's own catalogue.
                f'SELECT {index} AS place, max(sequence) FROM "{name}"'  # nosec B608
                for index, name in enumerate(names)
            )
        )
    ).all()
    others = (tuple(session.execute(text(query)).one()) for query in OTHER_TABLES.values())
    return (names, tuple(sorted(tuple(row) for row in newest)), *others)


def still_waiting(session: Session, paths: Iterable[str]) -> frozenset[str]:
    """Those of ``paths`` whose approval still waits to be applied."""

    keys = {normalize_path(path): path for path in paths}

    def approved() -> Iterator[str]:
        for some in batched(keys, _PATHS_AT_ONCE):
            yield from session.scalars(
                select(InventoryRecordModel.normalized_path).where(
                    InventoryRecordModel.normalized_path.in_(some),
                    InventoryRecordModel.review_state == "approved",
                )
            )

    return frozenset(keys[key] for key in approved())


__all__ = ["OTHER_TABLES", "journals", "newest_numbers", "still_waiting"]
