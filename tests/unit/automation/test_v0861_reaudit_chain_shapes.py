"""0.8.61 (T0964): the kept-copy chain on the shapes the production journal has.

An in-memory database holds only the tables the chain reads (inventory, path history and the
filename, Apply and cover journals, moved folders), as the reviewer's probe did:

* a rename then a removal of the renamed copy leads to the copy that removal kept;
* a scan that reuses the renamed copy's record for another file never moves the chain past the
  renamed copy's own removal (same or different size);
* a copy replaced at its new name before any removal stops the chain (no successor);
* a cover written in place between a rename and a later Apply keeps the chain (its before and
  after hashes bind the copy across it), and a write the journal does not explain stops it;
* a share that reports whole seconds after the file is closed still matches the recorded time;
* a long chain and a cycle resolve quickly and finitely.
"""

from __future__ import annotations

import importlib.util
import json
import os
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from sqlalchemy import event
from sqlalchemy.orm import sessionmaker

from beatneat.automation.duplicate_reaudit import (
    DuplicateReaudit,
    Removal,
    _KeptCopy,
    _same_identity,
)
from beatneat.db.engine import register_sqlite_validation_functions
from beatneat.db.inventory_path_history import inventory_path_history
from beatneat.db.models import (
    ArtworkTransactionEventModel,
    FilenameRenameEventModel,
    FileTransactionEventModel,
    InventoryRecordModel,
)
from beatneat.db.repositories import normalize_path

T0 = datetime(2026, 9, 1)
D_BEFORE, D_MOVED, D_OTHER, D_COVER, D_TAGS = (str(n) * 64 for n in range(1, 6))
# Absolute paths of this computer, as its journals keep them (C:\m on Windows, /m on Linux).
M = Path("C:/m") if os.name == "nt" else Path("/m")
P, P2 = str(M / "a" / "x.mp3"), str(M / "b" / "x.mp3")
Q, Z = str(M / "q" / "x.mp3"), str(M / "z" / "y.mp3")
OP_RENAME, OP_COVER, OP_TAGS = ("a" * 32, "b" * 32, "c" * 32)
SECOND = 1_000_000_000


def _factory() -> sessionmaker[sa.orm.Session]:
    engine = sa.create_engine("sqlite://")
    event.listen(engine, "connect", lambda conn, _rec: register_sqlite_validation_functions(conn))
    for table in (
        InventoryRecordModel.__table__,
        inventory_path_history,
        FileTransactionEventModel.__table__,
        FilenameRenameEventModel.__table__,
        ArtworkTransactionEventModel.__table__,
    ):
        table.create(engine)  # type: ignore[attr-defined]
    with engine.begin() as connection:
        # 0.9.13: the chain reads moved music folders too. Nothing moved here.
        connection.exec_driver_sql("CREATE TABLE music_folder_moves (id, move_id, state)")
        connection.exec_driver_sql(
            "CREATE TABLE music_folder_move_songs (move, inventory_record_id, old_path, old_key,"
            " old_size, old_time, new_path, new_key, new_size, new_time, sha256, outcome, proof,"
            " taken)"
        )
    return sessionmaker(engine)


def _record(session: sa.orm.Session, path: str, size: int, *, status: str = "unavailable") -> None:
    session.add(
        InventoryRecordModel(
            id=1,
            path=path,
            normalized_path=normalize_path(Path(path)),
            filename=Path(path).name,
            size_bytes=size,
            modified_time_ns=7 * SECOND + 123,
            status=status,
            discovered_at=T0 - timedelta(days=30),
        )
    )
    session.execute(
        inventory_path_history.insert().values(
            inventory_record_id=1,
            normalized_path=normalize_path(Path(P)),
            path=P,
            reason="apply",
            operation_id=None,
            recorded_at=T0 + timedelta(days=1),
        )
    )


def _apply(
    session: sa.orm.Session,
    operation: str,
    source: str,
    target: str,
    when: datetime,
    before: str,
    after: str,
    size: int = 4000,
) -> None:
    payload = {
        "source": source,
        "target": target,
        "before": {"sha256_hex": before},
        "after": {"size_bytes": size, "modified_time_ns": 7 * SECOND + 123, "sha256_hex": after},
    }
    session.execute(
        FileTransactionEventModel.__table__.insert().values(
            operation_id=operation,
            event_index=9,
            transaction_kind="file_apply",
            event_type="COMMITTED",
            payload_document=json.dumps(payload),
            occurred_at=when,
        )
    )


def _cover(session: sa.orm.Session, path: str, when: datetime, before: str, after: str) -> None:
    payload = {
        "source_path": path,
        "before": {"size_bytes": 4000, "modified_time_ns": 7 * SECOND, "sha256": before},
        "after": {"size_bytes": 4100, "modified_time_ns": 8 * SECOND + 5, "sha256": after},
    }
    session.execute(
        ArtworkTransactionEventModel.__table__.insert().values(
            operation_id=OP_COVER,
            event_index=7,
            transaction_kind="artwork_apply",
            event_type="COMMITTED",
            payload_document=json.dumps(payload),
            occurred_at=when,
        )
    )


def _removal(
    operation: str, sequence: int, path: str, kept: str, size: int, when: datetime, sha: str
) -> Removal:
    return Removal(
        operation_id=operation,
        run_id="r" + operation,
        batch_run_id=None,
        group_id="g" + operation,
        path=path,
        recovery_path=None,
        size_bytes=size,
        destination="managed_recovery",
        kept_path=kept,
        album_rule=None,
        album_decision=None,
        album_unit_id=None,
        proof_kind=None,
        sequence=sequence,
        occurred_at=when,
        recovery_sha256=sha,
    )


def _resolve(
    factory: sessionmaker[sa.orm.Session], removals: list[Removal]
) -> dict[str, _KeptCopy]:
    service = SimpleNamespace(session_factory=factory)
    return DuplicateReaudit(service)._kept_paths(removals, set())  # type: ignore[arg-type]


def _first() -> Removal:
    return _removal("a", 1, str(M / "c" / "x1.mp3"), P, 3000, T0, D_OTHER)


def test_a_renamed_then_removed_copy_leads_to_the_copy_its_removal_kept() -> None:
    factory = _factory()
    with factory.begin() as session:
        _record(session, P2, 4000)
        _apply(session, OP_RENAME, P, P2, T0 + timedelta(days=1, seconds=1), D_BEFORE, D_MOVED)
    later = _removal("l", 2, P2, Q, 4000, T0 + timedelta(days=2), D_MOVED)

    assert _resolve(factory, [_first(), later])["a"] == _KeptCopy(Q)


def test_a_rename_without_journal_evidence_stops_the_chain() -> None:
    factory = _factory()
    with factory.begin() as session:
        _record(session, P2, 4000)
    later = _removal("l", 2, P2, Q, 4000, T0 + timedelta(days=2), D_MOVED)

    found = _resolve(factory, [_first(), later])["a"]
    assert found.blocked and found.path == P2


@pytest.mark.parametrize("same_size", [False, True])
def test_a_record_reused_after_the_renamed_copys_removal_never_moves_the_chain(
    same_size: bool,
) -> None:
    """The reviewer's probe: X renamed P->P2 and removed at P2 for Q; Y scanned in at P2 (taking
    X's record) and removed for Z. The earlier kept copy leads to Q, never to Z."""

    factory = _factory()
    y_size = 4000 if same_size else 5000
    with factory.begin() as session:
        _record(session, P2, y_size)
        _apply(session, OP_RENAME, P, P2, T0 + timedelta(days=1, seconds=1), D_BEFORE, D_MOVED)
    removals = [
        _first(),
        _removal("l", 2, P2, Q, 4000, T0 + timedelta(days=2), D_MOVED),
        _removal("m", 3, P2, Z, y_size, T0 + timedelta(days=4), D_OTHER),
    ]

    assert _resolve(factory, removals)["a"] == _KeptCopy(Q)


def test_a_copy_replaced_at_its_new_name_before_any_removal_has_no_successor() -> None:
    factory = _factory()
    with factory.begin() as session:
        _record(session, P2, 4000)
        _apply(session, OP_RENAME, P, P2, T0 + timedelta(days=1, seconds=1), D_BEFORE, D_MOVED)
    replaced = _removal("m", 2, P2, Z, 4000, T0 + timedelta(days=4), D_OTHER)

    found = _resolve(factory, [_first(), replaced])["a"]
    assert found.blocked and found.path == P2


@pytest.mark.parametrize("explained", [True, False])
def test_a_cover_written_in_place_after_the_rename_keeps_the_chain(explained: bool) -> None:
    """Production: a renamed kept copy had its cover written, then an Apply rewrote its tags,
    then a later removal removed it. The cover journal's hashes bridge the gap."""

    factory = _factory()
    with factory.begin() as session:
        _record(session, P2, 4100)
        _apply(session, OP_RENAME, P, P2, T0 + timedelta(days=1, seconds=1), D_BEFORE, D_MOVED)
        if explained:
            _cover(session, P2, T0 + timedelta(days=2), D_MOVED, D_COVER)
        _apply(session, OP_TAGS, P2, P2, T0 + timedelta(days=3), D_COVER, D_TAGS, size=4100)
    later = _removal("l", 2, P2, Q, 4100, T0 + timedelta(days=4), D_TAGS)

    found = _resolve(factory, [_first(), later])["a"]
    if explained:
        assert found == _KeptCopy(Q)
    else:
        assert found.blocked and found.path == P2


def test_a_cover_write_at_the_old_name_after_it_was_left_is_not_the_departure() -> None:
    factory = _factory()
    with factory.begin() as session:
        _record(session, P2, 4000)
        _apply(session, OP_RENAME, P, P2, T0 + timedelta(days=1, seconds=1), D_BEFORE, D_MOVED)
        # A write in place at the old name at or after the departure belongs to another file.
        _cover(session, P, T0 + timedelta(days=1, milliseconds=500), D_OTHER, D_COVER)
    later = _removal("l", 2, P2, Q, 4000, T0 + timedelta(days=2), D_MOVED)

    assert _resolve(factory, [_first(), later])["a"] == _KeptCopy(Q)


def test_a_current_renamed_copy_carries_its_recorded_identity() -> None:
    factory = _factory()
    with factory.begin() as session:
        _record(session, P2, 4000, status="ok")
        _apply(session, OP_RENAME, P, P2, T0 + timedelta(days=1, seconds=1), D_BEFORE, D_MOVED)

    found = _resolve(factory, [_first()])["a"]
    assert found == _KeptCopy(P2, 1, (4000, 7 * SECOND + 123))


@pytest.mark.parametrize(
    ("recorded", "size", "modified", "same"),
    [
        (None, 1, 1, True),
        ((4000, 7 * SECOND + 123), 4000, 7 * SECOND + 123, True),
        # A network share reports the whole second once the file is closed.
        ((4000, 7 * SECOND + 123), 4000, 7 * SECOND, True),
        ((4000, 7 * SECOND), 4000, 7 * SECOND + 123, True),
        ((4000, 7 * SECOND + 123), 4000, 8 * SECOND, False),
        ((4000, 7 * SECOND + 123), 4000, 7 * SECOND + 124, False),
        ((4000, 7 * SECOND + 123), 4001, 7 * SECOND, False),
    ],
)
def test_the_kept_copy_identity_allows_a_whole_second_time_only(
    recorded: tuple[int, int] | None, size: int, modified: int, same: bool
) -> None:
    assert _same_identity(recorded, size, modified) is same


def test_the_history_upgrade_allows_the_same_whole_second_only() -> None:
    path = (
        Path(__file__).parents[3]
        / "src/beatneat/db/migrations/versions/0134_filename_rename_history.py"
    )
    spec = importlib.util.spec_from_file_location("filename_rename_history_0134", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def same(owner_modified: int, move_modified: int, size: int = 4000) -> bool:
        owner = module._Owner(1, T0, size, owner_modified)
        move = module._Move(P, "p", "p2", 4000, move_modified, OP_RENAME, T0)
        return bool(module._same_identity(owner, move))

    assert same(7 * SECOND + 123, 7 * SECOND + 123)
    assert same(7 * SECOND, 7 * SECOND + 123)
    assert not same(8 * SECOND, 7 * SECOND + 123)
    assert not same(7 * SECOND + 5, 7 * SECOND + 123)
    assert not same(7 * SECOND, 7 * SECOND + 123, size=4001)


def test_a_long_chain_and_a_cycle_resolve_finitely() -> None:
    factory = _factory()
    count = 20_000
    chain = [
        _removal(f"{i:06d}", i + 1, str(M / f"{i}.mp3"), str(M / f"{i + 1}.mp3"), 1, T0, D_OTHER)
        for i in range(count)
    ]
    started = time.monotonic()
    resolved = _resolve(factory, chain)
    assert time.monotonic() - started < 10
    assert resolved["000000"].path == str(M / f"{count}.mp3")

    cycle = [
        _removal("a", 1, str(M / "1.mp3"), str(M / "2.mp3"), 1, T0, D_OTHER),
        _removal("b", 2, str(M / "2.mp3"), str(M / "1.mp3"), 1, T0 + timedelta(days=1), D_OTHER),
    ]
    resolved = _resolve(factory, cycle)
    assert resolved["a"].path == resolved["b"].path == str(M / "1.mp3")
