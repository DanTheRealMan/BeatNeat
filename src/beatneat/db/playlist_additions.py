"""Permanent playlist intents, exact preimages and confirmed entry IDs."""

from __future__ import annotations

import hashlib
import json
import zlib
from collections.abc import Callable
from time import time
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from beatneat.application.inbox_rules import check_running_permission
from beatneat.db.engine import SessionFactory

type Document = dict[str, Any]
type Entries = list[tuple[str, str]]


def encoded(plan: Document) -> str:
    return json.dumps(plan, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def digest(plan: Document) -> str:
    return hashlib.sha256(encoded(plan).encode()).hexdigest()


class Additions:
    def __init__(self, factory: SessionFactory) -> None:
        self.factory = factory

    def begin(self, operation: str, plan: Document, claim: Callable[[Session], None]) -> None:
        with self.factory.begin() as session:
            claim(session)
            check_running_permission(session)
            session.execute(
                text("""
                INSERT INTO playlist_additions(operation_id,undo_of,program,digest,started,
                    run_id,playlist,songs,already,unknown,plan)
                VALUES (:id,:undo,:program,:digest,:now,:run,:name,:songs,:already,:unknown,:plan)
            """),
                dict(
                    id=operation,
                    undo=plan.get("undo_of"),
                    program=plan["request"]["program"],
                    run=plan["request"].get("run_id"),
                    name=plan["name"],
                    songs=len(plan["remove"] if "undo_of" in plan else plan["items"]),
                    already=len(plan.get("already", ())),
                    unknown=len(plan.get("unknown", ())),
                    # The whole list from before, for good. Packed it takes at most half the space.
                    plan=zlib.compress(encoded(plan).encode()),
                    digest=digest(plan),
                    now=int(time()),
                ),
            )
        if self.load(operation) != plan:
            raise ValueError("The saved playlist copy could not be checked.")

    def load(self, operation: str) -> Document:
        with self.factory() as session:
            row = session.execute(
                text("""
                SELECT plan,digest FROM playlist_additions WHERE operation_id=:id
            """),
                dict(id=operation),
            ).one()
        plan: Document = json.loads(zlib.decompress(row.plan))
        if digest(plan) != row.digest:
            raise ValueError("The saved playlist copy could not be checked.")
        return plan

    def bind(self, operation: str, key: str, identity: str) -> None:
        """After creation, before the first song. A name is never an entry receipt."""
        with self.factory.begin() as session:
            session.execute(
                text("""
                INSERT INTO playlist_addition_targets(operation_id, playlist_id, identity)
                VALUES (:id,:key,:identity)
            """),
                dict(id=operation, key=key, identity=identity),
            )

    def target(self, operation: str) -> tuple[str, str] | None:
        with self.factory() as session:
            row = session.execute(
                text("""
                SELECT playlist_id,identity FROM playlist_addition_targets WHERE operation_id=:id
            """),
                dict(id=operation),
            ).one_or_none()
            return (row.playlist_id, row.identity) if row is not None else None

    def short_undo(self, addition: str, count: int) -> bool:
        with self.factory() as session:
            return bool(
                session.scalar(
                    text("""
                SELECT r.short_count FROM playlist_additions a JOIN playlist_addition_results r
                USING(operation_id) WHERE a.undo_of=:id
                ORDER BY r.finished DESC, a.started DESC LIMIT 1
            """),
                    dict(id=addition),
                )
                == count
            )

    def finish(
        self, operation: str, key: str, outcome: str, entries: Entries, *, short: int | None = None
    ) -> None:
        with self.factory.begin() as session:
            if entries:
                session.execute(
                    text("""
                    INSERT INTO playlist_addition_songs(operation_id,position,item_id,entry_id)
                    VALUES (:id,:pos,:item,:entry)
                """),
                    [
                        dict(id=operation, pos=i, item=item, entry=entry)
                        for i, (entry, item) in enumerate(entries)
                    ],
                )
            session.execute(
                text("""
                INSERT INTO playlist_addition_results
                    (operation_id,playlist_id,outcome,finished,short_count)
                VALUES (:id,:key,:outcome,:now,:short)
            """),
                dict(id=operation, key=key, outcome=outcome, now=int(time()), short=short),
            )

    def added(self, operation: str) -> tuple[str, Entries] | None:
        """The songs that arrived, also when an Undo took them back since."""
        with self.factory() as session:
            key = session.scalar(
                text("""
                SELECT playlist_id FROM playlist_addition_results
                WHERE operation_id=:id AND outcome='added'
            """),
                dict(id=operation),
            )
            if not key:
                return None
            rows = session.execute(
                text("""
                SELECT entry_id,item_id FROM playlist_addition_songs
                WHERE operation_id=:id ORDER BY position
            """),
                dict(id=operation),
            )
            return key, [(e, i) for e, i in rows]

    def unanswered(self, program: str) -> list[tuple[str, int]]:
        """The program's changes without a result, and when each began."""
        with self.factory() as session:
            rows = session.execute(
                text("""
                SELECT a.operation_id, a.started FROM playlist_additions a
                LEFT JOIN playlist_addition_results r USING(operation_id)
                WHERE r.operation_id IS NULL AND a.program=:program ORDER BY a.started
            """),
                dict(program=program),
            )
            return [(row.operation_id, row.started) for row in rows]

    def cut_off(self, key: str) -> list[str]:
        """The additions whose Undo stopped while JRiver filled this playlist again."""
        with self.factory() as session:
            return list(
                session.scalars(
                    text("""
                SELECT DISTINCT a.undo_of FROM playlist_additions a
                JOIN playlist_addition_targets t USING(operation_id)
                LEFT JOIN playlist_addition_results r USING(operation_id)
                WHERE a.program='jriver' AND a.undo_of IS NOT NULL AND t.playlist_id=:key
                AND (r.outcome IS NULL OR r.outcome='short') AND NOT EXISTS (
                    SELECT 1 FROM playlist_additions b JOIN playlist_addition_results done
                    USING(operation_id) WHERE b.undo_of=a.undo_of AND done.outcome='undone')
            """),
                    dict(key=key),
                )
            )

    def undos(self, addition: str) -> list[tuple[str, int, str | None]]:
        """Each Undo of ``addition``, when it began and its outcome (None: nobody checked yet)."""
        with self.factory() as session:
            rows = session.execute(
                text("""
                SELECT a.operation_id, a.started, r.outcome FROM playlist_additions a
                LEFT JOIN playlist_addition_results r USING(operation_id)
                WHERE a.undo_of=:id ORDER BY a.rowid
            """),
                dict(id=addition),
            )
            return [(row.operation_id, row.started, row.outcome) for row in rows]

    def pending(self) -> list[str]:
        with self.factory() as session:
            return list(
                session.scalars(
                    text("""
                SELECT a.operation_id FROM playlist_additions a
                LEFT JOIN playlist_addition_results r USING(operation_id)
                WHERE r.operation_id IS NULL ORDER BY a.started
            """)
                )
            )
