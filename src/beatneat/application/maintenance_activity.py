"""Append a desktop maintenance job's lifecycle to Activity and diagnostics."""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import cast
from uuid import NAMESPACE_URL, uuid4, uuid5

from sqlalchemy.exc import SQLAlchemyError

from beatneat.db.engine import SessionFactory
from beatneat.db.workflow_activity_repository import (
    WorkflowActivityEventStore,
    WorkflowEventType,
)
from beatneat.logging import diagnostic_event

MAINTENANCE_SCOPE = "Maintenance · "
RECORD_MAINTENANCE_ACTIVITY = "maintenance.activity.record"
INTERRUPTED_MAINTENANCE = "Interrupted - the result was not recorded; see Settings"

type RemoteActivityRecorder = Callable[[str, WorkflowEventType, str], bool]


def record_reported_maintenance_event(
    session_factory: SessionFactory, operation_id: str, scope: str, event: str, message: str
) -> dict[str, bool]:
    """Append a client-reported outcome under its own workflow ID namespace."""

    if len(operation_id) != 32 or any(char not in "0123456789abcdef" for char in operation_id):
        raise ValueError("Maintenance activity ID must be 32 lowercase hexadecimal characters.")
    if event not in {"STARTED", "COMPLETED", "FAILED", "CANCELLED", "BLOCKED"}:
        raise ValueError("Unknown maintenance activity event.")
    if not scope.strip() or len(scope) > 4096 or not message.strip() or len(message) > 4096:
        raise ValueError("Maintenance activity needs a scope and message of up to 4096 characters.")
    scoped_id = uuid5(NAMESPACE_URL, f"mp3-cleaner:reported-maintenance:{operation_id}").hex
    _append(session_factory, scoped_id, scope, cast(WorkflowEventType, event), message)
    return {"recorded": True}


def recover_reported_maintenance_events(session_factory: SessionFactory) -> int:
    """Settle outcomes that a previous server writer could no longer receive."""
    store = WorkflowActivityEventStore(session_factory)
    events = store.unfinished_reported_tools(MAINTENANCE_SCOPE)
    for event in events:
        store.append(
            operation_kind=event.operation_kind,
            event_type="FAILED",
            source_path=event.source_path,
            message=INTERRUPTED_MAINTENANCE,
            operation_id=event.operation_id,
        )
    return len(events)


def _append(
    session_factory: SessionFactory,
    operation_id: str,
    scope: str,
    event: WorkflowEventType,
    message: str,
) -> None:
    WorkflowActivityEventStore(session_factory).append(
        operation_kind="tool_run",
        event_type=event,
        source_path=f"{MAINTENANCE_SCOPE}{scope}",
        message=message,
        operation_id=operation_id,
    )


@dataclass(frozen=True, slots=True)
class MaintenanceActivity:
    session_factory: SessionFactory | None
    title: str
    scope: str
    operation_id: str = field(default_factory=lambda: uuid4().hex)
    remote_record: RemoteActivityRecorder | None = None

    def run[R](
        self,
        work: Callable[[], R],
        outcome: Callable[[R], tuple[WorkflowEventType, str]],
    ) -> R:
        """Record a worker's outcome alongside its existing result or error."""
        self.record("STARTED")
        try:
            result = work()
        except Exception as exc:
            self.record("FAILED", str(exc) or type(exc).__name__)
            raise
        self.record(*outcome(result))
        return result

    def record(self, event: WorkflowEventType, detail: str = "") -> bool:
        diagnostic_event(
            "desktop_maintenance",
            operation_id=self.operation_id,
            action=self.title,
            event_type=event,
            message=detail,
        )
        message = detail or self.title
        if self.session_factory is not None:
            try:
                _append(self.session_factory, self.operation_id, self.scope, event, message)
            except (SQLAlchemyError, ValueError):
                pass
            else:
                return True
        elif self.remote_record is not None and self.remote_record(
            self.operation_id, event, message
        ):
            return True
        # Activity is evidence. A locked or read-only inventory may still be backed up.
        if self.session_factory is not None or self.remote_record is not None:
            diagnostic_event(
                "desktop_maintenance_activity_unavailable",
                operation_id=self.operation_id,
                event_type=event,
            )
        return False
