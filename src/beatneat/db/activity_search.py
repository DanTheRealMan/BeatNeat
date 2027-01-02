"""Disposable Activity search projection. No database migration or media reads.

One in-memory table per engine. Only append-only journal rows advance the cursors.
Names are evidence for display only. They are never used to establish Undo eligibility.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from threading import Lock
from typing import Any
from weakref import WeakKeyDictionary

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.application.gui_yield import pause_for_gui
from beatneat.db.activity_repository import ActivityRepository
from beatneat.db.engine import SessionFactory
from beatneat.db.home_overview_repository import JournalName
from beatneat.db.models import (
    ArtworkTransactionEventModel,
    BulkFileTransactionEventModel,
    DuplicateRecoveryEventModel,
    FilenameRenameEventModel,
    FileTransactionEventModel,
)

_SOURCES: dict[JournalName, Any] = {
    "file": FileTransactionEventModel,
    "recovery": DuplicateRecoveryEventModel,
    "artwork": ArtworkTransactionEventModel,
    "filename": FilenameRenameEventModel,
    "bulk": BulkFileTransactionEventModel,
}
# 5 ms of work, then a pause while the window is busy (400 took 33 ms: 0.9.13).
_PAGE = 50


def _object(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def _labels(value: Any) -> Iterable[str]:
    """Only recorded text and paths, never identities, digests or picture data."""
    if isinstance(value, dict):
        for key, child in value.items():
            if key in {
                "path",
                "source_path",
                "target_path",
                "title",
                "album",
                "artist",
                "album_artist",
                "playlist",
                "name",
                "duplicate_removed_song",
                "duplicate_kept_song",
                "duplicate_kept_path",
                "recovery_path",
            }:
                if isinstance(child, str):
                    yield child
                elif isinstance(child, list):
                    yield from (v for v in child if isinstance(v, str))
            elif isinstance(child, (dict, list)):
                yield from _labels(child)
    elif isinstance(value, list):
        for item in value:
            yield from _labels(item)


def rename_paths(document: str) -> list[tuple[str, str]]:
    plan = _object(_object(document).get("plan_document"))
    return [
        (path, target)
        for item in plan.get("members") or []
        if isinstance(item, dict)
        and isinstance(path := _object(item.get("source")).get("path"), str)
        and isinstance(target := item.get("target_path"), str)
    ]


@dataclass(frozen=True, slots=True)
class PastWrite:
    journal: JournalName
    operation: str
    kind: str
    at: str
    path: str
    group: str


class SongIndex:
    def __init__(self) -> None:
        self.lock = Lock()
        self._last: dict[JournalName, int] = {}
        self._table = sqlite3.connect(":memory:", check_same_thread=False)
        self._table.executescript(
            "CREATE TABLE songs(journal TEXT, operation TEXT PRIMARY KEY, kind TEXT, "
            "stamp TEXT, path TEXT, family TEXT, words TEXT);"
            "CREATE INDEX family ON songs(family);"
        )

    def update(self, factory: SessionFactory, stopped: Callable[[], bool] = lambda: False) -> None:
        """Read what the journals got since the last time, a page at a time.

        The first time that is every write of the library, right after Activity opened. Between
        two pages it waits for a busy window (``pause_for_gui``), and holds nothing meanwhile: a
        search takes the lock, and a write must not wait for an open read."""

        for journal, model in _SOURCES.items():
            while not stopped():
                with self.lock, factory() as session, self._table:
                    end, count = self._add(session, journal, model)
                    self._last[journal] = end
                if count < _PAGE:
                    break
                pause_for_gui()

    def _add(self, session: Session, journal: JournalName, model: Any) -> tuple[int, int]:
        last = self._last.get(journal, 0)
        events = ("COMPLETED",) if journal == "recovery" else ("COMMITTED", "RECOVERED_COMMITTED")
        rows = session.execute(
            select(
                model.sequence,
                model.operation_id,
                model.transaction_kind,
                model.occurred_at,
                model.payload_document,
            )
            .where(model.sequence > last, model.event_type.in_(events))
            .order_by(model.sequence)
            .limit(_PAGE)
        ).all()
        if not rows:
            return last, 0
        repository = ActivityRepository(session)
        if journal == "bulk":
            for batch, members in repository.bulk_members(
                row[1] for row in rows if row[2] == "bulk_file_apply"
            ).items():
                self._table.executemany(
                    "UPDATE songs SET family=? WHERE operation=?",
                    ((batch, member) for member in members),
                )
            return int(rows[-1][0]), len(rows)
        snapshots = (
            repository.prepared_payloads(row[1] for row in rows) if journal == "file" else {}
        )
        labels = (
            repository.library_names(
                path for row in rows if isinstance(path := _object(row[4]).get("source_path"), str)
            )
            if journal == "artwork"
            else {}
        )
        records = []
        for sequence, operation, kind, stamp, document in rows:
            last = int(sequence)
            if kind.endswith(("_undo", "_restore")):
                continue
            item = _object(document)
            path = str(item.get("target") or item.get("source_path") or "")
            words = [path, str(item.get("source") or ""), labels.get(path, "")]
            family = operation
            if journal == "file":
                manifest = _object(item.get("manifest_document"))
                words.extend(_labels(manifest))
                # The editor labels its receipt with the original title and sometimes
                # leaves other managed fields empty. The snapshot includes unchanged tags.
                before = _object(_object(snapshots.get(operation)).get("tag_before_state"))
                for field in before.get("items") or ():
                    if (
                        isinstance(field, list)
                        and len(field) >= 3
                        and field[2] in ("artist", "album_artist", "title", "album")
                    ):
                        value = field[1]
                        values = _object(value).get("text", value)
                        if isinstance(values, list):
                            words.extend(v for v in values if isinstance(v, str))
                        elif isinstance(values, str):
                            words.append(values)
            elif journal == "recovery":
                details = _object(item.get("details"))
                words.extend(_labels(details))
                run = details.get("duplicate_batch_run_id") or details.get("duplicate_run_id")
                if run:
                    kind = "duplicate_remove"
                family = run or details.get("batch_operation_id") or operation
            elif journal == "filename":
                words.extend(_labels(_object(item.get("plan_document"))))
            else:
                words.extend(_labels(item))
            records.append(
                (
                    journal,
                    operation,
                    kind,
                    stamp.isoformat(),
                    path,
                    str(family),
                    " ".join(words).casefold(),
                )
            )
        self._table.executemany("INSERT OR IGNORE INTO songs VALUES(?,?,?,?,?,?,?)", records)
        return last, len(rows)

    def search(
        self, query: str, current: Iterable[str], *, duplicates: bool, limit: int, offset: int
    ) -> tuple[set[str], list[PastWrite], int]:
        """Find recent operations and a page of older families. The table holds folded Unicode."""
        terms = list(dict.fromkeys(query.casefold().split()))
        # Only the number of placeholders varies. Each query binds every search term.
        where = " AND ".join("instr(words, ?) > 0" for _ in terms) or "0"
        if duplicates:
            where += " AND kind='duplicate_remove'"
        with self.lock, self._table:
            self._table.execute("CREATE TEMP TABLE IF NOT EXISTS recent(id TEXT PRIMARY KEY)")
            self._table.execute("DELETE FROM recent")
            self._table.executemany(
                "INSERT OR IGNORE INTO recent VALUES(?)", ((op,) for op in current)
            )
            matches = {
                op
                for (op,) in self._table.execute(
                    "SELECT operation FROM recent CROSS JOIN songs ON operation=id WHERE " + where,  # nosec B608
                    terms,
                )
            }
            matches.update(
                op
                for (op,) in self._table.execute(
                    "SELECT family FROM recent CROSS JOIN songs ON family=id WHERE " + where,  # nosec B608
                    terms,
                )
            )
            sql = (
                " FROM songs WHERE "
                + where
                + " AND operation NOT IN recent AND family NOT IN recent "
                "GROUP BY family"
            )
            total = int(
                self._table.execute(
                    "SELECT count(*) FROM (SELECT 1" + sql + ")",  # nosec B608
                    terms,
                ).fetchone()[0]
            )
            older = (
                []
                if not total
                else [
                    PastWrite(*row)
                    for row in self._table.execute(
                        "SELECT journal,operation,kind,max(stamp),path,family"
                        + sql
                        + " ORDER BY max(stamp) DESC, family LIMIT ? OFFSET ?",
                        [*terms, limit, offset],
                    )
                ]
            )
        return matches, older, total

    def family(self, operation: str) -> list[PastWrite]:
        with self.lock:
            return [
                PastWrite(*row)
                for row in self._table.execute(
                    "SELECT journal,operation,kind,stamp,path,family FROM songs WHERE family="
                    "(SELECT family FROM songs WHERE operation=?) ORDER BY stamp DESC,operation",
                    (operation,),
                )
            ]


_LOCK = Lock()
_INDEXES: WeakKeyDictionary[Any, SongIndex] = WeakKeyDictionary()


def song_index(factory: SessionFactory) -> SongIndex:
    with factory() as session, _LOCK:
        engine = session.get_bind()
        if engine not in _INDEXES:
            _INDEXES[engine] = SongIndex()
        return _INDEXES[engine]
