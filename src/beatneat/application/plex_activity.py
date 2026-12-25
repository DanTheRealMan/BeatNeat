"""How the Activity row of a change of Plex ends when the change itself could not say it (0.9.9).

A change writes a STARTED row before its first request and one end after its last. An error that
nobody expected, or a program that ended in between, left only the STARTED row: Activity showed
"running" for good, and the Tools list went on showing the update before it, as if all were well.
The writer of the database now closes such a row (``close_unfinished_plex_changes`` at its start),
and an update that is broken off closes its own (``UpdateRow``). Nothing is sent to Plex again.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from beatneat.db.engine import SessionFactory
from beatneat.db.workflow_activity_repository import (
    WorkflowActivityEvent,
    WorkflowActivityEventStore,
)
from beatneat.logging import diagnostic_event

KIND: Final = "plex_sync"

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


def close_unfinished_plex_changes(session_factory: SessionFactory) -> int:
    """Close the rows of changes of Plex that never got an end. Only the writer of the database
    may call it, before it changes Plex itself: no other process can then be changing it."""

    store = WorkflowActivityEventStore(session_factory)
    events = store.unfinished(KIND)
    for event in events:
        store.append(
            operation_kind=event.operation_kind,
            event_type="FAILED",
            source_path=event.source_path,
            message=UPDATE_UNFINISHED if is_update(event) else CHANGE_UNFINISHED,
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
    "UPDATE_STOPPED",
    "UPDATE_UNFINISHED",
    "UpdateRow",
    "close_unfinished_plex_changes",
    "is_update",
    "last_update",
    "newest_plex_events",
]
