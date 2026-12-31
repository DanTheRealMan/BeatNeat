"""The append-only record behind "Use this file from now on" and its Undo (0.9.10).

``file_comparisons`` keeps one row per track. A decision replaces that row's evidence, so
``file_comparison_decisions`` keeps the earlier evidence, written in the transaction that makes
the new record. An Undo writes the earlier evidence back only while the row still is that
decision's record, and marks the decision in ``file_comparison_undos``, again in one transaction.
The triggers of migration ``0202_file_comparison_decisions`` hold the same rules in the database.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from typing import Any, Final

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from beatneat.db.data_generations import next_generation
from beatneat.db.engine import SessionFactory

PAGE: Final = 128
_READ: Final = 500
_EVIDENCE: Final = (
    "size_bytes",
    "modified_time_ns",
    "sha256",
    "source",
    "recorded_at_ns",
    "audio_sha256",
    "audio_version",
    "audio_at_ns",
    "outcome",
    "checked_at_ns",
)
_COLUMNS: Final = (
    "run_id",
    "inventory_record_id",
    "path",
    "size_bytes",
    "modified_time_ns",
    "sha256",
    "decided_at_ns",
    *(f"earlier_{name}" for name in _EVIDENCE),
)
# Only the fixed column names above are put into these statements.
_EARLIER = text(
    f"SELECT inventory_record_id,{','.join(_EVIDENCE)} FROM file_comparisons "  # nosec B608
    "WHERE inventory_record_id IN :ids"
).bindparams(bindparam("ids", expanding=True))
_INSERT = text(
    f"INSERT INTO file_comparison_decisions({','.join(_COLUMNS)}) "  # nosec B608
    f"VALUES ({','.join(':' + name for name in _COLUMNS)})"
)
_SELECT = """
SELECT d.decision_id, d.run_id, d.inventory_record_id, d.path AS decided_path,
    d.decided_at_ns, d.earlier_outcome, d.size_bytes, d.modified_time_ns, u.undo_id,
    i.path AS path, i.size_bytes AS scan_size, i.modified_time_ns AS scan_time, i.status,
    c.generation,
    c.source='accepted' AND c.sha256=d.sha256 AND c.recorded_at_ns=d.decided_at_ns AS stands,
    c.outcome
FROM file_comparison_decisions d
LEFT JOIN file_comparison_undos u ON u.decision_id=d.decision_id
LEFT JOIN inventory_records i ON i.id=d.inventory_record_id
LEFT JOIN file_comparisons c ON c.inventory_record_id=d.inventory_record_id
"""
_RUN = text(
    _SELECT  # nosec B608
    + "WHERE d.run_id=:run AND d.decision_id>:after ORDER BY d.decision_id LIMIT :limit"
)
_CHOSEN = text(
    _SELECT  # nosec B608
    + "WHERE d.decision_id IN :ids AND d.decision_id>:after ORDER BY d.decision_id"
).bindparams(bindparam("ids", expanding=True))
_RESTORE = text(
    "UPDATE file_comparisons SET ("  # nosec B608
    + ",".join(_EVIDENCE)
    + """,observed_size,observed_mtime_ns,observed_sha256,last_problem,generation)=(
    SELECT """
    + ",".join(f"d.earlier_{name}" for name in _EVIDENCE)
    + """,d.size_bytes,d.modified_time_ns,d.sha256,NULL,:generation
    FROM file_comparison_decisions d WHERE d.decision_id=:decision)
WHERE inventory_record_id=:track AND generation=:previous
    AND source='accepted' AND outcome IN ('accepted','same')
    AND EXISTS (
        SELECT 1 FROM file_comparison_decisions d
        JOIN inventory_records i ON i.id=d.inventory_record_id
        WHERE d.decision_id=:decision
            AND file_comparisons.inventory_record_id=d.inventory_record_id
            AND file_comparisons.sha256=d.sha256
            AND file_comparisons.recorded_at_ns=d.decided_at_ns
            AND i.size_bytes=d.size_bytes AND i.modified_time_ns=d.modified_time_ns
            AND i.status!='unavailable'
    )
"""
)


def earlier(session: Session, ids: Sequence[int]) -> dict[int, dict[str, Any]]:
    """The records that the next save replaces, read in the same write transaction."""

    if not ids:
        return {}
    rows = session.execute(_EARLIER, {"ids": list(ids)}).mappings()
    return {int(row["inventory_record_id"]): dict(row) for row in rows}


def record(
    session: Session,
    run_id: str,
    accepted: Sequence[Mapping[str, Any]],
    before: Mapping[int, Mapping[str, Any]],
) -> None:
    """Keep what each accepted file's new record replaced."""

    if accepted:
        session.execute(
            _INSERT,
            [
                {
                    "run_id": run_id,
                    "inventory_record_id": row["inventory_record_id"],
                    "path": row["path"],
                    "size_bytes": row["size_bytes"],
                    "modified_time_ns": row["modified_time_ns"],
                    "sha256": row["sha256"],
                    "decided_at_ns": row["recorded_at_ns"],
                    **{
                        f"earlier_{name}": before[row["inventory_record_id"]][name]
                        for name in _EVIDENCE
                    },
                }
                for row in accepted
            ],
        )


def decisions(
    factory: SessionFactory, *, run_id: str | None = None, ids: Sequence[int] = ()
) -> Iterator[list[dict[str, Any]]]:
    """A run's decisions, or the chosen ones, with their record now, in pages. No session stays
    open between two pages."""

    after = 0
    while True:
        with factory() as session:
            if run_id is not None:
                rows = session.execute(_RUN, {"run": run_id, "after": after, "limit": _READ})
            else:
                rows = session.execute(_CHOSEN, {"ids": list(ids), "after": after})
            page = [dict(row) for row in rows.mappings()]
        if page:
            yield page
            after = int(page[-1]["decision_id"])
        if run_id is None or len(page) < _READ:
            return


def latest(factory: SessionFactory) -> dict[str, Any] | None:
    """The newest run of decisions with how many of them were not undone."""

    with factory() as session:
        newest = session.execute(
            text(
                "SELECT run_id,decided_at_ns FROM file_comparison_decisions "
                "ORDER BY decision_id DESC LIMIT 1"
            )
        ).first()
        if newest is None:
            return None
        # Two short counts: a run can hold every track of the Library, its Undos are few.
        made, first = session.execute(
            text(
                "SELECT count(*),min(decision_id) FROM file_comparison_decisions WHERE run_id=:run"
            ),
            {"run": newest[0]},
        ).one()
        undone = session.scalar(
            text(
                "SELECT count(*) FROM file_comparison_undos u "
                "CROSS JOIN file_comparison_decisions d ON d.decision_id=u.decision_id "
                "WHERE u.decision_id>=:first AND d.run_id=:run"
            ),
            {"run": newest[0], "first": first},
        )
    count = int(made) - int(undone or 0)
    return (
        {"run_id": str(newest[0]), "decided_at_ns": int(newest[1]), "count": count}
        if count
        else None
    )


def made(factory: SessionFactory, records: Mapping[int, int]) -> dict[int, int]:
    """The decision behind each accepted record: track id and date to the decision's id."""

    if not records:
        return {}
    with factory() as session:
        rows = session.execute(
            text(
                "SELECT inventory_record_id,decided_at_ns,decision_id "
                "FROM file_comparison_decisions WHERE inventory_record_id IN :ids"
            ).bindparams(bindparam("ids", expanding=True)),
            {"ids": list(records)},
        )
        return {
            int(track): int(decision) for track, at, decision in rows if records.get(track) == at
        }


def undo(
    session: Session, undo_id: str, chosen: Sequence[Mapping[str, Any]], now_ns: int
) -> set[int]:
    """Bring the earlier records of these decisions (rows of :func:`decisions`) back. Returns
    the ids of those undone; the caller holds the write transaction. A record that changed since
    it was read stays."""

    if not chosen:
        return set()
    generation = next_generation(session, "comparison_saves")
    done: set[int] = set()
    connection = session.connection()
    for row in chosen:
        decision = int(row["decision_id"])
        changed = connection.execute(
            _RESTORE,
            {
                "decision": decision,
                "track": row["inventory_record_id"],
                "previous": row["generation"],
                "generation": generation,
            },
        )
        if changed.rowcount == 1:
            connection.execute(
                text(
                    "INSERT INTO file_comparison_undos(decision_id,undo_id,undone_at_ns) "
                    "VALUES (:decision,:undo,:now)"
                ),
                {"decision": decision, "undo": undo_id, "now": now_ns},
            )
            done.add(decision)
    return done
