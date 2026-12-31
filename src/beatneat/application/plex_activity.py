"""How the Activity row of a change of Plex ends when the change itself could not say it (0.9.9).

A change writes a STARTED row before its first request and one end after its last. An error that
nobody expected, or a program that ended in between, left only the STARTED row: Activity showed
"running" for good, and the Tools list went on showing the update before it, as if all were well.
The writer of the database now closes such a row (``close_unfinished_plex_changes`` at its start),
and an update that is broken off closes its own (``UpdateRow``). Nothing is sent to Plex again.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from typing import Final

from sqlalchemy import text

from beatneat.db.engine import SessionFactory
from beatneat.db.workflow_activity_repository import (
    PLEX_RECEIPT,
    WorkflowActivityEvent,
    WorkflowActivityEventStore,
)
from beatneat.logging import diagnostic_event

KIND: Final = "plex_sync"
# 0.9.10: the first words of the row of restored songs that wait until Plex shows them again. The
# next writer goes on with them (``automation/restored_songs_plex``), so a start leaves it open.
RESTORED_VALUES: Final = "Stars and plays for restored songs"

UPDATE_STOPPED: Final = (
    "Plex synchronization stopped before it finished; media files were unchanged."
)
# Closed at the next start: nothing was recorded after the change had started.
UPDATE_UNFINISHED: Final = (
    "Plex synchronization did not finish, and how far it came was not recorded. Plex may have "
    "received some of the changes. Compare again to see what is left."
)
CHANGE_UNFINISHED: Final = (
    "This change of Plex did not finish, and how far it came was not recorded. Plex may have "
    "received some of it. Preview it again to see what is left."
)


# Stands before what happened: BeatNeat can't take back what Plex took over.
NO_UNDO: Final = "No Undo · "


def reached_plex(message: str) -> bool:
    """Whether an update that ended early changed something in Plex, or may have."""

    said = message.casefold()
    return any(words in said for words in ("plex accepted ", "plex may have ", " to plex failed"))


def is_update(event: WorkflowActivityEvent) -> bool:
    """Whether a row of Plex is of Sync to Plex, not of another tool that changes Plex.

    A finished update says "Plex accepted ..."."""

    said = event.message.casefold()
    return event.operation_kind == KIND and (said.startswith("plex accepted ") or "sync" in said)


def newest_plex_events(
    session_factory: SessionFactory, *, limit: int = 200
) -> list[WorkflowActivityEvent]:
    """The recorded steps of changes of Plex, newest first by their time.

    A row that was closed at a later start has the time at which its change started, so it never
    stands before a newer change."""

    events = WorkflowActivityEventStore(session_factory).list_recent(limit=limit)
    return sorted(
        (event for event in events if event.operation_kind == KIND),
        key=lambda event: event.occurred_at,
        reverse=True,
    )


def last_update(session_factory: SessionFactory) -> WorkflowActivityEvent | None:
    """The newest step of the newest update of Sync to Plex: no older one speaks for it."""

    return next(filter(is_update, newest_plex_events(session_factory)), None)


def restored_rows(
    session_factory: SessionFactory, events: Sequence[WorkflowActivityEvent]
) -> set[str]:
    """Identify Activity rows by their journal run, including playlist-only restores."""

    if not events:
        return set()
    with session_factory() as session:
        rows = session.execute(
            text(
                "WITH wanted AS (SELECT value FROM json_each(:ids)) "
                "SELECT run_id, json_extract(payload_document,'$.details.restored') "
                "FROM rename_user_data_events WHERE event_type = 'STARTED' AND run_id IN wanted "
                "UNION SELECT json_extract(payload_document,'$.details.batch_id') AS batch, "
                "json_extract(payload_document,'$.details.restored') "
                "FROM plex_playlist_carry_events WHERE event_type = 'CAPTURED' AND batch IN wanted"
            ),
            {"ids": json.dumps([event.operation_id for event in events])},
        ).all()
    known = {run for run, _ in rows}
    runs = {run for run, restored in rows if restored == 1}
    # Only a legacy Activity row without a surviving journal can need its original wording.
    runs.update(
        e.operation_id
        for e in events
        if e.operation_id not in known and e.message.startswith(RESTORED_VALUES)
    )
    return runs


def close_unfinished_plex_changes(session_factory: SessionFactory) -> int:
    """Close the rows of changes of Plex that never got an end. Only the writer of the database
    may call it, before it changes Plex itself: no other process can then be changing it."""

    store = WorkflowActivityEventStore(session_factory)
    pending = store.unfinished(KIND)
    restores = restored_rows(session_factory, pending)
    events = [event for event in pending if event.operation_id not in restores]
    for event in events:
        store.append(
            operation_kind=event.operation_kind,
            event_type="FAILED",
            source_path=event.source_path,
            message=(
                event.message
                if event.source_path.startswith(PLEX_RECEIPT)
                else UPDATE_UNFINISHED
                if is_update(event)
                else CHANGE_UNFINISHED
            ),
            operation_id=event.operation_id,
            occurred_at=event.occurred_at,
        )
    return len(events)


class UpdateRow:
    """The open row of one update, for an error that the update itself does not record."""

    def __init__(self) -> None:
        self._close: Callable[[], object] | None = None

    def opened(
        self,
        store: WorkflowActivityEventStore,
        *,
        operation_id: str,
        source_path: str,
        received: Callable[[], str],
    ) -> None:
        self._close = lambda: store.append(
            operation_kind=KIND,
            event_type="FAILED",
            source_path=source_path,
            message=UPDATE_STOPPED + received(),
            operation_id=operation_id,
        )

    def broken_off(self, error: Exception) -> None:
        """Close the row after ``error``, unless it has its end (a row takes only one)."""

        if self._close is None:
            return
        try:
            self._close()
        except ValueError:
            return  # the update recorded its end itself
        except (
            Exception
        ) as failure:  # the update's own error matters more; the next start closes it
            diagnostic_event("plex_sync_end_not_recorded", error=type(failure).__name__)
        diagnostic_event("plex_sync_broken_off", error=type(error).__name__)


__all__ = [
    "CHANGE_UNFINISHED",
    "KIND",
    "NO_UNDO",
    "RESTORED_VALUES",
    "UPDATE_STOPPED",
    "UPDATE_UNFINISHED",
    "UpdateRow",
    "close_unfinished_plex_changes",
    "is_update",
    "last_update",
    "newest_plex_events",
    "reached_plex",
]
