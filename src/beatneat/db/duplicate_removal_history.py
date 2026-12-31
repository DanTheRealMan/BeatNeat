"""Read completed duplicate removals in pages of whole runs, newest first."""

from dataclasses import dataclass
from datetime import datetime
from pathlib import PureWindowsPath

from sqlalchemy import func, select

from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore, payload_path
from beatneat.db.engine import SessionFactory
from beatneat.db.models import DuplicateRecoveryEventModel as Event

PAGE = 25


@dataclass(frozen=True)
class Removal:
    at: datetime
    songs: tuple[str, ...]
    count: int
    available: dict[str, str]
    recycled: int
    restored: int


def removal_page(factory: SessionFactory, offset: int) -> tuple[list[Removal], bool]:
    """The journal suggests Undo candidates only. Recovery previews every operation anew."""
    run = func.coalesce(
        payload_path("$.details.duplicate_batch_run_id"),
        payload_path("$.details.duplicate_run_id"),
        Event.operation_id,
    )
    where = (
        Event.event_type == "COMPLETED",
        (Event.transaction_kind == "duplicate_remove")
        | (
            (Event.transaction_kind == "library_delete")
            & payload_path("$.details.duplicate_run_id").is_not(None)
        ),
        func.coalesce(payload_path("$.details.artifact"), "") != "companion_file",
    )
    with factory() as session:
        runs = list(
            session.execute(
                select(run, func.max(Event.occurred_at))
                .where(*where)
                .group_by(run)
                .order_by(func.max(Event.sequence).desc())
                .offset(offset)
                .limit(PAGE + 1)
            )
        )
        if not runs:
            return [], False
        grouped: dict[str, dict[str, tuple[str, str]]] = {key: {} for key, _ in runs[:PAGE]}
        for key, operation, path, destination in session.execute(
            select(
                run,
                Event.operation_id,
                payload_path("$.details.path"),
                payload_path("$.details.destination"),
            )
            .where(*where, run.in_(list(grouped)))
            .order_by(Event.sequence)
        ):
            grouped[key][operation] = (str(path or ""), str(destination))
    store = DuplicateRecoveryEventStore(factory)
    available = store.restorable_library_removals(
        (op for members in grouped.values() for op in members), include_duplicates=True
    )
    results = []
    for key, at in runs[:PAGE]:
        members = grouped[key]
        names = tuple(dict.fromkeys(PureWindowsPath(path).stem for path, _ in members.values()))
        results.append(
            Removal(
                at,
                names,
                len(members),
                {op: available[op] for op in members if op in available},
                sum(dest == "windows_recycle_bin" for _, dest in members.values()),
                sum(
                    dest == "managed_recovery" and bool(path) and op not in available
                    for op, (path, dest) in members.items()
                ),
            )
        )
    return results, len(runs) > PAGE
