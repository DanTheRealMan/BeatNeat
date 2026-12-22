"""The scan position is per server and per journal, independent of a queue."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError
from tests.unit.db.test_media_server_receipts import ENTRY, RUN, _conversion, database

from beatneat.db.audio_repair_repository import AudioRepairRepository
from beatneat.db.media_server_follow_up import server_scope
from beatneat.db.plex_repair_journal import NewJournalEvent

__all__ = ["database"]

SCOPE = server_scope("navidrome", "https://one.example.test")
OTHER = server_scope("navidrome", "https://two.example.test")
_PROOF = text(
    "INSERT INTO navidrome_scan_state "
    "(server_scope, starting_positions, covered_positions, proven_at, proof_kind) "
    "VALUES (:scope,:positions,:positions,123,:kind) "
    "ON CONFLICT (server_scope) DO UPDATE SET covered_positions = :positions, "
    "proven_at=123, proof_kind=:kind"
)


def test_new_journals_require_a_migration_of_saved_positions():
    from beatneat.db.navidrome_scan_state import _JOURNALS, _TRIMS

    assert {series.name for series in _JOURNALS} | {_TRIMS} == {
        "file_transaction_events",
        "filename_rename_events",
        "album_move_events",
        "artwork_transaction_events",
        "artist_image_events",
        "playlist_file_events",
        "album_cover_file_events",
        "reviewed_sidecar_settlement_events",
        "lossless_conversion_events",
        "duplicate_recovery_events",
        "format_conversion_events",
        "audio_repair_events",
        "riff_mp3_repair_events",
        "mp2_container_events",
        "audio_repair_receipts",
    }, "Migrate starting_positions and covered_positions for every existing server first."


def test_an_accepted_reply_and_bad_addresses_cannot_be_stored_as_proof(database):
    for scope, kind in (
        (SCOPE, "accepted"),
        (SCOPE, "full-selective"),
        ("address", "full"),
        (SCOPE, None),
    ):
        with pytest.raises(IntegrityError), database.begin() as session:
            session.execute(_PROOF, {"scope": scope, "positions": "{}", "kind": kind})


def test_a_concurrent_commit_waits_for_the_next_snapshot(database, tmp_path: Path):
    from beatneat.db.navidrome_scan_state import read_scan_snapshot

    _settings(database)
    engine = database.kw["bind"]
    source = tmp_path / "Music" / "Track.wav"
    wrote = False

    def between_journals(connection, cursor, statement, parameters, context, many):
        nonlocal wrote
        if not wrote and "filename_rename_events" in statement:
            wrote = True
            _conversion(
                database,
                source,
                source.with_suffix(".flac"),
                tmp_path / "Recovery",
                retire_source=True,
            )

    event.listen(engine, "before_cursor_execute", between_journals)
    try:
        before = read_scan_snapshot(database, SCOPE)
    finally:
        event.remove(engine, "before_cursor_execute", between_journals)
    assert wrote and not before.events
    assert dict(before.positions)["format_conversion_events"] == 0
    after = read_scan_snapshot(database, SCOPE)
    assert dict(after.positions)["format_conversion_events"] == 3
    assert [row.operation_id for row in after.events] == [ENTRY]


def test_one_snapshot_bounds_every_journal_and_keeps_apply_and_undo(database, tmp_path: Path):
    from beatneat.db.navidrome_scan_state import read_scan_snapshot

    source = tmp_path / "Music" / "Track.wav"
    empty = read_scan_snapshot(database, SCOPE)
    assert empty.covered is None and not empty.events
    assert not any(dict(empty.positions).values())
    with database.begin() as session:
        session.execute(
            _PROOF,
            {"scope": SCOPE, "positions": json.dumps(dict(empty.positions)), "kind": "quick"},
        )
    journal = _conversion(
        database, source, source.with_suffix(".flac"), tmp_path / "Recovery", retire_source=True
    )
    proof = {"size": 12, "sha256": "d" * 64}
    journal.append(NewJournalEvent(ENTRY, "UNDO_STARTED", RUN, str(source), "Undo started", proof))
    journal.append(NewJournalEvent(ENTRY, "UNDONE", RUN, str(source), "Original restored", proof))
    statements = []

    def observe(connection, cursor, statement, parameters, context, many):
        statements.append(statement.strip().lower())

    engine = database.kw["bind"]
    event.listen(engine, "before_cursor_execute", observe)
    try:
        snapshot = read_scan_snapshot(database, SCOPE)
    finally:
        event.remove(engine, "before_cursor_execute", observe)
    assert "begin" in statements
    assert all("media_server_follow_up_events" not in statement for statement in statements)
    assert snapshot.covered == empty.positions
    assert dict(snapshot.positions)["format_conversion_events"] == 5
    assert dict(snapshot.positions)["filename_rename_events"] == 0
    assert [(row.operation_id, row.event_type) for row in snapshot.events] == [
        (ENTRY, "COMMITTED"),
        (ENTRY, "UNDONE"),
    ]
    assert read_scan_snapshot(database, OTHER).covered is None
    with database.begin() as session:
        session.execute(
            text("UPDATE navidrome_scan_state SET covered_positions = :positions"),
            {"positions": json.dumps(dict(snapshot.positions))},
        )
    assert not read_scan_snapshot(database, SCOPE).events


@pytest.mark.parametrize("bad", ["missing", "boolean", "ahead", "unknown", "duplicate"])
def test_a_gap_in_saved_positions_is_never_treated_as_proof(database, bad):
    from beatneat.db.navidrome_scan_state import read_scan_snapshot

    positions = dict(read_scan_snapshot(database, SCOPE).positions)
    name = "file_transaction_events"
    if bad == "missing":
        del positions[name]
    elif bad == "unknown":
        positions["other_table"] = 0
    elif bad != "duplicate":
        positions[name] = True if bad == "boolean" else 10
    saved = json.dumps(positions)
    if bad == "duplicate":
        saved = saved[:-1] + f', "{name}": 0}}'
    with database.begin() as session:
        session.execute(_PROOF, {"scope": SCOPE, "positions": saved, "kind": "full"})
    with pytest.raises(ValueError, match="position"):
        read_scan_snapshot(database, SCOPE)


def test_trim_and_undo_move_the_same_receipt_beyond_the_last_scan(database, tmp_path: Path):
    from beatneat.db.navidrome_scan_state import read_scan_snapshot

    _settings(database)

    def position():
        snapshot = read_scan_snapshot(database, SCOPE)
        return dict(snapshot.positions)["audio_repair_receipts"], [
            (event.operation_id, event.event_type) for event in snapshot.events
        ]

    with database.begin() as session:
        store = AudioRepairRepository(session)
        for op in (ENTRY, RUN):
            store.add(
                operation_id=op,
                inventory_record_id=None,
                path=tmp_path / f"{op}.mp3",
                removed_bytes=4,
                before_size=16,
                before_sha256="c" * 64,
                after_size=12,
                after_sha256="d" * 64,
                backup_path=None,
                state="pending",
            )
        assert store.roll_back(RUN, project=True)
    assert position() == (0, [])
    with database.begin() as session:
        assert AudioRepairRepository(session).finish(ENTRY)
    assert position() == (1, [(ENTRY, "REPAIRED")])
    saved = read_scan_snapshot(database, SCOPE)
    with database.begin() as session:
        session.execute(
            _PROOF, {"scope": SCOPE, "positions": json.dumps(dict(saved.positions)), "kind": "full"}
        )
        store = AudioRepairRepository(session)
        store.projected(ENTRY, backup_path=None)
        assert store.begin_undo(ENTRY, after_modified_time_ns=12)
        assert store.cancel_undo(ENTRY)
    assert position() == (1, [])
    with database.begin() as session:
        store = AudioRepairRepository(session)
        assert store.begin_undo(ENTRY, after_modified_time_ns=12)
        assert store.finish_undo(ENTRY)
    assert position() == (2, [(ENTRY, "UNDONE")])
    with database.begin() as session:
        for query in (
            "SELECT MAX(scan_generation) FROM audio_repair_receipts",
            "SELECT operation_id FROM audio_repair_receipts WHERE scan_generation > 1",
        ):
            plan = session.execute(text("EXPLAIN QUERY PLAN " + query))
            assert any("ix_audio_repair_receipts_scan" in row[3] for row in plan)
    with pytest.raises(IntegrityError), database.begin() as session:
        session.execute(text("UPDATE audio_repair_receipts SET scan_generation = -1"))


def test_finished_legacy_trims_and_undos_each_trigger_a_new_generation(database, tmp_path):
    from beatneat.db.navidrome_scan_state import read_scan_snapshot

    _settings(database)
    with database.begin() as session:
        store = AudioRepairRepository(session)
        for op in (ENTRY, RUN):
            store.add(
                operation_id=op,
                inventory_record_id=None,
                path=tmp_path / f"{op}.mp3",
                removed_bytes=4,
                before_size=16,
                before_sha256="c" * 64,
                after_size=12,
                after_sha256="d" * 64,
                backup_path=None,
            )
        store.mark_undone(ENTRY)
    assert [
        (e.sequence, e.operation_id, e.event_type)
        for e in read_scan_snapshot(database, SCOPE).events
    ] == [
        (2, RUN, "REPAIRED"),
        (3, ENTRY, "UNDONE"),
    ]


def _settings(database, *, address="https://one.example.test", enabled=True, name="listener"):
    from beatneat.application.media_server_settings import NavidromeConnection
    from beatneat.config import UserSettings
    from beatneat.db.settings_repository import UserSettingsRepository

    with database.begin() as session:
        UserSettingsRepository(session).save(
            UserSettings(
                media_server_navidrome=NavidromeConnection(
                    enabled=enabled, url=address, username=name
                )
            )
        )


def test_first_connection_skips_history_and_reconnection_preserves_the_gap(database, tmp_path):
    from beatneat.db.navidrome_scan_state import read_scan_snapshot

    source = tmp_path / "Music" / "Old.wav"
    _conversion(
        database, source, source.with_suffix(".flac"), tmp_path / "Recovery", retire_source=True
    )
    _settings(database)
    statements = []

    def observe(connection, cursor, statement, parameters, context, many):
        statements.append(statement.strip().lower())

    engine = database.kw["bind"]
    event.listen(engine, "before_cursor_execute", observe)
    try:
        connected = read_scan_snapshot(database, SCOPE)
    finally:
        event.remove(engine, "before_cursor_execute", observe)
    assert connected.events == ()
    assert connected.starting == connected.positions
    assert connected.covered is None and connected.proven_at is None
    assert all("conversion_id" not in query for query in statements)
    _settings(database, enabled=False)
    source = source.with_name("New.wav")
    _conversion(
        database,
        source,
        source.with_suffix(".flac"),
        tmp_path / "Recovery",
        retire_source=True,
        operation_id=RUN,
    )
    _settings(database, address="https://two.example.test")
    other = read_scan_snapshot(database, OTHER)
    assert not other.events and other.starting == other.positions and other.covered is None
    _settings(database, name="another")
    restored = read_scan_snapshot(database, SCOPE)
    assert restored.starting == connected.starting and restored.covered is None
    assert restored.revision > connected.revision
    assert [item.operation_id for item in restored.events] == [RUN]


def test_scan_proof_and_errors_can_only_replace_the_state_they_observed(database):
    from beatneat.db.navidrome_scan_state import read_scan_snapshot, save_scan_result

    _settings(database)
    initial = read_scan_snapshot(database, SCOPE)
    _settings(database, enabled=False)
    assert not save_scan_result(database, initial, proven_at=10, proof_kind="quick")
    _settings(database)
    assert not save_scan_result(database, initial, proven_at=10, proof_kind="quick")
    current = read_scan_snapshot(database, SCOPE)
    assert save_scan_result(database, current, problem="busy", next_attempt_at=123)
    assert not save_scan_result(database, current, proven_at=20, proof_kind="full")
    waiting = read_scan_snapshot(database, SCOPE)
    assert waiting.next_attempt_at == 123 and waiting.problem == "busy"
    assert waiting.covered is None
    assert save_scan_result(database, waiting, proven_at=131, proof_kind="full")
    assert not save_scan_result(database, waiting, problem="connection", next_attempt_at=150)
    proven = read_scan_snapshot(database, SCOPE)
    assert proven.proven_at == 131 and proven.proof_kind == "full"
    assert proven.covered == waiting.positions
    assert proven.problem is None and proven.next_attempt_at is None
    assert save_scan_result(database, proven, problem="scan_error", next_attempt_at=3800)
    assert read_scan_snapshot(database, SCOPE).covered == proven.covered


def test_an_edit_rolled_back_with_its_settings_does_not_start_scan_tracking(database):
    from beatneat.application.media_server_settings import NavidromeConnection
    from beatneat.config import UserSettings
    from beatneat.db.navidrome_scan_state import read_scan_snapshot
    from beatneat.db.settings_repository import UserSettingsRepository

    with database() as session:
        UserSettingsRepository(session).save(
            UserSettings(
                media_server_navidrome=NavidromeConnection(
                    enabled=True, url="https://one.example.test"
                )
            )
        )
        assert session.scalar(text("SELECT COUNT(*) FROM navidrome_scan_state")) == 1
        session.rollback()
    assert read_scan_snapshot(database, SCOPE).starting is None
