"""Append-only Plex field copies and read-backs. No database transaction spans a request."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from time import time
from typing import Any, NamedTuple

from sqlalchemy import text

from beatneat.db.engine import SessionFactory
from beatneat.db.repositories import normalize_path

State = tuple[str, bool]


@dataclass(frozen=True)
class Target:
    server: str
    library: str
    kind: str
    item: str
    identity: str


def file_change(factory: SessionFactory, path: Path) -> tuple[str, bool] | None:
    """The latest committed file transaction of this inventory member, via partial indexes."""
    with factory() as session:
        found = session.execute(
            text("""
            SELECT e.operation_id, EXISTS (
                SELECT 1 FROM file_transaction_events u INDEXED BY ix_file_event_undo_parent
                WHERE u.transaction_kind='file_undo' AND u.parent_operation_id=e.operation_id
                AND u.event_type IN ('COMMITTED','RECOVERED_COMMITTED')
            )
            FROM inventory_records i
            CROSS JOIN review_decisions d INDEXED BY ix_review_decisions_record_sequence
            CROSS JOIN file_transaction_events e INDEXED BY ix_file_event_apply_decision_id
            WHERE i.normalized_path=:path AND d.inventory_record_id=i.id
              AND e.transaction_kind='file_apply' AND e.manifest_decision_id=d.id
              AND e.event_type IN ('COMMITTED','RECOVERED_COMMITTED')
            ORDER BY e.sequence DESC LIMIT 1
        """),
            {"path": str(normalize_path(path))},
        ).first()
        return (found[0], bool(found[1])) if found else None


def apply_owner(factory: SessionFactory, path: Path, operation: str) -> str:
    """A path can disqualify a supplied receipt, never supply one."""
    if operation and file_change(factory, path) == (operation, False):
        return operation
    return ""


def start(
    factory: SessionFactory,
    operation: str,
    owner: str,
    target: Target,
    before: Mapping[str, State],
    wanted: Mapping[str, State],
) -> dict[str, int]:
    ids: dict[str, int] = {}
    with factory.begin() as session:
        for field, (value, lock) in wanted.items():
            row = session.execute(
                text("""
                INSERT INTO plex_field_locks
                    (operation_id,owner,server,library,kind,item,identity,field,
                     before_value,before_lock,wanted_value,wanted_lock)
                VALUES (:op,:owner,:server,:library,:kind,:item,:identity,:field,
                        :prior,:locked,:wanted,:lock)
                RETURNING id,before_value,before_lock,wanted_value,wanted_lock
            """),
                dict(
                    vars(target),
                    op=operation,
                    owner=owner,
                    field=field,
                    prior=before[field][0],
                    locked=before[field][1],
                    wanted=value,
                    lock=lock,
                ),
            ).one()
            if tuple(row[1:]) != (*before[field], value, lock):
                raise ValueError("Plex field copy mismatch")
            ids[field] = int(row[0])
    return ids


def observe(
    factory: SessionFactory, ids: Mapping[str, int], phase: str, values: Mapping[str, State]
) -> None:
    with factory.begin() as session:
        session.execute(
            text("""
            INSERT INTO plex_field_lock_checks (id,phase,value,locked,observed)
            VALUES (:id,:phase,:value,:locked,:now)
        """),
            [
                dict(
                    id=number,
                    phase=phase,
                    value=values[field][0],
                    locked=values[field][1],
                    now=int(time()),
                )
                for field, number in ids.items()
            ],
        )


def edits(
    factory: SessionFactory, operation: str, *, by_owner: bool = False
) -> list[dict[str, Any]]:
    # One of two fixed texts; the value goes in as a parameter.
    where = "f.owner=:op AND f.owner<>''" if by_owner else "f.operation_id=:op"
    with factory() as session:
        return [
            dict(row)
            for row in session.execute(
                text(
                    """
            SELECT f.*, c.value AS actual, c.locked AS actual_lock, u.id AS attempted,
              EXISTS (SELECT 1 FROM plex_field_locks n
                      WHERE n.server=f.server AND n.library=f.library AND n.kind=f.kind
                        AND n.item=f.item AND n.field=f.field AND n.id>f.id) AS newer
            FROM plex_field_locks f
            LEFT JOIN plex_field_lock_checks c ON c.id=f.id AND c.phase='read'
            LEFT JOIN plex_field_lock_checks u ON u.id=f.id AND u.phase='undo'
            WHERE """
                    + where  # nosec B608
                    + " ORDER BY f.id DESC"
                ),
                {"op": operation},
            ).mappings()
        ]


def completed_sync(factory: SessionFactory, operation: str) -> bool:
    with factory() as session:
        return bool(
            session.scalar(
                text("""
            SELECT 1 FROM workflow_activity_events e
            WHERE operation_id=:op AND operation_kind='plex_sync' AND event_type<>'STARTED'
            AND EXISTS (SELECT 1 FROM plex_field_locks WHERE operation_id=:op)
        """),
                {"op": operation},
            )
        )


class FieldCopy(NamedTuple):
    item: str
    field: str
    previous: str
    previous_lock: bool
    current: str
    current_lock: bool


def preview(factory: SessionFactory, operation: str) -> tuple[FieldCopy, ...]:
    """Read the full verified scope on Activity's background reader. The dialog pages it."""
    with factory() as session:
        rows = session.execute(
            text("""
            SELECT f.item,f.field,f.before_value,f.before_lock,c.value,c.locked
            FROM plex_field_locks f INDEXED BY plex_fields_operation
            CROSS JOIN plex_field_lock_checks c ON c.id=f.id AND c.phase='read'
            WHERE f.operation_id=:op AND c.value=f.wanted_value AND c.locked=f.wanted_lock
              AND NOT EXISTS (SELECT 1 FROM plex_field_lock_checks u
                              WHERE u.id=f.id AND u.phase='undo')
            ORDER BY f.id
        """),
            {"op": operation},
        )
        return tuple(FieldCopy(*row) for row in rows)


def available(factory: SessionFactory, operations: Sequence[str]) -> dict[str, int]:
    """Verified fields awaiting Undo, zero when uncertain, -1 after verified restoration."""
    if not operations:
        return {}
    import json

    with factory() as session:
        return dict(
            session.execute(
                text("""
            SELECT f.operation_id, CASE
              WHEN count(*)=sum(CASE WHEN r.value=f.before_value AND r.locked=f.before_lock
                                  THEN 1 ELSE 0 END) THEN -1
              ELSE sum(CASE WHEN u.id IS NULL AND c.value=f.wanted_value
                                  AND c.locked=f.wanted_lock THEN 1 ELSE 0 END)
            END FROM json_each(:ids) j
            CROSS JOIN plex_field_locks f INDEXED BY plex_fields_operation
            LEFT JOIN plex_field_lock_checks c ON f.id=c.id AND c.phase='read'
            LEFT JOIN plex_field_lock_checks u ON f.id=u.id AND u.phase='undo'
            LEFT JOIN plex_field_lock_checks r ON f.id=r.id AND r.phase='restored'
            WHERE f.operation_id=j.value GROUP BY f.operation_id
        """),
                {"ids": json.dumps(operations)},
            )
            .tuples()
            .all()
        )
