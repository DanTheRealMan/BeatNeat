"""Which committed Apply an Undo may still reverse, from a journal's columns (0.7.74).

The desktop restores its restart-safe Undo at every start from the newest committed Apply that
no live Undo consumed. Until 0.7.74 each event store loaded every event of its journal whole
(payloads included) to decide that: a large production journal spent 17-24 s on about 440,000
file events and 9-12 s on about 380,000 cover events at each start. The rule itself is unchanged and
lives here once; the stores read five columns of each event and load only the chosen one.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Final

COMMITTED_APPLY_EVENTS: Final = frozenset({"COMMITTED", "RECOVERED_COMMITTED"})

# (sequence, operation_id, parent_operation_id, transaction_kind, event_type)
type JournalHead = tuple[int, str, str | None, str, str]


def latest_undoable_sequence(
    rows: Iterable[JournalHead],
    *,
    apply_kind: str,
    undo_kind: str,
    failed_undo_events: frozenset[str],
) -> int | None:
    """The sequence of the newest undoable Apply event, ``None`` when there is none.

    ``rows`` are a journal's events in ascending sequence. Each operation's latest event
    decides its state: an Apply is undoable when its latest event commits it and no Undo whose
    latest event is not one of ``failed_undo_events`` names it as its parent.
    """

    latest: dict[str, JournalHead] = {}
    for row in rows:
        latest[row[1]] = row
    consumed = {
        parent
        for _sequence, _operation, parent, kind, event_type in latest.values()
        if kind == undo_kind and parent is not None and event_type not in failed_undo_events
    }
    eligible = [
        sequence
        for sequence, operation, _parent, kind, event_type in latest.values()
        if kind == apply_kind and event_type in COMMITTED_APPLY_EVENTS and operation not in consumed
    ]
    return max(eligible) if eligible else None


def newest_undoable_sequence(
    rows_newest_first: Iterable[JournalHead],
    *,
    apply_kind: str,
    undo_kind: str,
    apply_events: frozenset[str] = COMMITTED_APPLY_EVENTS,
    undo_consumes: Callable[[str], bool],
    consuming_undo_elsewhere: Callable[[str], bool] | None = None,
) -> int | None:
    """``latest_undoable_sequence``'s answer from the newest events back, stopping early.

    0.8.9 (Activity and Tools): Activity, Home and ``history.recent_changes`` only need to know
    which Apply each journal's Undo would reverse; reading every event of a large journal for that
    took seconds. ``rows_newest_first`` are the journal's events in descending sequence (a lazy
    iterable: it is read only as far as needed). An operation's first row seen is its latest
    event. An Undo is created from its committed Apply parent, so every event of an Undo naming
    an Apply comes after the Apply's latest event: when the walk reaches an Apply whose latest
    event commits it, every Undo of it has been seen. ``consuming_undo_elsewhere`` (an Apply's
    operation id -> whether an Undo whose latest event consumes it exists anywhere in the
    journal) double-checks each candidate, so the answer stays exact even if that order were
    ever broken. ``undo_consumes`` says which latest Undo event consumes its Apply.
    """

    seen: set[str] = set()
    consumed: set[str] = set()
    for sequence, operation, parent, kind, event_type in rows_newest_first:
        if operation in seen:
            continue
        seen.add(operation)
        if kind == undo_kind:
            if parent is not None and undo_consumes(event_type):
                consumed.add(parent)
            continue
        if kind != apply_kind or event_type not in apply_events or operation in consumed:
            continue
        if consuming_undo_elsewhere is not None and consuming_undo_elsewhere(operation):
            consumed.add(operation)
            continue
        return int(sequence)
    return None


__all__ = [
    "COMMITTED_APPLY_EVENTS",
    "JournalHead",
    "latest_undoable_sequence",
    "newest_undoable_sequence",
]
