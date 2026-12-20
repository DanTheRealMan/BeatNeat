"""0.8.9 (Activity and Tools): Activity's reads stay exact and use their indexes.

* The Undo-target walk from the newest event back (``newest_undoable_sequence``) gives the same
  Apply as the full rule (``latest_undoable_sequence``) on random journals, including failed and
  in-progress Undo claims and recovered commits.
* The facts and members queries walk the operation index, never the event-type index (which
  read every terminal event of the journal for each chunk of operations).
* The decision lookup uses ``ix_file_event_apply_decision_id``, the column the file store reads
  too (0.8.36, part JX: the JSON expression index of 0064 is gone).
"""

from __future__ import annotations

import json
import random
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event

from beatneat.db.activity_repository import (
    APPLY_DECISION_COLUMN,
    ActivityRepository,
    _fact_from_payload,
    _parsed_fact,
    _paths_from_payload,
    plain_word,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import (
    APPLY_DECISION_COLUMN as STORE_DECISION_COLUMN,
)
from beatneat.db.undo_eligibility import (
    COMMITTED_APPLY_EVENTS,
    JournalHead,
    latest_undoable_sequence,
    newest_undoable_sequence,
)

FAILED = frozenset({"ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED"})


def _journal(seed: int) -> list[JournalHead]:
    """A random journal: Applies that commit, fail or stay open, and Undos of committed Applies
    that commit, fail or stay open; events interleave."""

    rng = random.Random(seed)
    rows: list[JournalHead] = []
    open_operations: list[tuple[str, str, str | None, list[str]]] = []
    committed: list[str] = []
    sequence = 0
    for index in range(rng.randint(1, 40)):
        if committed and rng.random() < 0.35:
            parent = rng.choice(committed)
            end = rng.choice(["COMMITTED", "ROLLED_BACK", "ABORTED", "PREPARED"])
            open_operations.append((f"u{index}", "file_undo", parent, ["INTENT_RECORDED", end]))
        else:
            end = rng.choice(["COMMITTED", "COMMITTED", "RECOVERED_COMMITTED", "ROLLED_BACK"])
            open_operations.append((f"a{index}", "file_apply", None, ["INTENT_RECORDED", end]))
        # Advance a random open operation by one event.
        while open_operations and rng.random() < 0.7:
            position = rng.randrange(len(open_operations))
            operation, kind, parent, remaining = open_operations[position]
            sequence += 1
            event_type = remaining.pop(0)
            rows.append((sequence, operation, parent, kind, event_type))
            if not remaining:
                open_operations.pop(position)
                if kind == "file_apply" and event_type in COMMITTED_APPLY_EVENTS:
                    committed.append(operation)
    for operation, kind, parent, remaining in open_operations:
        for event_type in remaining:
            sequence += 1
            rows.append((sequence, operation, parent, kind, event_type))
            if kind == "file_apply" and event_type in COMMITTED_APPLY_EVENTS:
                committed.append(operation)
    return rows


@pytest.mark.parametrize("seed", range(300))
def test_the_walk_from_the_newest_event_matches_the_full_rule(seed: int) -> None:
    rows = _journal(seed)
    expected = latest_undoable_sequence(
        rows, apply_kind="file_apply", undo_kind="file_undo", failed_undo_events=FAILED
    )

    def consuming_elsewhere(operation: str) -> bool:
        latest: dict[str, JournalHead] = {}
        for row in rows:
            if row[3] == "file_undo" and row[2] == operation:
                latest[row[1]] = row
        return any(row[4] not in FAILED for row in latest.values())

    for check in (None, consuming_elsewhere):
        assert (
            newest_undoable_sequence(
                reversed(rows),
                apply_kind="file_apply",
                undo_kind="file_undo",
                undo_consumes=lambda event_type: event_type not in FAILED,
                consuming_undo_elsewhere=check,
            )
            == expected
        )


def test_the_walk_stops_at_the_answer() -> None:
    rows: list[JournalHead] = [
        (sequence, f"a{sequence}", None, "file_apply", "COMMITTED") for sequence in range(1, 1001)
    ]
    read: list[int] = []

    def newest_first() -> Iterator[JournalHead]:
        for row in reversed(rows):
            read.append(row[0])
            yield row

    assert (
        newest_undoable_sequence(
            newest_first(),
            apply_kind="file_apply",
            undo_kind="file_undo",
            undo_consumes=lambda event_type: event_type not in FAILED,
        )
        == 1000
    )
    assert read == [1000]


def test_the_decision_lookup_uses_the_decision_column() -> None:
    assert APPLY_DECISION_COLUMN == STORE_DECISION_COLUMN == "manifest_decision_id"


@contextmanager
def _plans(engine: Any) -> Iterator[list[str]]:
    plans: list[str] = []

    def explain(
        connection: Any, _cursor: Any, statement: str, parameters: Any, *_args: Any
    ) -> None:
        if statement.lstrip().upper().startswith(("SELECT", "WITH")):
            raw = connection.connection.dbapi_connection
            rows = raw.execute(f"EXPLAIN QUERY PLAN {statement}", parameters).fetchall()
            plans.append(" | ".join(str(row[-1]) for row in rows))

    event.listen(engine, "before_cursor_execute", explain)
    try:
        yield plans
    finally:
        event.remove(engine, "before_cursor_execute", explain)


def test_facts_members_and_applies_walk_their_indexes(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(engine)
    operations = [f"{index:032x}" for index in range(3)]
    with _plans(engine) as plans, factory() as session:
        repository = ActivityRepository(session)
        repository.file_write_facts(operations)
        repository.bulk_members(operations)
        repository.removal_details(operations)
        repository.apply_events_of_decisions(["decision-1", "decision-2"])
        repository.member_facts([f"{index:032x}" for index in range(3)])
    facts, members, removals, applies, bounds, *member_reads = plans
    assert "USING INDEX ix_file_event_operation_sequence" in facts
    assert "ix_file_event_type_sequence" not in facts
    assert "USING INDEX ix_bulk_file_event_operation_sequence" in members
    assert "type_sequence" not in members
    assert "operation_sequence" in removals and "type_sequence" not in removals
    assert "USING COVERING INDEX ix_file_event_apply_decision_id" in applies
    assert "<expr>" not in applies and "AUTOMATIC" not in applies
    # A batch's members: the first and last member's bounds, then one walk of the committed
    # events between them, or (none found here) the members by operation.
    assert "ix_file_event_operation_sequence" in bounds
    assert member_reads and all(
        "type_sequence" in plan or "operation_sequence" in plan for plan in member_reads
    )
    engine.dispose()


def _canonical_payload(title: str, artist: str, album: str, target: str) -> str:
    manifest = json.dumps(
        {
            "decision_id": "decision-1",
            "managed_values": {
                "album": album,
                "artist": artist,
                "musicbrainz": {"release_id": "r"},
                "title": title,
            },
            "manifest_id": "manifest-1",
            "source": {"path": BACKSLASH.join(["M:", "Incoming", "a.mp3"])},
        },
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return json.dumps(
        {
            "manifest_document": manifest,
            "source": BACKSLASH.join(["M:", "Incoming", "a.mp3"]),
            "target": target,
        },
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    )


# A backslash, written once (the cases hold quotes and backslashes the payload escapes).
BACKSLASH = chr(92)


@pytest.mark.parametrize(
    ("title", "artist", "album", "target"),
    [
        ("Plain", "Artist", "Album", BACKSLASH.join(["M:", "Music", "Artist", "01.mp3"])),
        (
            f'Live "at" the {BACKSLASH} Hall',
            "Bj\u00f6rk & Sigur R\u00f3s",
            "\u00c4\u2014\u00f6",
            BACKSLASH.join(["M:", 'B "q"', "\u00c4", "b.mp3"]),
        ),
        (f"x{BACKSLASH * 2}y", f'{BACKSLASH}"', "\u2603", BACKSLASH.join(["M:", "x.mp3"])),
    ],
)
def test_the_payload_reader_reads_what_a_full_parse_reads(
    title: str, artist: str, album: str, target: str
) -> None:
    payload = _canonical_payload(title, artist, album, target)
    fact = _fact_from_payload("op", payload)
    assert fact == _parsed_fact("op", payload)
    assert fact is not None and (fact.title, fact.artist, fact.album) == (title, artist, album)
    assert _paths_from_payload(payload) == (BACKSLASH.join(["M:", "Incoming", "a.mp3"]), target)
    # A payload in another layout is parsed whole.
    spaced = json.dumps(json.loads(payload), indent=1)
    assert _fact_from_payload("op", spaced) == fact
    assert _fact_from_payload("op", "not json") is None


def test_plain_words_are_the_ones_payload_text_holds_as_they_are() -> None:
    assert plain_word("beatles") and plain_word("01")
    assert not plain_word("bj\u00f6rk") and not plain_word('"x')
    assert not plain_word(f"a{BACKSLASH}b")
    assert not plain_word("Beatles")
