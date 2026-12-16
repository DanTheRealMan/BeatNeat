"""0.8.37 (part SC): a tranche's freeze looks a skipped file's bytes up among the journals'
after-hashes read once, and finds exactly the write the per-file read found.

``tranche_overlap.changed_by`` names the journaled write that left a file's current bytes. Every
lookup decoded every committed write's compressed payload (3.0 s a skipped file on production's
copy). :class:`AfterHashes` reads the journals' after-hashes once (in worker processes by slices
of the sequence when the journals are large) and keeps them while neither journal grows. Here the
answers are compared with the per-file read of 0.8.36 (copied below) on one synthetic journal:
text and compressed payloads, a hash written twice and three times (sizes that differ, moments
that tie), cover writes, writes without an after-hash or with a number for one, an upper-case
hash, Undo and prepared events, repair receipts (undone or not) and a tranche naming a write.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import bindparam, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application import parallel_work, worker_reads
from beatneat.automation import tranche_overlap
from beatneat.automation.tranche_overlap import AfterHashes, changed_by
from beatneat.db import compressed_text
from beatneat.db.compressed_text import journal_document_sql

_FILE = "file_transaction_events"
_ARTWORK = "artwork_transaction_events"


def _sha(number: int) -> str:
    return f"{number:064x}"


@pytest.fixture
def factory(tmp_path: Path) -> sessionmaker[Session]:
    engine = create_engine(f"sqlite:///{tmp_path / 'journal.sqlite3'}")
    with engine.begin() as connection:
        for table in (_FILE, _ARTWORK):
            connection.execute(
                text(
                    f"CREATE TABLE {table} (sequence INTEGER PRIMARY KEY AUTOINCREMENT, "
                    "operation_id VARCHAR(32) NOT NULL, event_index INTEGER NOT NULL, "
                    "parent_operation_id VARCHAR(32), transaction_kind VARCHAR(24) NOT NULL, "
                    "event_type VARCHAR(32) NOT NULL, payload_document TEXT, "
                    "payload_compressed BLOB, occurred_at DATETIME NOT NULL)"
                )
            )
            connection.execute(
                text(f"CREATE INDEX ix_{table}_type ON {table} (event_type, sequence)")
            )
        connection.execute(
            text(
                "CREATE TABLE audio_repair_receipts (operation_id TEXT, created_at TEXT, "
                "after_sha256 TEXT, after_size INTEGER, undone_at TEXT, "
                # 0.8.64 (migration 0165): the receipt's state; these are finished repairs.
                "state TEXT NOT NULL DEFAULT 'done')"
            )
        )
        connection.execute(text("CREATE TABLE tranche_jobs (tranche_id TEXT, name TEXT)"))
        connection.execute(
            text(
                "CREATE TABLE tranche_job_items (tranche_id TEXT, item_index INTEGER, "
                "detail_document TEXT)"
            )
        )
    return sessionmaker(bind=engine)


@pytest.fixture(autouse=True)
def _no_worker_left_behind() -> Iterator[None]:
    parallel_work.shutdown_worker_pool(wait_seconds=5.0)
    yield
    parallel_work.shutdown_worker_pool(wait_seconds=5.0)


class _Journal:
    def __init__(self, factory: sessionmaker[Session]) -> None:
        self.factory = factory
        self.count = 0

    def event(
        self,
        table: str,
        kind: str,
        event_type: str,
        payload: dict[str, Any],
        *,
        at: str | None = None,
        compressed: bool = False,
    ) -> str:
        self.count += 1
        operation = f"{self.count:032x}"
        document = json.dumps(payload)
        stored = compressed_text.encode(document) if compressed else None
        with self.factory.begin() as session:
            session.execute(
                text(
                    f"INSERT INTO {table} (operation_id, event_index, transaction_kind, "  # nosec B608
                    "event_type, payload_document, payload_compressed, occurred_at) VALUES "
                    "(:operation, 1, :kind, :type, :text, :packed, :at)"
                ),
                {
                    "operation": operation,
                    "kind": kind,
                    "type": event_type,
                    "text": None if isinstance(stored, bytes) else document,
                    "packed": stored if isinstance(stored, bytes) else None,
                    "at": at or f"2026-11-{1 + self.count % 20:02d} 12:00:{self.count % 60:02d}",
                },
            )
        return operation

    def write(self, sha: str | int | None, size: object, **options: Any) -> str:
        after: dict[str, Any] = {"size_bytes": size}
        if sha is not None:
            after["sha256_hex"] = sha
        return self.event(
            _FILE, "file_apply", "COMMITTED", {"after": after, "source": "M:\\Music"}, **options
        )

    def cover(self, sha: str, size: int, **options: Any) -> str:
        return self.event(
            _ARTWORK,
            "artwork_apply",
            "COMMITTED",
            {"after": {"sha256": sha, "size_bytes": size}},
            **options,
        )


def _history(journal: _Journal) -> None:
    operations: dict[int, str] = {}
    for number in range(60):
        operations[number] = journal.write(_sha(number), 1000 + number, compressed=number % 2 == 0)
        if number % 7 == 0:
            journal.event(_FILE, "file_apply", "PREPARED", {"after": {"sha256_hex": _sha(number)}})
        if number % 9 == 0:
            journal.event(_FILE, "file_undo", "COMMITTED", {"after": {"sha256_hex": _sha(number)}})
    # Written twice (the later moment wins), three times with a tie on the moment (the later
    # row wins), and once with another size.
    journal.write(_sha(3), 1003, at="2026-12-01 00:00:00")
    journal.write(_sha(4), 1004, at="2026-12-02 00:00:00", compressed=True)
    journal.write(_sha(4), 1004, at="2026-12-02 00:00:00")
    journal.write(_sha(5), 9999, at="2026-12-03 00:00:00")
    journal.write(None, 1, at="2026-12-04 00:00:00")
    journal.write(12345, 1, at="2026-12-04 00:00:01")  # a number for a hash
    journal.write(_sha(61).upper(), 1061)  # stored upper-case: an IN of hashes never matched it
    for number in (2, 6, 70):
        journal.cover(_sha(number), 1000 + number, at="2026-12-05 00:00:00")
    journal.cover(_sha(8), 1008, compressed=True)
    with journal.factory.begin() as session:
        for number, undone in ((10, None), (11, "2026-12-06"), (71, None), (2, None)):
            session.execute(
                text(
                    "INSERT INTO audio_repair_receipts (operation_id, created_at, after_sha256, "
                    "after_size, undone_at) VALUES (:operation, :at, :sha, :size, :undone)"
                ),
                {
                    "operation": f"repair-{number}",
                    "at": "2026-12-07 00:00:00" if number != 2 else "2026-01-01 00:00:00",
                    "sha": _sha(number),
                    "size": 1000 + number,
                    "undone": undone,
                },
            )
        session.execute(text("INSERT INTO tranche_jobs VALUES ('t1', 'comedy follow-up')"))
        session.execute(
            text("INSERT INTO tranche_job_items VALUES ('t1', 4, :detail)"),
            {"detail": json.dumps({"full_auto": {"metadata_operation_id": operations[20]}})},
        )


def _changed_by_0836(session: Session, states: Iterable[tuple[int, str]]) -> dict[str, Any]:
    """The per-file read of 0.8.36, as it was."""

    wanted = {sha.lower(): int(size) for size, sha in states}
    if not wanted:
        return {}
    shas = sorted(wanted)
    found: dict[str, dict[str, Any]] = {}

    def note(sha: str, size: object, document: dict[str, Any]) -> None:
        if wanted.get(sha) != size:
            return
        current = found.get(sha)
        if current is None or str(document["occurred_at"]) >= str(current["occurred_at"]):
            found[sha] = document

    for start in range(0, len(shas), 500):
        chunk = shas[start : start + 500]
        for table, kind, sha_path in (
            (_FILE, "file_apply", "$.after.sha256_hex"),
            (_ARTWORK, "artwork_apply", "$.after.sha256"),
        ):
            payload_sql = journal_document_sql()
            rows = session.execute(
                text(
                    f"SELECT operation_id, occurred_at, json_extract({payload_sql}, "  # nosec B608
                    f"'{sha_path}'), json_extract({payload_sql}, '$.after.size_bytes') "
                    f"FROM {table} WHERE transaction_kind = :kind AND event_type = 'COMMITTED' "
                    f"AND json_extract({payload_sql}, '{sha_path}') IN :shas"
                ).bindparams(bindparam("shas", expanding=True)),
                {"kind": kind, "shas": chunk},
            ).all()
            for operation_id, occurred_at, sha, size in rows:
                note(
                    str(sha).lower(),
                    size,
                    {
                        "operation_id": str(operation_id),
                        "kind": "metadata" if kind == "file_apply" else "artwork",
                        "occurred_at": str(occurred_at),
                    },
                )
        rows = session.execute(
            text(
                "SELECT operation_id, created_at, after_sha256, after_size "
                "FROM audio_repair_receipts WHERE after_sha256 IN :shas AND undone_at IS NULL"
            ).bindparams(bindparam("shas", expanding=True)),
            {"shas": chunk},
        ).all()
        for operation_id, created_at, sha, size in rows:
            note(
                str(sha).lower(),
                size,
                {
                    "operation_id": str(operation_id),
                    "kind": "repair",
                    "occurred_at": str(created_at),
                },
            )
    for document in found.values():
        tranche = tranche_overlap._tranche_of(session, str(document["operation_id"]))
        if tranche is not None:
            document["tranche"] = tranche
    return found


def _queries() -> list[list[tuple[int, str]]]:
    every = [(1000 + number, _sha(number)) for number in range(75)]
    return [
        every,
        every[:1],
        [(1003, _sha(3))],
        [(1004, _sha(4).upper())],
        [(9999, _sha(5)), (1005, _sha(5))],
        [(1061, _sha(61))],
        [(1, "0" * 64), (1002, _sha(2)), (1010, _sha(10)), (1011, _sha(11))],
        [(1020, _sha(20)), (1070, _sha(70)), (1071, _sha(71)), (1008, _sha(8))],
    ]


def test_the_read_once_answers_are_the_per_file_reads(factory: sessionmaker[Session]) -> None:
    journal = _Journal(factory)
    _history(journal)
    hashes = AfterHashes()
    with factory() as session:
        for states in _queries():
            expected = _changed_by_0836(session, states)
            assert changed_by(session, states) == expected
            assert changed_by(session, states, hashes=hashes) == expected
        # One read served every lookup; the documents handed out are copies.
        assert hashes.reads == 1
        first = changed_by(session, [(1020, _sha(20))], hashes=hashes)
        assert first[_sha(20)]["tranche"]["name"] == "comedy follow-up"
        assert "tranche" not in hashes.rows(_sha(20))[0][1]
    # A new write: the next lookup reads the journals again and finds it.
    later = journal.write(_sha(20), 1020, at="2026-12-31 00:00:00")
    with factory() as session:
        found = changed_by(session, [(1020, _sha(20))], hashes=hashes)
        assert found[_sha(20)]["operation_id"] == later
        assert found == _changed_by_0836(session, [(1020, _sha(20))])
    assert hashes.reads == 2


def test_a_lookup_asks_the_journals_their_ends_once_by_index(
    factory: sessionmaker[Session],
) -> None:
    """Each lookup of a freeze asks each journal's newest and oldest sequence once (an index
    lookup each), never once per hash, and never ``min`` and ``max`` in one statement (which
    SQLite answers with a walk of the table)."""

    journal = _Journal(factory)
    _history(journal)
    statements: list[str] = []
    event.listen(
        factory.kw["bind"], "before_cursor_execute", lambda *args: statements.append(str(args[2]))
    )
    hashes = AfterHashes()
    with factory() as session:
        changed_by(session, [(1000 + number, _sha(number)) for number in range(75)], hashes=hashes)
        ends = [sql for sql in statements if "(sequence)" in sql and "FROM" in sql]
        assert len(ends) == 4
        assert not any("min(sequence)" in sql and "max(sequence)" in sql for sql in ends)
        with factory.kw["bind"].connect() as connection:
            for sql in ends:
                plan = " ".join(
                    str(row[-1]) for row in connection.exec_driver_sql("EXPLAIN QUERY PLAN " + sql)
                )
                assert "SCAN" not in plan or "COVERING INDEX" in plan or "SEARCH" in plan, plan


def test_the_read_in_workers_is_the_read_here(
    factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    journal = _Journal(factory)
    _history(journal)
    monkeypatch.setattr(worker_reads, "MINIMUM_ROWS", 0)
    monkeypatch.setattr(parallel_work, "configured_worker_processes", lambda: 2)
    monkeypatch.setattr(worker_reads, "configured_worker_processes", lambda: 2)
    started = parallel_work.SHARED_POOL.started
    hashes = AfterHashes()
    with factory() as session:
        for states in _queries():
            assert changed_by(session, states, hashes=hashes) == _changed_by_0836(session, states)
    assert parallel_work.SHARED_POOL.started == started + 1  # the slices went to workers
    assert hashes.reads == 1
