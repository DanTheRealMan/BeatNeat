"""``library.mood.readings``: the saved mood readings in large pages (0.9.10).

``library.mood.batch.results`` pages the documents of one measurement, 256 at a time, and reads
the whole run again for each page. The Mood tool lists and draws a whole Library, so it reads the
saved readings themselves: one row for each song, with the bands the person confirmed and whether
the file has a mood tag now.
"""

from __future__ import annotations

from dataclasses import fields
from operator import attrgetter
from typing import TYPE_CHECKING, Any, Final

from beatneat.application.gui_yield import pause_for_gui
from beatneat.db.mood_readings import (
    MoodReadingRow,
    count_moods,
    read_moods,
)
from beatneat.db.operation_run_repository import OperationRunRepository
from beatneat.db.tempo_key_batch_repository import MOOD_BATCH_MEASURE
from beatneat.domain.mood_review import MoodReadingsQuery

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

_FIELDS: Final = tuple(field.name for field in fields(MoodReadingRow))
_values: Final = attrgetter(*_FIELDS)


class MoodReadings:
    def __init__(self, service: AutomationService) -> None:
        self.service = service

    def read(self, query: MoodReadingsQuery) -> dict[str, Any]:
        unsure = self.service._settings().mood_review_low_confidence
        with self.service.session_factory() as session:
            if query.run_id is not None:
                run = OperationRunRepository(session.connection()).get(query.run_id)
                if run is None or run.operation != MOOD_BATCH_MEASURE:
                    raise ValueError("Choose a mood measurement run.")
            rows = read_moods(
                session,
                run_id=query.run_id,
                group=query.group,
                after=query.after,
                limit=query.limit + 1,
                unsure=unsure,
            )
            counts = (
                count_moods(
                    session,
                    run_id=query.run_id,
                    unsure=unsure,
                )
                if query.include_counts
                else None
            )
        page = rows[: query.limit]
        return {
            "items": [_item(row) for row in page],
            "next_after": page[-1].place if len(rows) > query.limit else None,
            "counts": counts and counts.groups,
            "left_open": counts
            and {
                "read": counts.read,
                "unread": counts.unread,
                "without_mood": counts.without_mood,
            },
        }


def _item(row: MoodReadingRow) -> dict[str, Any]:
    pause_for_gui()  # The window reads its whole Library this way.
    return dict(zip(_FIELDS, _values(row), strict=True))


__all__ = ["MoodReadings"]
