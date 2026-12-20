"""Read failed checkpoints by event type, excluding any later step before opening files."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Final

from sqlalchemy import text

from beatneat.db.duplicate_recovery_repository import _path_key
from beatneat.db.engine import SessionFactory


@dataclass(frozen=True, slots=True)
class FailedHead:
    family: str
    operation_id: str
    sequence: int


# A routine refusal before staging has no verified result to look for. For each possible
# failure, check for a successor by the journal's unique (operation, event_index) key.
# Avoid grouping all successful operations or joining against the song and tag histories.
_HEADS: Final = text("""
    SELECT 'format', f.conversion_id, f.sequence, NULL
    FROM format_conversion_events f
    WHERE f.event_type IN ('RECOVERY_REQUIRED', 'UNDO_FAILED', 'FAILED')
      AND (f.event_type != 'FAILED' OR f.event_index > 2)
      AND NOT EXISTS (
          SELECT 1 FROM format_conversion_events n
          WHERE n.conversion_id = f.conversion_id AND n.event_index > f.event_index
      )
    UNION ALL
    SELECT 'lossless', l.operation_id, l.sequence, NULL
    FROM lossless_conversion_events l
    WHERE l.event_type IN ('UNDO_FAILED', 'FAILED')
      AND (l.event_type != 'FAILED' OR l.event_index > 2)
      AND NOT EXISTS (
          SELECT 1 FROM lossless_conversion_events n
          WHERE n.operation_id = l.operation_id AND n.event_index > l.event_index
      )
    UNION ALL
    SELECT 'companion', c.operation_id, c.sequence, NULL
    FROM companion_creation_events c
    WHERE c.event_type = 'RECOVERY_REQUIRED'
      AND NOT EXISTS (
          SELECT 1 FROM companion_creation_events n
          WHERE n.operation_id = c.operation_id AND n.event_index > c.event_index
      )
    UNION ALL
    SELECT 'removal', r.operation_id, r.sequence, json_extract(r.payload_document, '$.source_path')
    FROM duplicate_recovery_events r
    JOIN duplicate_recovery_events first
      ON first.operation_id = r.operation_id AND first.event_index = 1
    WHERE r.event_type = 'FAILED'
      AND NOT EXISTS (
          SELECT 1 FROM duplicate_recovery_events n
          WHERE n.operation_id = r.operation_id AND n.event_index > r.event_index
      )
      AND (json_extract(first.payload_document, '$.details.managed_removal_intent') = 1
           OR json_extract(first.payload_document, '$.details.artifact') = 'companion_file'
           OR json_extract(r.payload_document, '$.details.recovery_attention') = 1
           OR (r.transaction_kind = 'duplicate_restore'
               AND json_type(r.payload_document, '$.details.parent_operation_id') = 'text'))
      AND NOT EXISTS (
          SELECT 1 FROM duplicate_recovery_events n
          WHERE n.transaction_kind IN ('library_delete', 'duplicate_remove', 'duplicate_restore')
            AND n.event_type = 'COMPLETED'
            AND json_extract(n.payload_document, '$.source_path')
                = json_extract(r.payload_document, '$.source_path')
            AND n.sequence > r.sequence
      )
""")


# As in DuplicateRecoveryEventStore.completed_for_source, check alternate spellings only
# for paths with no exact match. Make one pass over later completions for all such paths.
_LATER: Final = text("""
    SELECT sequence, json_extract(payload_document, '$.source_path')
    FROM duplicate_recovery_events
    WHERE event_type = 'COMPLETED' AND sequence > :after
      AND transaction_kind IN ('library_delete', 'duplicate_remove', 'duplicate_restore')
    ORDER BY sequence DESC
""")


def failed_heads(
    factory: SessionFactory, *, check_stop: Callable[[], None]
) -> Iterator[FailedHead]:
    """Release the database connection before checking any potentially remote files."""
    check_stop()
    latest: dict[str, int] = {}
    with factory() as session:
        rows = session.execute(_HEADS).all()
        paths = {
            sequence: _path_key(source)
            for _, _, sequence, source in rows
            if isinstance(source, str)
        }
        if paths:
            pending = set(paths.values())
            for sequence, source in session.execute(_LATER, {"after": min(paths)}):
                check_stop()
                if isinstance(source, str) and (key := _path_key(source)) in pending:
                    latest[key] = sequence
                    pending.remove(key)
                    if not pending:
                        break
    for family, operation, sequence, _ in rows:
        check_stop()
        if family == "removal" and latest.get(paths.get(sequence, ""), 0) > sequence:
            continue
        yield FailedHead(family, operation, sequence)


def count_earlier_failures(
    factory: SessionFactory, *, cancelled: Callable[[], bool]
) -> dict[str, int]:
    """Server status counts outstanding operations from the journals alone."""

    def check_stop() -> None:
        if cancelled():
            raise InterruptedError

    counts = {"conversion": 0, "companion": 0, "removal": 0}
    for head in failed_heads(factory, check_stop=check_stop):
        kind = "conversion" if head.family in ("format", "lossless") else head.family
        counts[kind] += 1
    return counts
