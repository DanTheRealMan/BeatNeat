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
class RemovedFile:
    operation: str
    path: str
    destination: str
    size: int | None
    recovery_path: str
    digest: str
    restored_at: datetime | None


@dataclass(frozen=True)
class Removal:
    at: datetime
    songs: tuple[str, ...]
    count: int
    available: dict[str, str]
    recycled: int
    restored: int
    files: tuple[RemovedFile, ...] = ()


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
        grouped: dict[str, list[RemovedFile]] = {key: [] for key, _ in runs[:PAGE]}
        operations = select(Event.operation_id).where(*where, run.in_(list(grouped)))
        parent = payload_path("$.details.parent_operation_id")
        restored: dict[str, datetime] = dict(
            session.execute(
                select(parent, func.max(Event.occurred_at))
                .where(
                    Event.transaction_kind == "duplicate_restore",
                    Event.event_type == "COMPLETED",
                    parent.in_(operations),
                )
                .group_by(parent)
            )
            .tuples()
            .all()
        )
        for key, operation, path, destination, size, recovery, digest in session.execute(
            select(
                run,
                Event.operation_id,
                payload_path("$.details.path"),
                payload_path("$.details.destination"),
                payload_path("$.details.size_bytes"),
                payload_path("$.details.recovery_path"),
                payload_path("$.details.recovery_sha256"),
            )
            .where(*where, run.in_(list(grouped)))
            .order_by(Event.sequence)
        ):
            grouped[key].append(
                RemovedFile(
                    operation,
                    str(path or ""),
                    str(destination or ""),
                    size if isinstance(size, int) and size >= 0 else None,
                    str(recovery or ""),
                    str(digest or ""),
                    restored.get(operation),
                )
            )
    candidates = DuplicateRecoveryEventStore(factory).restorable_library_removals(
        (f.operation for members in grouped.values() for f in members), include_duplicates=True
    )
    results = []
    for key, at in runs[:PAGE]:
        files = tuple(grouped[key])
        names = tuple(dict.fromkeys(PureWindowsPath(f.path).stem for f in files))
        results.append(
            Removal(
                at,
                names,
                len(files),
                {
                    f.operation: f.path
                    for f in files
                    if f.operation in candidates and not f.restored_at
                },
                sum(f.destination == "windows_recycle_bin" and not f.restored_at for f in files),
                sum(f.restored_at is not None for f in files),
                files,
            )
        )
    return results, len(runs) > PAGE
