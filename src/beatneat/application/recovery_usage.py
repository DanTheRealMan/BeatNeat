"""When a recovery-folder measurement still describes the folder (0.7.74).

The desktop measures Settings > Safety > Backup usage in a background task
(``recovery_capacity.measure_recovery_usage``) instead of walking the folder on the GUI thread.
A measurement is *current* only while nothing could have changed the folder since its walk
began: the same folder, at most :data:`CURRENT_FOR_SECONDS` old, and the same
:func:`recovery_journal_mark`. Every write that puts a file in the recovery folder (metadata,
cover, bulk, rename, duplicate and folder-art removals, lossless conversions, frame repairs)
records its intent in one of these journals first, in the shared database, whichever process
writes; the mark is each journal's highest row id, taken before the walk.

The desktop uses a current measurement only to refuse early (before a confirmation) and shows
any measurement with its state; it never lets a write through on a measurement. Every write
still measures the folder itself in its worker, before it changes anything, exactly as before.
"""

from __future__ import annotations

from typing import Final

from sqlalchemy import Integer, Select, func, literal_column, select, table
from sqlalchemy.exc import SQLAlchemyError

from beatneat.application.recovery_capacity import (
    MEASUREMENT_CURRENT_SECONDS,
    RecoveryUsageMeasurement,
)
from beatneat.db.engine import SessionFactory

# 0.8.63: defined beside the walk, which stands Settings' measurement on a current walk.
CURRENT_FOR_SECONDS: Final = MEASUREMENT_CURRENT_SECONDS
RECOVERY_JOURNALS: Final = (
    "file_transaction_events",
    "artwork_transaction_events",
    "bulk_file_transaction_events",
    "filename_rename_events",
    "companion_creation_events",
    "duplicate_recovery_events",
    "lossless_conversion_events",
    "format_conversion_events",
    # 0.7.97 part B: converted MP2 originals and undone MP3s go to recovery.
    "mp2_container_events",
    # 0.8.1: remuxed RIFF-wrapped MP3 originals go to recovery.
    "riff_mp3_repair_events",
    "audio_repair_receipts",
    "workflow_activity_events",
    # 0.8.63 (T1005 finding 7): three journals whose writers keep copies in the recovery folder
    # were missing: the lossless audio repairs (MP3 duration header, FLAC rebuild, audio from a
    # backup copy, the MP4 container repair: the original goes to recovery), Plex sidecars
    # (plex-nfo/) and artist images (artist-images/). Every other writer that keeps copies there
    # journals through one of the tables above (tag, path, cover, lyrics, credits, tempo,
    # leveling and conversion writes; duplicate and folder-art removals).
    "audio_repair_events",
    "plex_nfo_events",
    "artist_image_events",
)


def recovery_journal_mark(session_factory: SessionFactory) -> tuple[int, ...]:
    """Each recovery-writing journal's highest row id (-1: the journal could not be read)."""

    values: list[int] = []
    with session_factory() as session:
        for name in RECOVERY_JOURNALS:
            highest = func.coalesce(func.max(literal_column("rowid", Integer)), 0)
            statement: Select[tuple[int]] = select(highest).select_from(table(name))
            try:
                values.append(int(session.execute(statement).scalar_one()))
            except SQLAlchemyError:
                session.rollback()
                values.append(-1)
    return tuple(values)


def measurement_is_current(
    measurement: RecoveryUsageMeasurement | None,
    *,
    root_key: str,
    journal_mark: tuple[int, ...],
    now: float | None = None,
) -> bool:
    """Whether ``measurement`` provably still describes the folder ``root_key`` names."""

    return bool(
        measurement is not None
        and measurement.root_key == root_key
        and measurement.journal_mark is not None
        and -1 not in measurement.journal_mark
        and measurement.journal_mark == journal_mark
        and 0 <= measurement.age_seconds(now) <= CURRENT_FOR_SECONDS
    )


__all__ = [
    "CURRENT_FOR_SECONDS",
    "RECOVERY_JOURNALS",
    "measurement_is_current",
    "recovery_journal_mark",
]
