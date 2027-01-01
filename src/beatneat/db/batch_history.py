"""Read comparable completed batch timings without loading file lists or results."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import text

from beatneat.db.engine import SessionFactory


@dataclass(frozen=True, slots=True)
class BatchTiming:
    tracks: int
    seconds: float
    finished: datetime


def timing(tracks: object, seconds: object, finished: datetime) -> BatchTiming | None:
    if type(tracks) is not int or not 0 < tracks <= 2_147_483_647:
        return None
    if isinstance(seconds, bool) or not isinstance(seconds, int | float):
        return None
    if not 0 < seconds <= 366 * 86400 or not math.isfinite(seconds):
        return None
    return BatchTiming(tracks, float(seconds), finished.astimezone(UTC))


# A completed job's position counts tracks, including those left out. Never
# time a count-only request, a quick MP3 check or an unrelated workshop recipe.
_OPERATIONS = {
    "library.tempo_key.batch.measure": "tempo",
    "library.sound.check": "conversion",
    "library.convert_formats.execute": "conversion",
    "library.leveling.measure": "leveling",
    "library.mood.batch.measure": "mood",
    "library.fingerprint": "fingerprints",
    "library.fingerprint.missing": "fingerprints",
    "library.decode_verify.audit": "decode",
}

_LAST = text("""
    SELECT finished_at, started_at, json_extract(progress_document, '$.done'),
           json_extract(progress_document, '$.elapsed_seconds')
    FROM operation_runs
    WHERE operation = :operation AND status = 'completed' AND finished_at IS NOT NULL
      AND json_valid(arguments_document) AND json_valid(progress_document)
      AND json_type(progress_document, '$.done') = 'integer'
      AND json_extract(progress_document, '$.done') > 0
      AND json_extract(progress_document, '$.done') = json_extract(progress_document, '$.total')
      AND coalesce(json_extract(arguments_document, '$.count_only'), 0) = 0
      AND coalesce(json_extract(arguments_document, '$.mode'), '') <> 'stream_only'
      AND (operation <> 'library.sound.check' OR EXISTS (
          SELECT 1 FROM json_each(arguments_document, '$.request.chain.steps')
          WHERE json_extract(value, '$.step') = 'save'
      ))
    ORDER BY finished_at DESC, run_id DESC LIMIT 1
""")

# Fingerprint selected is a desktop workflow, not an operation run. Pair only
# the two events of the same job. A single file path is never a track count.
_FINGERPRINT = text("""
    SELECT done.occurred_at, start.occurred_at, start.source_path
    FROM workflow_activity_events AS done JOIN workflow_activity_events AS start
        ON start.operation_id = done.operation_id AND start.event_index = 0
    WHERE done.operation_kind = 'research' AND done.event_type = 'COMPLETED'
      AND start.operation_kind = 'research' AND start.event_type = 'STARTED'
      AND start.message LIKE 'Fingerprinting started%'
      AND start.source_path GLOB '[0-9]* selected Library files'
    ORDER BY done.sequence DESC LIMIT 1
""")


def _utc(value: str) -> datetime:
    stamp = datetime.fromisoformat(value)
    return stamp.replace(tzinfo=UTC) if stamp.tzinfo is None else stamp.astimezone(UTC)


def last_batches(
    sessions: SessionFactory, local_decode: BatchTiming | None = None
) -> dict[str, BatchTiming]:
    """Use only counts and times. The local Full decode page keeps its last timing in memory."""
    found: dict[str, BatchTiming] = {}

    def keep(key: str, entry: BatchTiming | None) -> None:
        if entry and (key not in found or entry.finished > found[key].finished):
            found[key] = entry

    keep("decode", local_decode)
    with sessions() as session:
        for operation, key in _OPERATIONS.items():
            row = session.execute(_LAST, {"operation": operation}).first()
            if row:
                end, start, tracks, seconds = row
                finished = _utc(end)
                if not seconds and start:
                    seconds = (finished - _utc(start)).total_seconds()
                keep(key, timing(tracks, seconds, finished))
        row = session.execute(_FINGERPRINT).first()
        if row:
            end, start, scope = row
            count = scope.removesuffix(" selected Library files")
            if count.isascii() and count.isdecimal() and len(count) <= 10:
                finished = _utc(end)
                keep(
                    "fingerprints",
                    timing(int(count), (finished - _utc(start)).total_seconds(), finished),
                )
    return found
