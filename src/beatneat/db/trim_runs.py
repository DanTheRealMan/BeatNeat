"""The repairs that Activity lists, by run and cheaply (0.9.1).

The journal ``audio_repair_events`` holds the trims and the other lossless repairs, an entry for
each song. One trim can have hundreds of songs, and the first event of each keeps what the Library
knew of it. So :func:`recent_repairs` finds the newest runs from the index alone, and
:func:`trimmed_songs` reads only each song's newest event.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import batched
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

_BATCH: Final = 400

_RUNS: Final = text(
    """
    SELECT run.run_id, run.newest, began.occurred_at AS began_at,
           json_extract(began.payload_document, '$.details.kind') AS kind
    FROM (SELECT run_id, MIN(sequence) AS first, MAX(sequence) AS newest
          FROM audio_repair_events GROUP BY run_id) AS run
    JOIN audio_repair_events AS began ON began.sequence = run.first
    ORDER BY run.newest DESC
    """
)


@dataclass(frozen=True, slots=True)
class TrimRun:
    run_id: str
    began_at: datetime
    # The number of its newest event: while that stays, nothing about the run has changed.
    newest: int


@dataclass(frozen=True, slots=True)
class TrimmedSong:
    """One song of a trim as its newest event leaves it. ``message`` and ``outcome`` (why it is
    open) are empty for a song that is simply trimmed or undone."""

    entry_id: str
    path: str
    state: str
    at: datetime
    message: str = ""
    outcome: dict[str, Any] = field(default_factory=dict)


def recent_repairs(session: Session, *, kind: str, limit: int) -> tuple[list[TrimRun], list[str]]:
    """The newest ``limit`` runs of ``kind`` (the trim's), and the ids of the newest ``limit``
    entries of other repairs, each newest first. Neither takes room from the other."""

    trims: list[TrimRun] = []
    others: list[str] = []
    for run_id, last, began_at, what in session.execute(_RUNS):
        if what == kind:
            if len(trims) < limit:
                trims.append(TrimRun(str(run_id), _moment(began_at), int(last)))
        elif len(others) < limit:
            others.append(str(run_id))
        if len(trims) == len(others) == limit:
            break
    entries: list[tuple[int, str]] = []
    for batch in batched(others, _BATCH):
        # The newest entries are in the newest runs: each run has at least one.
        entries.extend(
            (int(newest), str(entry))
            for entry, newest in session.execute(
                text(
                    "SELECT repair_id, MAX(sequence) FROM audio_repair_events "  # nosec B608
                    f"WHERE run_id IN ({_names(batch)}) GROUP BY repair_id"
                ),
                _values(batch),
            )
        )
    return trims, [entry for _newest, entry in sorted(entries, reverse=True)[:limit]]


def trimmed_songs(session: Session, run_ids: Sequence[str]) -> dict[str, list[TrimmedSong]]:
    """The songs of each of these runs, in the order the trim took them."""

    found: dict[str, list[TrimmedSong]] = {run_id: [] for run_id in run_ids}
    for batch in batched(run_ids, _BATCH):
        rows = session.execute(
            text(
                "SELECT newest.run_id, newest.repair_id, newest.source_path, newest.event_type, "  # nosec B608
                "newest.occurred_at, CASE WHEN newest.event_type NOT IN ('REPAIRED', 'UNDONE') "
                "THEN newest.payload_document END "
                "FROM (SELECT MIN(sequence) AS first, MAX(sequence) AS last "
                f"FROM audio_repair_events WHERE run_id IN ({_names(batch)}) GROUP BY repair_id) "
                "AS song JOIN audio_repair_events AS newest ON newest.sequence = song.last "
                "ORDER BY song.first"
            ),
            _values(batch),
        )
        for run_id, entry_id, path, state, at, document in rows:
            payload = json.loads(document) if document else {}
            found[str(run_id)].append(
                TrimmedSong(
                    str(entry_id),
                    str(path),
                    str(state),
                    _moment(at),
                    str(payload.get("message") or ""),
                    dict(payload.get("details") or {}),
                )
            )
    return found


def _names(values: Sequence[str]) -> str:
    return ",".join(f":v{number}" for number in range(len(values)))


def _values(values: Sequence[str]) -> dict[str, str]:
    return {f"v{number}": value for number, value in enumerate(values)}


def _moment(value: object) -> datetime:
    moment = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


__all__ = [
    "TrimRun",
    "TrimmedSong",
    "recent_repairs",
    "trimmed_songs",
]
