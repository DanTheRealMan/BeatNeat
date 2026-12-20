"""Read-only proof of completed changes. No backup file or media is opened here."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from sqlite3 import Connection
from typing import Any

from sqlalchemy import text

from beatneat.application.comparison_evidence import timestamp
from beatneat.db import sqlite_library
from beatneat.db.compressed_text import journal_document_sql
from beatneat.db.engine import SessionFactory
from beatneat.db.file_comparisons import File, path_key
from beatneat.db.inventory_scope import normalize_path

# The event and key names below are fixed schema identifiers. These histories
# also cover tag-only leveling and trim alongside the corresponding conversions
# and repairs. A stage or an intent never qualifies.
_MEDIA = (
    ("audio_repair_events", "repair_id", "REPAIRED"),
    ("riff_mp3_repair_events", "repair_id", "REPAIRED"),
    ("mp2_container_events", "conversion_id", "CONVERTED"),
    ("format_conversion_events", "conversion_id", "COMMITTED"),
    ("lossless_conversion_events", "operation_id", "COMPLETED"),
)


def _identity(path: object, size: object, sha: object) -> tuple[str, int, bytes]:
    if (
        not isinstance(path, str)
        or not Path(path).is_absolute()
        or type(size) is not int
        or not 0 <= size < 2**63
        or not isinstance(sha, str)
        or len(sha) != 64
    ):
        raise ValueError
    digest = bytes.fromhex(sha)
    if len(digest) != 32:
        raise ValueError
    return normalize_path(path), size, digest


def _details(document: str) -> dict[str, Any]:
    payload = json.loads(document)
    details = payload["details"]
    if not isinstance(details, dict):
        raise ValueError
    return details


class History:
    """Temporary, indexed transitions. Build once, only when older bytes may help."""

    def __init__(self, factory: SessionFactory, db: Connection, poll: Callable[[], None]) -> None:
        self.factory = factory
        self.db = db
        self.poll = poll
        self.loaded = False
        self.moves_loaded = False

    def _load_moves(self) -> None:
        """Index committed Rename plans only if a write names an earlier path."""
        from beatneat.application.filename_rename import FilenameRenameError, _deserialize_plan

        self.db.execute("CREATE TABLE moves(src TEXT,dst TEXT,n INTEGER,sha BLOB,stamp INTEGER)")
        query = text(
            "SELECT c.payload_document,c.occurred_at FROM filename_rename_events c "
            "WHERE c.transaction_kind='filename_apply' AND c.event_type='COMMITTED' "
            "AND c.operation_id NOT IN (SELECT parent_operation_id FROM filename_rename_events "
            "WHERE parent_operation_id IS NOT NULL AND event_type='COMMITTED')"
        )
        with self.factory() as session, self.db:
            for i, (document, at) in enumerate(session.execute(query)):
                if i % 128 == 0:
                    self.poll()
                try:
                    event = json.loads(document)
                    plan = _deserialize_plan(event["plan_document"])
                    if (
                        plan.plan_id != event["plan_id"]
                        or len(plan.members) != event["member_count"]
                        or len(plan.members) != len(event["backup_paths"])
                    ):
                        continue
                    stamp = timestamp(at)
                    for member in plan.members:
                        source = member.source
                        key, size, digest = _identity(
                            str(source.path), source.size_bytes, source.sha256_hex
                        )
                        self.db.execute(
                            "INSERT INTO moves VALUES (?,?,?,?,?)",
                            (key, normalize_path(member.target_path), size, digest, stamp),
                        )
                except (
                    FilenameRenameError,
                    KeyError,
                    TypeError,
                    ValueError,
                    AttributeError,
                    OverflowError,
                    RecursionError,
                ):
                    continue
        self.db.execute("CREATE INDEX moves_from ON moves(src,n,sha)")
        self.moves_loaded = True

    def moved(self, key: str, target: str, size: int, sha: str, since: int) -> int | None:
        """Last move in a unique chronological chain of the exact written bytes."""
        if not self.moves_loaded:
            self._load_moves()
        for _ in range(32):
            steps = self.db.execute(
                "SELECT dst,stamp FROM moves WHERE src=? AND n=? AND sha=? AND stamp>=? LIMIT 2",
                (key, size, bytes.fromhex(sha), since),
            ).fetchall()
            if len(steps) != 1:
                break
            key, since = steps[0]
            if key == target:
                return since
        return None

    def _add(self, old: tuple[str, int, bytes], new: tuple[str, int, bytes], at: object) -> None:
        if old != new and (stamp := timestamp(at)):
            self.db.execute("INSERT INTO changes VALUES (?,?,?,?,?,?,?)", (*old, *new, stamp))

    def _media(
        self,
        table: str,
        source: str,
        started: str,
        completed: str,
        at: object,
        undone: object,
        extras: str | None,
    ) -> None:
        first, last = _details(started), _details(completed)
        if table == "format_conversion_events":
            if first.get("enter_library") is not True or first.get("retire_source") is not True:
                return
            proof = first["source_bytes"]
            old = _identity(source, proof["size"], proof["sha256"])
            new = _identity(first["target"], last["size"], last["sha256"])
        elif table == "lossless_conversion_events":
            if not extras or last.get("original_replaced") is not True:
                return
            old = _identity(source, first["size_bytes"], _details(extras)["recovery_sha256"])
            new = _identity(first["target_path"], last["flac_size_bytes"], last["flac_sha256"])
        else:
            old = _identity(source, first["size_bytes"], first["sha256"])
            if last.get("original_sha256", first["sha256"]) != first["sha256"]:
                return
            new = _identity(last.get("place", source), last["size_bytes"], last["sha256"])
        if undone:
            self._add(new, old, undone)
        else:
            self._add(old, new, at)

    def _load(self) -> None:
        if self.loaded:
            return
        self.poll()
        self.db.execute(
            "CREATE TABLE changes (src TEXT,n INTEGER,sha BLOB,"
            "dst TEXT,m INTEGER,new BLOB,stamp INTEGER)"
        )
        with self.factory() as session, self.db:
            for table, key, kind in _MEDIA:
                # Identifiers are the fixed tuples in _MEDIA only.
                query = text(
                    f"SELECT a.source_path,a.payload_document,c.payload_document,c.occurred_at, "  # nosec B608
                    f"u.occurred_at,r.payload_document FROM {table} c "
                    f"JOIN {table} a ON a.{key}=c.{key} AND a.event_type='STARTED' "
                    f"LEFT JOIN {table} u ON u.{key}=c.{key} AND u.event_type='UNDONE' "
                    f"LEFT JOIN {table} r ON r.{key}=c.{key} AND r.event_type='ORIGINAL_RECOVERED' "
                    "WHERE c.event_type=:kind"
                )
                for i, row in enumerate(session.execute(query, {"kind": kind})):
                    if i % 128 == 0:
                        self.poll()
                    try:
                        self._media(table, *row)
                    except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
                        continue
            # The two Apply journals store some payloads compressed. Their
            # existing indexed forward lookup excludes undone writes. Only a
            # successful, linked Undo supplies the reverse transition.
            for table, kind in (
                ("file_transaction_events", "file"),
                ("artwork_transaction_events", "artwork"),
            ):
                document = journal_document_sql("p")
                query = text(
                    f"SELECT {document},u.occurred_at FROM {table} u "  # nosec B608
                    f"JOIN {table} p ON p.operation_id=u.parent_operation_id "
                    "WHERE p.transaction_kind=:forward AND u.transaction_kind=:back "
                    "AND p.event_type IN ('COMMITTED','RECOVERED_COMMITTED') "
                    "AND u.event_type IN ('COMMITTED','RECOVERED_COMMITTED')"
                )
                for i, (payload, at) in enumerate(
                    session.execute(query, {"forward": f"{kind}_apply", "back": f"{kind}_undo"})
                ):
                    if i % 128 == 0:
                        self.poll()
                    try:
                        row = json.loads(payload)
                        if row.get("apply_authorized") is not True:
                            continue

                        def state(
                            side: str, row: dict[str, Any] = row, kind: str = kind
                        ) -> tuple[str, int, bytes]:
                            value = row[side]
                            return _identity(
                                value.get("path", row.get("source_path")),
                                value["size_bytes"],
                                value["sha256_hex" if kind == "file" else "sha256"],
                            )

                        self._add(state("after"), state("before"), at)
                    except (KeyError, TypeError, ValueError, AttributeError, RecursionError):
                        continue
            for path, n, digest, m, after, at in session.execute(
                text(
                    "SELECT path,before_size,before_sha256,after_size,after_sha256,undone_at "
                    "FROM audio_repair_receipts WHERE undone_at IS NOT NULL"
                )
            ):
                try:
                    self._add(_identity(path, m, after), _identity(path, n, digest), at)
                except ValueError:
                    continue
        self.db.execute("CREATE INDEX earlier ON changes(src,n,sha)")
        self.db.execute("CREATE INDEX converted ON changes(dst,m,new)")
        self.loaded = True

    def steps(self, key: str, size: int, sha: str, since: int) -> list[tuple[int, str, int]]:
        self._load()
        return [
            (s, d.hex(), t)
            for s, d, t in self.db.execute(
                "SELECT DISTINCT m,new,stamp FROM changes WHERE src=? AND n=? "
                "AND sha=? AND dst=src AND stamp>=?",
                (key, size, bytes.fromhex(sha), since),
            )
        ]

    def converted(self, file: File, size: int, digest: bytes) -> bool:
        """A replacement conversion may enter the Library as a different row."""
        self._load()
        for key, n, sha, stamp in self.db.execute(
            "SELECT src,n,sha,stamp FROM changes WHERE dst=? AND m=? AND new=? AND src!=dst",
            (file.key, size, digest),
        ):
            with self.factory() as session:
                found = session.scalar(
                    text(
                        "SELECT 1 FROM inventory_records i JOIN file_comparisons c "
                        "ON c.inventory_record_id=i.id WHERE i.normalized_path=:path AND "
                        "c.path_key=:key AND c.size_bytes=:n AND c.sha256=:sha "
                        "AND c.recorded_at_ns<=:stamp"
                    ),
                    dict(path=key, key=path_key(key), n=n, sha=sha, stamp=stamp),
                )
                if found:
                    return True
        return False


@contextmanager
def history(factory: SessionFactory, poll: Callable[[], None]) -> Iterator[History]:
    with closing(sqlite_library.connect("")) as db:
        yield History(factory, db, poll)
