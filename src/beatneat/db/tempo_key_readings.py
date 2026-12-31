"""Read the saved BPM and key readings of one measurement, thousands at a time (0.9.10).

``tempo_key_batch_repository.py`` writes the readings and gives small pages of them to other
programs. This module only reads: the BPM and key tool sorts every reading into its groups.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from sqlalchemy import text

from beatneat.db.engine import SessionFactory

_COLUMNS: Final = (
    "SELECT track.ordinal, track.measurement_document, song.id IS NOT NULL, "
    "track.size_bytes = 0, song.status = 'error' AND song.fingerprint_state <> 'ready', "
    "CASE WHEN song.fingerprint_state = 'failed' THEN song.fingerprint_failure_kind END "
)
# The Library row of the exact file that was measured. Without one the file changed or left.
_SONG: Final = (
    "LEFT JOIN inventory_records AS song ON song.id = track.inventory_id "
    "AND song.normalized_path = track.normalized_path "
    "AND song.size_bytes = track.size_bytes "
    "AND song.modified_time_ns = track.modified_time_ns "
    "AND song.status NOT IN ('missing', 'unavailable') "
)


@dataclass(frozen=True, slots=True)
class SavedReading:
    """One reading. ``place`` is its position in the measurement and ``current`` says that the
    Library still has the measured file. The rest explains why a file could not be read."""

    place: int
    document: str
    current: bool
    empty: bool
    scan_failed: bool
    fingerprint_failure_kind: str | None


class TempoKeyReadings:
    """The readings of one measurement."""

    def __init__(self, sessions: SessionFactory, run_id: str) -> None:
        self._sessions = sessions
        self._run_id = run_id

    def after(self, place: int, *, limit: int) -> list[SavedReading]:
        """The next readings after ``place``, in the order of the measurement."""

        return self._read(
            "FROM tempo_key_batch_tracks AS track "
            f"{_SONG}WHERE track.run_id = :run AND track.ordinal > :after "
            "AND track.outcome IS NOT NULL ORDER BY track.ordinal LIMIT :limit",
            after=place,
            limit=limit,
        )

    def page(self, *, offset: int, limit: int) -> list[SavedReading]:
        """What a running measurement has read so far."""

        return self._read(
            "FROM tempo_key_batch_tracks AS track "
            f"{_SONG}WHERE track.run_id = :run AND track.outcome IS NOT NULL "
            "ORDER BY track.ordinal LIMIT :limit OFFSET :offset",
            offset=offset,
            limit=limit,
        )

    def at(self, places: Sequence[int]) -> list[SavedReading]:
        """Exactly these readings, in this order."""

        found = self._read(
            "FROM json_each(:places) AS wanted CROSS JOIN tempo_key_batch_tracks AS track "
            f"ON track.run_id = :run AND track.ordinal = wanted.value {_SONG}"
            "WHERE track.outcome IS NOT NULL ORDER BY wanted.key",
            places=json.dumps(list(places)),
        )
        return found

    def _read(self, source: str, **values: object) -> list[SavedReading]:
        with self._sessions() as session:
            rows = session.execute(text(_COLUMNS + source), {"run": self._run_id, **values})
            return [
                SavedReading(place, document or "{}", bool(current), bool(empty), bool(bad), kind)
                for place, document, current, empty, bad, kind in rows
            ]


__all__ = ["SavedReading", "TempoKeyReadings"]
