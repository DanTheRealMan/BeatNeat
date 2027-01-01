"""Sealed whole-library Rename pages. A receipt records intent, never permission to move."""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Iterator
from typing import Any
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.orm import Session

from beatneat.db.engine import SessionFactory

STALE = "This Rename preview changed, expired or was already confirmed. Preview again."
type Document = dict[str, Any]


def encode(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(document: str) -> str:
    return hashlib.sha256(document.encode()).hexdigest()


def _choice(header: str, copies: bool) -> str:
    return digest(("copies:" if copies else "normal:") + header)


def save(
    factory: SessionFactory, summary: Document, scope: Document, pages: list[Document], days: int
) -> Document:
    expires = int(time.time()) + days * 86400
    documents = [encode(page) for page in pages]
    header = encode(
        {
            "nonce": uuid4().hex,
            "expires": expires,
            "scope": scope,
            "summary": summary,
            "count": len(pages),
            "pages": [
                [digest(document), page["counts"]]
                for page, document in zip(pages, documents, strict=True)
            ],
        }
    )
    preview_id = digest(header)
    changes = summary["albums"]["move"]
    normal = (
        _choice(header, False)
        if changes and summary["recovery"]["allowed"] and not summary.get("selected_albums")
        else None
    )
    copies = _choice(header, True) if changes and summary["copy_recovery"]["allowed"] else None
    with factory.begin() as session:
        db = session.connection()
        db.exec_driver_sql(
            "DELETE FROM rename_batches WHERE expires <= ? AND NOT EXISTS "
            "(SELECT 1 FROM rename_batch_claims c WHERE c.preview_id=rename_batches.preview_id)",
            (int(time.time()),),
        )
        db.exec_driver_sql(
            "INSERT INTO rename_batches VALUES (?,?,?,?,?)",
            (preview_id, normal, copies, expires, header),
        )
        if documents:
            db.exec_driver_sql(
                "INSERT INTO rename_batch_albums VALUES (?,?,?)",
                [(preview_id, i, doc) for i, doc in enumerate(documents)],
            )
    answer = dict(
        summary, preview_id=preview_id, confirmation_id=normal, copy_confirmation_id=copies
    )
    for option, field in (
        ("recovery", "confirmation_id"),
        ("copy_recovery", "copy_confirmation_id"),
    ):
        if summary[option].get("raise_limits"):
            answer["raise_" + field] = answer[field]
            answer[field] = None
    return answer


def _header(key: str, value: str) -> Document:
    if digest(value) != key:
        raise ValueError(STALE)
    result: Document = json.loads(value)
    if len(result["pages"]) != result["count"]:
        raise ValueError(STALE)
    return result


def for_read(session: Session, key: str) -> Document:
    value = session.scalar(
        text(
            "SELECT header FROM rename_batches b WHERE preview_id=:key AND "
            "(expires>:now OR EXISTS (SELECT 1 FROM rename_batch_claims "
            "WHERE preview_id=b.preview_id))"
        ),
        {"key": key, "now": int(time.time())},
    )
    if value is None:
        raise ValueError(STALE)
    return _header(key, value)


def albums(
    session: Session, key: str, header: Document, start: int, stop: int
) -> Iterator[tuple[int, Document]]:
    with session.connection().exec_driver_sql(
        "SELECT ordinal,document FROM rename_batch_albums WHERE preview_id=? "
        "AND ordinal>=? AND ordinal<? ORDER BY ordinal",
        (key, start, stop),
    ) as rows:
        for expected in range(start, stop):
            row = rows.fetchone()
            if row is None or row[0] != expected or digest(row[1]) != header["pages"][expected][0]:
                raise ValueError(STALE)
            yield expected, json.loads(row[1])


def _belongs(session: Session, run: str, owner: str) -> bool:
    if run == owner:
        return True
    # A crash creates a new run. Only the run manager can establish its predecessor.
    return bool(
        session.scalar(
            text("""
        WITH RECURSIVE lineage(id) AS (
            SELECT :run UNION
            SELECT json_extract(r.progress_document,'$.resumed_from')
            FROM operation_runs r JOIN lineage l ON r.run_id=l.id
            WHERE r.operation='library.rename.batch.execute'
        ) SELECT 1 FROM lineage WHERE id=:owner
    """),
            {"run": run, "owner": owner},
        )
    )


def confirmed(
    factory: SessionFactory,
    confirmation: str,
    copies: bool,
    scope: Document,
    run: str | None = None,
) -> tuple[str, Document]:
    """Before submission validate the choice. At run start validate every page and claim once."""
    with factory.begin() as session:
        db = session.connection()
        if run is not None:
            db.exec_driver_sql("BEGIN IMMEDIATE")
        record = db.exec_driver_sql(
            "SELECT b.preview_id,b.header,c.confirmation,c.run_id FROM rename_batches b "
            "LEFT JOIN rename_batch_claims c USING(preview_id) WHERE b.normal=? OR b.copies=?",
            (confirmation, confirmation),
        ).first()
        if record is None or _choice(record[1], copies) != confirmation:
            raise ValueError(STALE)
        key, value, claimed, owner = record
        header = _header(key, value)
        option = "copy_recovery" if copies else "recovery"
        if scope != header["scope"] or not header["summary"][option]["allowed"]:
            raise ValueError(STALE)
        if owner is not None:
            if run is None or claimed != confirmation or not _belongs(session, run, owner):
                raise ValueError(STALE)
        elif header["expires"] <= int(time.time()):
            raise ValueError(STALE)
        if run is not None:
            for _ in albums(session, key, header, 0, header["count"]):
                pass
            if owner is None:
                db.exec_driver_sql(
                    "INSERT INTO rename_batch_claims VALUES (?,?,?)", (key, confirmation, run)
                )
        return key, header


def link(
    session: Session,
    key: str,
    index: int,
    operation_id: str | None,
    route: str,
    reason: str = "",
    *,
    reviewed_plan_id: str | None = None,
    execution_plan_id: str | None = None,
) -> None:
    db = session.connection()
    if route == "copy":
        # Rechecking the preview and hashing each song produces a different execution plan.
        # Keep both IDs here so recovery and Undo see an ordinary filename intent.
        if not reviewed_plan_id or not execution_plan_id:
            raise ValueError(STALE)
    elif reviewed_plan_id is not None or execution_plan_id is not None:
        raise ValueError(STALE)
    if route == "move":
        match = db.exec_driver_sql(
            "SELECT json_extract(a.document,'$.move'),p.plan_digest FROM rename_batch_albums a "
            "JOIN album_move_plans p ON p.operation_id=? AND p.kind='move' "
            "JOIN album_move_events e ON e.operation_id=p.operation_id "
            "WHERE a.preview_id=? AND a.ordinal=? AND e.event_index=1 AND e.phase='INTENT'",
            (operation_id, key, index),
        ).first()
        if not match or not match[0] or digest(encode(json.loads(match[0]))) != match[1]:
            raise ValueError(STALE)
    db.exec_driver_sql(
        "INSERT INTO rename_batch_receipts VALUES (?,?,?,?,?,?,?)",
        (key, index, operation_id, route, reason, reviewed_plan_id, execution_plan_id),
    )


def receipts(
    session: Session, key: str, start: int, stop: int
) -> dict[int, tuple[str | None, str, str]]:
    rows = session.connection().exec_driver_sql(
        "SELECT ordinal,operation_id,route,reason FROM rename_batch_receipts "
        "WHERE preview_id=? AND ordinal>=? AND ordinal<?",
        (key, start, stop),
    )
    return {i: (op, route, reason) for i, op, route, reason in rows}


def phase(factory: SessionFactory, op: str, route: str) -> str:
    with factory() as session:
        return phase_in(session, op, route)


def phase_in(session: Session, op: str, route: str) -> str:
    sql = (
        "SELECT event_type FROM filename_rename_events WHERE operation_id=? "
        "ORDER BY event_index DESC LIMIT 1"
        if route == "copy"
        else "SELECT phase FROM album_move_events WHERE operation_id=? "
        "ORDER BY event_index DESC LIMIT 1"
    )
    result = session.connection().exec_driver_sql(sql, (op,)).scalar()
    if result is None:
        raise ValueError("The album receipt has no journal. Check Recovery attention.")
    return str(result)


def move_for(factory: SessionFactory, operation_id: str) -> Document | None:
    """An Undo follows only a committed core operation with the approved document."""
    with factory() as session:
        db = session.connection()
        linked = db.exec_driver_sql(
            "SELECT preview_id,ordinal FROM rename_batch_receipts "
            "WHERE operation_id=? AND route='move'",
            (operation_id,),
        ).first()
        if linked is None:
            return None
        key, index = linked
        header = for_read(session, key)
        ((_, page),) = albums(session, key, header, index, index + 1)
        stored = db.exec_driver_sql(
            "SELECT plan_digest,plan_document FROM album_move_plans "
            "WHERE operation_id=? AND kind='move'",
            (operation_id,),
        ).first()
    if (
        not page["move"]
        or stored is None
        or digest(encode(page["move"])) != stored[0]
        or phase(factory, operation_id, "move") != "COMMITTED"
    ):
        raise ValueError("The original move could not be verified. Check Recovery attention.")
    return {**page, "hashes": json.loads(stored[1])["hashes"]}


def last_speed(factory: SessionFactory, roots: str) -> int | None:
    """Use only the effective throughput of a recent normal run on these roots."""
    with (
        factory() as session,
        session.connection().exec_driver_sql(
            "SELECT result_document FROM operation_runs WHERE operation=? "
            "AND status='completed' ORDER BY finished_at DESC LIMIT 32",
            ("library.rename.batch.execute",),
        ) as rows,
    ):
        for (document,) in rows:
            result = json.loads(document or "{}")
            if not result or result.get("storage") != roots or result.get("keep_copies"):
                continue
            speed = result.get("bytes_per_second")
            if isinstance(speed, int) and speed > 0:
                return speed
    return None
