"""The open Rename projection is derived. Its recovery evidence is append-only."""

import json
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError, OperationalError
from tests.migration_head import migration_scripts

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.pending_file_recovery import pending_recoveries

_INSERT = """
INSERT INTO filename_rename_events
    (operation_id, event_index, transaction_kind, event_type, payload_document, occurred_at)
VALUES (?, ?, 'filename_apply', ?, json_object('plan_id', ?, 'plan_document', '{}'),
        CURRENT_TIMESTAMP)
"""


_EVIDENCE = """
INSERT INTO filename_recovery_events
    (operation_id, position, filename_event_sequence, phase, evidence_document)
VALUES (?, ?, ?, ?, json_object('plan_id', ?, 'items', json_array(json(?))))
"""


def test_filename_open_backfill_guards_and_round_trip(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    scripts = migration_scripts()
    config = Config()
    config.set_main_option("script_location", str(scripts.dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    prior = "0176_review_release_projection"
    opened, closed, plan = "a" * 32, "b" * 32, "c" * 64
    read = "SELECT operation_id, event_sequence FROM pending_file_recovery"
    try:
        engine.dispose()
        command.downgrade(config, prior)
        with engine.begin() as db:
            db.exec_driver_sql(_INSERT, (opened, 1, "INTENT_RECORDED", plan))
            db.exec_driver_sql(_INSERT, (closed, 1, "INTENT_RECORDED", plan))
            db.exec_driver_sql(_INSERT, (closed, 2, "COMMITTED", plan))
        command.upgrade(config, "head")
        with engine.begin() as db:
            assert db.exec_driver_sql(read).all() == [(opened, 1)]
            for sql in (
                "DELETE FROM pending_file_recovery",
                "UPDATE pending_file_recovery SET event_sequence = 2",
                "INSERT INTO pending_file_recovery VALUES ('rename', ?, 3, '')",
            ):
                with pytest.raises(IntegrityError):
                    db.exec_driver_sql(sql, (closed,) if "?" in sql else ())
            db.exec_driver_sql(_INSERT, (opened, 2, "MEMBER_COMMITTED", plan))
            assert db.exec_driver_sql(read).all() == [(opened, 4)]
        # Nothing of this Rename is stored only here, so it goes down and comes back.
        command.downgrade(config, prior)
        command.upgrade(config, "head")
        with engine.begin() as db:
            assert db.exec_driver_sql(read).all() == [(opened, 4)]
            db.exec_driver_sql(_EVIDENCE, (opened, 0, 4, "ROLLBACK", plan, "{}"))
        with pytest.raises(RuntimeError, match=opened):
            command.downgrade(config, prior)
        with engine.begin() as db:
            db.exec_driver_sql(_INSERT, (opened, 3, "ROLLED_BACK", plan))
            assert db.exec_driver_sql(read).all() == []
        command.downgrade(config, prior)
        command.upgrade(config, "head")
        with engine.begin() as db:
            assert db.exec_driver_sql(read).all() == []
            assert db.exec_driver_sql("SELECT count(*) FROM filename_rename_events").scalar() == 5
    finally:
        engine.dispose()


def test_raw_recovery_evidence_requires_the_open_plan_and_ordered_steps(tmp_path: Path):
    engine = create_database(tmp_path / "proof.sqlite3")
    operation = "e" * 32
    plan = "d" * 64
    try:
        with engine.begin() as db:
            db.exec_driver_sql(_INSERT, (operation, 1, "INTENT_RECORDED", plan))

            def record(position, phase, items, *, identity=plan, sequence=1):
                db.exec_driver_sql(
                    "INSERT OR REPLACE INTO filename_recovery_events "
                    "(operation_id,position,filename_event_sequence,phase,evidence_document) "
                    "VALUES (?,?,?,?,?)",
                    (
                        operation,
                        position,
                        sequence,
                        phase,
                        json.dumps({"plan_id": identity, "items": items}, sort_keys=True),
                    ),
                )

            actions = [{"member": 1}, {"member": 0}]
            with pytest.raises(IntegrityError):
                record(-1, "PREFLIGHT", [], identity="f" * 64)
            record(-1, "PREFLIGHT", [])
            with pytest.raises(IntegrityError):
                record(-1, "PREFLIGHT", [])
            db.exec_driver_sql(_INSERT, (operation, 2, "MEMBER_COMMITTED", plan))
            with pytest.raises(IntegrityError):
                record(0, "ROLLBACK", actions)
            record(0, "ROLLBACK", actions, sequence=2)
            with pytest.raises(IntegrityError):
                record(2, "STEP", actions[1:], sequence=2)
            with pytest.raises(IntegrityError):
                record(1, "STEP", actions[1:], sequence=2)
            record(1, "STEP", actions[:1], sequence=2)
            record(2, "STEP", actions[1:], sequence=2)
            for sql in (
                "DELETE FROM filename_recovery_events",
                "UPDATE filename_recovery_events SET evidence_document = '{}'",
            ):
                with pytest.raises(IntegrityError, match="append-only"):
                    db.exec_driver_sql(sql)
            db.exec_driver_sql(_INSERT, (operation, 3, "ROLLED_BACK", plan))
            with pytest.raises(IntegrityError):
                record(-2, "REPORT", [], sequence=3)
    finally:
        engine.dispose()


def test_one_index_binds_unfinished_tags_covers_and_renames(tmp_path: Path) -> None:
    from sqlalchemy import text
    from tests.unit.db.test_v0836jx_journal_lookup_columns_migration import (
        _AT,
        _artwork_payload,
        _decision,
        _raw_artwork_intent,
        _seed_artwork_review,
        _seed_review_approval,
        _valid_payload,
    )

    engine = create_database(tmp_path / "common.sqlite3")
    try:
        payload = _valid_payload()
        _seed_review_approval(engine, payload)
        artwork = _artwork_payload(tmp_path, decision_id=_decision(99))
        _seed_artwork_review(engine, artwork)
        with engine.begin() as db:
            db.execute(
                text(
                    "INSERT INTO file_transaction_events (operation_id, event_index, "
                    "transaction_kind, event_type, payload_document, manifest_decision_id, "
                    "before_size_bytes, before_sha256, occurred_at) "
                    "VALUES (:operation, 1, 'file_apply', 'INTENT_RECORDED', :document, "
                    ":decision, 1, :sha, :at)"
                ),
                {
                    "operation": "a" * 32,
                    "document": json.dumps(payload, sort_keys=True, separators=(",", ":")),
                    "decision": json.loads(str(payload["manifest_document"]))["decision_id"],
                    "sha": "a" * 64,
                    "at": _AT,
                },
            )
            _raw_artwork_intent(
                db,
                operation_id="b" * 32,
                document=json.dumps(artwork, sort_keys=True, separators=(",", ":")),
                columns=True,
            )
            db.exec_driver_sql(_INSERT, ("a" * 32, 1, "INTENT_RECORDED", "f" * 64))
            rows = db.exec_driver_sql(
                "SELECT family,operation_id,event_sequence,volume "
                "FROM pending_file_recovery ORDER BY family"
            ).all()
            assert rows == [
                ("artwork", "b" * 32, 1, ""),
                ("file", "a" * 32, 1, ""),
                ("rename", "a" * 32, 1, ""),
            ]
            for sql in (
                "DELETE FROM pending_file_recovery WHERE family='file'",
                "UPDATE pending_file_recovery SET event_sequence=4 WHERE family='rename'",
                "INSERT INTO pending_file_recovery VALUES ('file',?,4,'')",
                "INSERT OR REPLACE INTO pending_file_recovery VALUES ('file',?,2,'')",
                "INSERT INTO pending_file_recovery VALUES ('artwork',?,1,'')",
                "INSERT INTO pending_file_recovery VALUES ('other',?,1,'')",
            ):
                with pytest.raises(IntegrityError):
                    db.exec_driver_sql(sql, ("a" * 32,) if "?" in sql else ())
            db.exec_driver_sql(_INSERT, ("a" * 32, 2, "ROLLED_BACK", "f" * 64))
            assert db.exec_driver_sql(
                "SELECT family FROM pending_file_recovery ORDER BY family"
            ).scalars().all() == ["artwork", "file"]
    finally:
        engine.dispose()


def test_a_stopped_rename_takes_decisions_in_turn_and_nothing_else(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "resolved.sqlite3")
    stopped, opened, plan = "a" * 32, "b" * 32, "c" * 64
    try:
        with engine.begin() as db:
            for entry in ((stopped, 1, "INTENT_RECORDED"), (stopped, 2, "RECOVERY_REQUIRED")):
                db.exec_driver_sql(_INSERT, (*entry, plan))
            db.exec_driver_sql(_INSERT, (opened, 1, "INTENT_RECORDED", plan))

            def decide(position, phase, *, operation=stopped, sequence=2, identity=plan):
                db.exec_driver_sql(
                    "INSERT OR REPLACE INTO filename_recovery_events "
                    "(operation_id,position,filename_event_sequence,phase,evidence_document) "
                    "VALUES (?,?,?,?,?)",
                    (
                        operation,
                        position,
                        sequence,
                        phase,
                        json.dumps({"plan_id": identity, "items": []}),
                    ),
                )

            for refused in (
                lambda: decide(-4, "RESOLVED", operation=opened, sequence=3),
                lambda: decide(-4, "RESOLVED", sequence=1),
                lambda: decide(-4, "RESOLVED", identity="f" * 64),
                lambda: decide(-4, "REOPENED"),
                lambda: decide(-5, "REOPENED"),
            ):
                with pytest.raises(IntegrityError):
                    refused()
            decide(-4, "RESOLVED")
            with pytest.raises(IntegrityError):
                decide(-4, "RESOLVED")
            decide(-5, "REOPENED")
            decide(-6, "RESOLVED")
    finally:
        engine.dispose()


def test_nothing_waits_in_a_library_from_before_0181(tmp_path: Path) -> None:
    """Only the missing table means "nothing waits". Any other database error stays an error."""

    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    factory = create_session_factory(engine)
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    statements: list[str] = []
    locked = False

    @event.listens_for(engine, "before_cursor_execute")
    def note(_connection, _cursor, statement, parameters, *_rest) -> None:
        statements.append(statement)
        if locked and "FROM pending_file_recovery" in statement:
            raise OperationalError(statement, parameters, Exception("database is locked"))

    def waiting() -> list[str]:
        return [item.operation_id for item in pending_recoveries(factory, include_active_renames=1)]

    try:
        assert waiting() == []
        assert not any("sqlite_schema" in item for item in statements), "no look at the schema"
        engine.dispose()
        command.downgrade(config, "0176_review_release_projection")
        assert waiting() == []
        with engine.begin() as db:
            db.exec_driver_sql(_INSERT, ("a" * 32, 1, "INTENT_RECORDED", "c" * 64))
        engine.dispose()
        command.upgrade(config, "head")
        assert waiting() == ["a" * 32], "the same session sees the upgraded library"
        locked = True
        with pytest.raises(OperationalError, match="locked"):
            waiting()
    finally:
        engine.dispose()


def test_a_downgrade_refuses_only_what_no_older_version_can_keep(tmp_path: Path) -> None:
    """A waiting change and a person's decision stop it. A superseded Rename is found again."""

    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    prior, plan = "0176_review_release_projection", "c" * 64
    waiting, marked, superseded = "a" * 32, "b" * 32, "d" * 32

    def refused(operation: str, words: str) -> None:
        engine.dispose()
        with pytest.raises(RuntimeError, match=f"{operation}.*{words}"):
            command.downgrade(config, prior)
        with engine.connect() as db:  # nothing was taken away
            assert db.exec_driver_sql("SELECT count(*) FROM pending_file_recovery").scalar_one()

    try:
        with engine.begin() as db:
            for operation in (marked, superseded):
                db.exec_driver_sql(_INSERT, (operation, 1, "INTENT_RECORDED", plan))
                db.exec_driver_sql(_INSERT, (operation, 2, "RECOVERY_REQUIRED", plan))
            db.exec_driver_sql(_INSERT, (waiting, 1, "INTENT_RECORDED", plan))
            db.exec_driver_sql(
                "INSERT INTO pending_file_recovery VALUES ('rename', ?, 5, ?)", (waiting, "D:/")
            )
            for operation, sequence, why in (
                (marked, 2, "marked_resolved"),
                (superseded, 4, "superseded"),
            ):
                decision = json.dumps({"resolution": why})
                db.exec_driver_sql(_EVIDENCE, (operation, -4, sequence, "RESOLVED", plan, decision))
        refused(waiting, "before downgrading")
        with engine.begin() as db:
            db.exec_driver_sql(_INSERT, (waiting, 2, "ROLLED_BACK", plan))
            db.exec_driver_sql(_INSERT, ("e" * 32, 1, "INTENT_RECORDED", plan))
        refused(marked, "Undo that mark")
        with engine.begin() as db:
            db.exec_driver_sql(_EVIDENCE, (marked, -5, 2, "REOPENED", plan, "{}"))
        engine.dispose()
        command.downgrade(config, prior)
        command.upgrade(config, "head")
    finally:
        engine.dispose()


def test_a_mark_takes_only_a_waiting_change_out_and_its_undo_puts_the_same_rows_back(
    tmp_path: Path,
) -> None:
    database = tmp_path / "marks.sqlite3"
    engine = create_database(database)
    waiting, opened, plan = "a" * 32, "b" * 32, "c" * 64
    read = (
        "SELECT operation_id, event_sequence, volume FROM pending_file_recovery "
        "WHERE operation_id = ? ORDER BY volume"
    )
    given_up = json.dumps({"volumes": ["D:/", "E:/"]})

    def mark(db, position, phase, *, operation=waiting, sequence=1, document=given_up):
        db.exec_driver_sql(
            "INSERT OR REPLACE INTO waiting_change_marks VALUES ('rename', ?, ?, ?, ?, ?)",
            (operation, position, sequence, phase, document),
        )

    def refused(*args, **kwargs) -> None:
        with engine.begin() as db, pytest.raises(IntegrityError):
            mark(db, *args, **kwargs)

    try:
        with engine.begin() as db:
            db.exec_driver_sql(_INSERT, (waiting, 1, "INTENT_RECORDED", plan))
            db.exec_driver_sql(_INSERT, (opened, 1, "INTENT_RECORDED", plan))
            for volume in ("D:/", "E:/"):
                db.exec_driver_sql(
                    "INSERT INTO pending_file_recovery VALUES ('rename', ?, 1, ?)",
                    (waiting, volume),
                )
            before = db.exec_driver_sql(read, (waiting,)).all()
        refused(1, "MARKED", operation=opened, sequence=2)  # open, but it doesn't wait
        refused(1, "MARKED", sequence=2)
        refused(1, "REOPENED")
        refused(2, "REOPENED")
        refused(1, "MARKED", document="{}")
        with engine.begin() as db:
            mark(db, 1, "MARKED")
            assert db.exec_driver_sql(read, (waiting,)).all() == []
        refused(1, "MARKED")
        refused(3, "MARKED")
        refused(2, "REOPENED", sequence=2)
        for sql, values in (
            ("DELETE FROM waiting_change_marks", ()),
            ("UPDATE waiting_change_marks SET event_sequence = 2", ()),
            # A recovery that still runs, and a program that still writes, have no say any more.
            ("INSERT INTO pending_file_recovery VALUES ('rename', ?, 1, 'D:/')", (waiting,)),
            (_INSERT, (waiting, 2, "MEMBER_COMMITTED", plan)),
        ):
            with engine.begin() as db, pytest.raises(IntegrityError):
                db.exec_driver_sql(sql, values)
        engine.dispose()
        config = Config()
        config.set_main_option("script_location", str(migration_scripts().dir))
        config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
        with engine.begin() as db:
            db.exec_driver_sql(_INSERT, (opened, 2, "ROLLED_BACK", plan))
        engine.dispose()
        with pytest.raises(RuntimeError, match=f"{waiting}.*Undo that mark"):
            command.downgrade(config, "0176_review_release_projection")
        with engine.begin() as db:
            mark(db, 2, "REOPENED", document="{}")
            assert db.exec_driver_sql(read, (waiting,)).all() == before
            mark(db, 3, "MARKED")
            mark(db, 4, "REOPENED", document="{}")
            db.exec_driver_sql(_INSERT, (waiting, 2, "ROLLED_BACK", plan))
            assert db.exec_driver_sql(read, (waiting,)).all() == []
        engine.dispose()
        command.downgrade(config, "0176_review_release_projection")
        command.upgrade(config, "head")
    finally:
        engine.dispose()


_MARK = "INSERT INTO waiting_change_marks VALUES ('rename', ?, 1, 1, 'MARKED', ?)"


@pytest.mark.parametrize(
    "volumes", [[], ["D:/"], ["D:/", "F:/"], ["D:/", "E:/", "D:/"], ["D:/", "E:/", None]]
)
def test_a_mark_cannot_lose_a_waiting_drive_or_make_undo_impossible(tmp_path, volumes):
    """Undo relies solely on the volumes in the mark once the waiting rows are gone."""
    engine = create_database(tmp_path / "marks.sqlite3")
    operation = "a" * 32
    try:
        with engine.begin() as db:
            db.exec_driver_sql(_INSERT, (operation, 1, "INTENT_RECORDED", "b" * 64))
            for volume in ("D:/", "E:/"):
                db.exec_driver_sql(
                    "INSERT INTO pending_file_recovery VALUES ('rename', ?, 1, ?)",
                    (operation, volume),
                )
            with pytest.raises(IntegrityError):
                db.exec_driver_sql(_MARK, (operation, json.dumps({"volumes": volumes})))
            assert db.exec_driver_sql(
                "SELECT volume FROM pending_file_recovery ORDER BY volume"
            ).scalars().all() == ["", "D:/", "E:/"]
    finally:
        engine.dispose()


def test_a_terminal_event_cannot_advance_a_marked_change(tmp_path):
    """A terminal event attempts no new pending insert. It must still respect the mark."""
    engine = create_database(tmp_path / "marks.sqlite3")
    operation, plan = "a" * 32, "b" * 64
    try:
        with engine.begin() as db:
            db.exec_driver_sql(_INSERT, (operation, 1, "INTENT_RECORDED", plan))
            db.exec_driver_sql(
                "INSERT INTO pending_file_recovery VALUES ('rename', ?, 1, 'D:/')", (operation,)
            )
            db.exec_driver_sql(_MARK, (operation, json.dumps({"volumes": ["D:/"]})))
            with pytest.raises(IntegrityError):
                db.exec_driver_sql(_INSERT, (operation, 2, "ROLLED_BACK", plan))
    finally:
        engine.dispose()


def test_the_last_allowed_mark_still_reopens_at_its_exact_step(tmp_path):
    engine = create_database(tmp_path / "marks.sqlite3")
    operation, other, plan = "a" * 32, "b" * 32, "c" * 64
    insert = "INSERT INTO waiting_change_marks VALUES ('rename', ?, ?, 1, ?, ?)"
    marked = json.dumps({"volumes": ["E:/", "D:/"]})
    try:
        with engine.begin() as db:
            for name in (operation, other):
                db.exec_driver_sql(_INSERT, (name, 1, "INTENT_RECORDED", plan))
            for volume in ("D:/", "E:/"):
                db.exec_driver_sql(
                    "INSERT INTO pending_file_recovery VALUES ('rename', ?, 1, ?)",
                    (operation, volume),
                )
            for position in range(1, 1000, 2):
                db.exec_driver_sql(insert, (operation, position, "MARKED", marked))
                if position < 999:
                    db.exec_driver_sql(insert, (operation, position + 1, "REOPENED", "{}"))
            db.exec_driver_sql(_INSERT, (other, 2, "ROLLED_BACK", plan))
            with pytest.raises(IntegrityError):
                db.exec_driver_sql(_INSERT, (operation, 2, "ROLLED_BACK", plan))
            db.exec_driver_sql(insert, (operation, 1000, "REOPENED", "{}"))
            with pytest.raises(IntegrityError):
                db.exec_driver_sql(insert, (operation, 1001, "MARKED", marked))
            assert db.exec_driver_sql(
                "SELECT volume FROM pending_file_recovery ORDER BY volume"
            ).scalars().all() == ["", "D:/", "E:/"]
            db.exec_driver_sql(_INSERT, (operation, 2, "ROLLED_BACK", plan))
    finally:
        engine.dispose()
