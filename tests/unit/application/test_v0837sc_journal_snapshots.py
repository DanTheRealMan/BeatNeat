"""0.8.37 (part SC): the write journal keeps each write's tag snapshot as text, parsed on use.

``credits_audit.load_write_journal`` decodes the journal in worker processes (0.8.36, part RC);
each slice crossed back with its writes' tag snapshots as parsed documents, and unpickling them
was most of a 17 s whole-journal read on production's copy (151,804 snapshots), although an
audit reads only the few its chains reach. A slice now carries each snapshot as its compact JSON
text; :attr:`JournalWrite.before_state` parses it when read, into exactly the document the
PREPARED event held. The narrowed journal (``extend_write_journal``) keeps the same text.
"""

from __future__ import annotations

import json
import pickle
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.unit.application.test_v08xl_narrow_journal import _Journal
from tests.unit.application.test_v0836rc_journal_workers import _history
from tests.unit.application.test_v0836rc_journal_workers import (
    journal as journal,
)

from beatneat.application import parallel_work, worker_reads
from beatneat.application.credits_audit import (
    JournalWrite,
    _journal_slice,
    load_write_journal,
    parse_before_state,
)
from beatneat.application.worker_reads import worker_database


@pytest.fixture(autouse=True)
def _no_worker_left_behind() -> Iterator[None]:
    parallel_work.shutdown_worker_pool(wait_seconds=5.0)
    yield
    parallel_work.shutdown_worker_pool(wait_seconds=5.0)


def _snapshots(journal: _Journal) -> dict[str, dict[str, object]]:
    """Each operation's PREPARED tag snapshot as the payload holds it (the last one wins)."""

    from sqlalchemy import text

    found: dict[str, dict[str, object]] = {}
    with journal.factory() as session:
        for operation, document in session.execute(
            text(
                "SELECT operation_id, payload_document FROM file_transaction_events "
                "WHERE event_type = 'PREPARED' ORDER BY sequence"
            )
        ):
            state = json.loads(document).get("tag_before_state")
            if isinstance(state, dict):
                found[str(operation)] = state
    return found


def test_a_slice_carries_each_snapshot_as_text(journal: _Journal, tmp_path: Path) -> None:
    _history(journal, tmp_path / "Music")
    database = worker_database(journal.factory)
    assert database is not None
    states, rows = _journal_slice(("file", database, 0, 10**9, True, ()))
    assert states and all(isinstance(value, str) for value in states.values())
    expected = _snapshots(journal)
    assert {key: json.loads(value) for key, value in states.items()} == {
        key: value for key, value in expected.items() if key in states
    }
    # Text pickles as one object per snapshot (a parsed document: one per key, list and value).
    assert len(pickle.dumps(states)) < len(pickle.dumps(expected)) * 2
    assert rows


def test_every_write_parses_back_the_payloads_snapshot(
    journal: _Journal, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _history(journal, tmp_path / "Music")
    expected = _snapshots(journal)
    here = load_write_journal(journal.factory, processes=1)
    with monkeypatch.context() as patch:
        patch.setattr(worker_reads, "MINIMUM_ROWS", 0)
        there = load_write_journal(journal.factory, processes=2)
    assert list(there.by_target.items()) == list(here.by_target.items())
    seen = 0
    for writes in here.by_target.values():
        for write in writes:
            if write.kind != "metadata":
                assert write.before_state_text is None
                continue
            if write.operation_id in expected:
                assert isinstance(write.before_state_text, str)
                assert write.before_state == expected[write.operation_id]
                assert write.document()["journaled_before_state"] is True
                seen += 1
            else:
                assert write.before_state is None
    assert seen > 20


def test_the_text_round_trips_any_json_document() -> None:
    document = {
        "tag_system": "id3v2.4",
        "items": [["TIT2", "Ünïcødé ✓", None], ["TXXX", "a\u0000b", "desc"]],
        "omitted": 3,
        "ratio": 0.1,
        "large": 2**63,
    }
    text = json.dumps(document, ensure_ascii=False, separators=(",", ":"))
    assert parse_before_state(text) == document
    assert parse_before_state(None) is None
    write = JournalWrite(
        operation_id="a" * 32,
        sequence=1,
        kind="metadata",
        occurred_at="2026-11-22",
        source="M:\\Music\\Artist\\Album\\01 Title.mp3",
        target="M:\\Music\\Artist\\Album\\01 Title.mp3",
        backup=None,
        before_size=1,
        before_sha256="b" * 64,
        after_size=2,
        after_modified_time_ns=3,
        after_sha256="c" * 64,
        before_state_text=text,
    )
    assert write.before_state == document
