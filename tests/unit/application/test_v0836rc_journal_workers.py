"""0.8.36 (part RC): the Tools audits' whole-journal loads decode in worker processes, by
slices of the journal's sequence, and give exactly what the one read gives.

``credits_audit.load_write_journal`` (credits, comment frames, duplicates) and
``release_id_audit.load_write_index`` (release ids, stale frames) are compared, read in this
process and read by two worker processes, on one synthetic journal: renames, rename chains,
undone writes, unreadable payloads, recovered commits kept once, cover writes, tag snapshots
(and PREPARED events without one), decisions of research and of transaction-only providers,
missing decisions and candidates, and releases whose album titles agree or not.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from tests.unit.application.test_v08xl_narrow_journal import _Journal

from beatneat.application import parallel_work, worker_reads
from beatneat.application.credits_audit import load_write_journal
from beatneat.application.release_id_audit import load_write_index

_RELEASE = "0" * 8 + "-1111-2222-3333-" + "4" * 12


@pytest.fixture
def journal(tmp_path: Path) -> _Journal:
    engine = create_engine(f"sqlite:///{tmp_path / 'journal.sqlite3'}")
    with engine.begin() as connection:
        for table in ("file_transaction_events", "artwork_transaction_events"):
            connection.execute(
                text(
                    f"CREATE TABLE {table} (sequence INTEGER PRIMARY KEY AUTOINCREMENT, "
                    "operation_id VARCHAR(32) NOT NULL, event_index INTEGER NOT NULL, "
                    "parent_operation_id VARCHAR(32), transaction_kind VARCHAR(24) NOT NULL, "
                    "event_type VARCHAR(32) NOT NULL, payload_document TEXT NOT NULL, "
                    "payload_compressed BLOB, occurred_at DATETIME NOT NULL)"
                )
            )
            connection.execute(
                text(f"CREATE INDEX ix_{table}_type ON {table} (event_type, sequence)")
            )
        connection.execute(
            text(
                "CREATE TABLE review_decisions (id TEXT PRIMARY KEY, provider TEXT, "
                "candidate_id TEXT, origin TEXT)"
            )
        )
        connection.execute(
            text(
                "CREATE TABLE identification_candidates (id TEXT PRIMARY KEY, provider TEXT, "
                "album TEXT, provider_release_id TEXT)"
            )
        )
    return _Journal(sessionmaker(bind=engine))


def _apply(
    journal: _Journal,
    operation: str,
    source: Path,
    target: Path | str,
    *,
    index: int,
    state: bool,
) -> None:
    if state:
        journal.event(operation, "PREPARED", {"tag_before_state": {"title": operation}})
    elif index % 4 == 0:
        journal.event(operation, "PREPARED", {"tag_before_state": "not an object"})
    manifest = {
        "managed_values": {
            "composer": "X" if index % 2 else None,
            "producer": "Y" if index % 3 == 0 else None,
            "album": f"Album {index % 5}",
            "album_artist": f"Act {index % 3}",
            "artist": f"Act {index % 3}",
            "musicbrainz": {"release_id": _RELEASE} if index % 2 else None,
        },
        "decision_id": f"decision-{index % 23}" if index % 6 else None,
    }
    journal.event(
        operation,
        "COMMITTED",
        {
            "source": str(source),
            "target": str(target),
            "backup": None,
            "before": {"size_bytes": 10 + index, "sha256_hex": "a" * 64},
            "after": {"size_bytes": 11 + index, "modified_time_ns": 7, "sha256_hex": "b" * 64},
            "manifest_document": json.dumps(manifest),
            "review_candidate_id": f"candidate-{index % 17}" if index % 5 == 0 else None,
        },
    )


def _history(journal: _Journal, root: Path) -> None:
    for index in range(160):
        folder = root / f"Act {index % 7}"
        name = folder / f"{index:03d}.mp3"
        if index % 9 == 0:  # renamed, then renamed again
            _apply(
                journal, f"r{index}a", name, name.with_suffix(".tmp.mp3"), index=index, state=True
            )
            _apply(
                journal, f"r{index}b", name.with_suffix(".tmp.mp3"), name, index=index, state=False
            )
        else:
            _apply(journal, f"w{index}", name, name, index=index, state=index % 3 != 0)
        if index % 11 == 0:
            journal.event(
                f"u{index}", "COMMITTED", {"restored": True}, kind="file_undo", parent=f"w{index}"
            )
        if index % 13 == 0:
            journal.event(f"bad{index}", "COMMITTED", "{not json")
        if index % 10 == 0:
            journal.cover(f"c{index}", name)
        if index % 17 == 0:  # a recovered commit of the same operation: kept once
            journal.event(
                f"w{index}",
                "RECOVERED_COMMITTED",
                {
                    "source": str(name),
                    "target": str(name),
                    "before": {"size_bytes": 1, "sha256_hex": "e" * 64},
                    "manifest_document": json.dumps({"managed_values": {"album": "Other"}}),
                },
            )
    with journal.factory.begin() as session:
        for number in range(23):
            if number % 7 == 3:
                continue  # a decision that is gone
            session.execute(
                text("INSERT INTO review_decisions VALUES (:id, :provider, :candidate, :origin)"),
                {
                    "id": f"decision-{number}",
                    "provider": "manual_values" if number % 5 == 0 else "musicbrainz",
                    "candidate": f"candidate-{number % 17}",
                    "origin": "review",
                },
            )
        for number in range(17):
            if number % 6 == 5:
                continue  # a candidate that is gone
            session.execute(
                text("INSERT INTO identification_candidates VALUES (:id, :provider, :album, :rel)"),
                {
                    "id": f"candidate-{number}",
                    "provider": "musicbrainz",
                    "album": f"Album {number % 5}" if number % 4 else "Another album",
                    "rel": _RELEASE if number % 2 else None,
                },
            )


@pytest.fixture(autouse=True)
def _no_worker_left_behind() -> Iterator[None]:
    parallel_work.shutdown_worker_pool(wait_seconds=5.0)
    yield
    parallel_work.shutdown_worker_pool(wait_seconds=5.0)


def _in_workers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(worker_reads, "MINIMUM_ROWS", 0)


def test_the_credits_journal_read_in_workers_is_the_one_read(
    journal: _Journal, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _history(journal, tmp_path / "Music")
    for before_states in (True, False):
        here = load_write_journal(journal.factory, before_states=before_states, processes=1)
        with monkeypatch.context() as patch:
            _in_workers(patch)
            started = parallel_work.SHARED_POOL.started
            there = load_write_journal(journal.factory, before_states=before_states, processes=2)
            assert parallel_work.SHARED_POOL.started >= started + (0 if started else 1)
        assert list(there.by_target.items()) == list(here.by_target.items())
        assert (there.writes_read, there.undone, there.roots) == (
            here.writes_read,
            here.undone,
            here.roots,
        )
        assert sum(len(writes) for writes in here.by_target.values()) > 150
        assert (
            any(write.before_state for writes in here.by_target.values() for write in writes)
            is before_states
        )


def test_the_release_id_index_read_in_workers_is_the_one_read(
    journal: _Journal, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _history(journal, tmp_path / "Music")
    here = load_write_index(journal.factory, processes=1)
    with monkeypatch.context() as patch:
        _in_workers(patch)
        there = load_write_index(journal.factory, processes=2)
    assert list(there.by_target.items()) == list(here.by_target.items())
    assert list(there.candidates.items()) == list(here.candidates.items())
    assert list(there.release_titles.items()) == list(here.release_titles.items())
    assert (there.writes_read, there.undone) == (here.writes_read, here.undone)
    assert here.candidates and here.release_titles
    assert any(write.provider == "manual_values" for w in here.by_target.values() for write in w)


def test_a_rehearsal_or_a_memory_database_is_read_here(journal: _Journal) -> None:
    memory: Any = sessionmaker(bind=create_engine("sqlite://"))
    assert worker_reads.worker_database(memory) is None
    assert worker_reads.worker_database(journal.factory) is not None
    assert worker_reads.key_slices(1, 10, 3) == [(1, 4), (5, 8), (9, 10)]
    assert worker_reads.key_slices(5, 4, 3) == []
    assert worker_reads.slice_processes(10, 8) == 1
    assert worker_reads.slice_processes(worker_reads.MINIMUM_ROWS, 3) == 3


def test_the_journal_index_read_in_workers_is_the_one_read(
    journal: _Journal, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.credits_audit import read_journal_index

    _history(journal, tmp_path / "Music")
    journal.event("unnamed", "COMMITTED", {"source": "x", "target": "C:\\"})
    here = read_journal_index(journal.factory, (1, 2, 3, 4), parallel=False)
    with monkeypatch.context() as patch:
        _in_workers(patch)
        there = read_journal_index(journal.factory, (1, 2, 3, 4), processes=2)
    assert list(there.events.items()) == list(here.events.items())
    assert there.by_name == here.by_name and list(there.by_name) == list(here.by_name)
    assert (there.unnamed, there.covers, there.undone, there.undone_covers) == (
        here.unnamed,
        here.covers,
        here.undone,
        here.undone_covers,
    )
    assert here.covers and here.undone
