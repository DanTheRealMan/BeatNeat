"""0.9.7 review fix: the recovery folder's stored figures beside a real writer lease.

The window keeps a ledger whether or not it writes. Its store took SQLite's write lock (BEGIN
IMMEDIATE) and its write then reached the writer lease's guard, whose take of the lease opened a
second write transaction that waited on the first: the database stayed locked for the whole busy
timeout, again and again, and the writing server's writes waited behind it. Without that wait the
guard would have let an idle window take writing.

Now only a program that writes stores anything. A program that does not write holds its room
in memory, as 0.9.6 did: no store, no take of the lease, no refusal (round 2: refusing broke
Rename from such a window). When it takes writing, that room is stored (or the figures marked)
after its acquisition is verified and before its writes are admitted, waiting at most a quarter
of a second; what fails is stored later in the background, and no write is held back (round 4).
Before it lets writing go it gives back the room held beyond its writes. These tests run two
programs on one temporary database (a writing server and a window that does not write), with
the busy timeout shortened so a stall shows in seconds.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, select, text

import beatneat.application.recovery_capacity as recovery_capacity
import beatneat.application.recovery_ledger as recovery_ledger
import beatneat.db.engine as engine_module
import beatneat.filesystem.path_identity as path_identity
from beatneat.application.recovery_capacity import (
    RecoveryCapacityError,
    assess_recovery_capacity_for,
    clear_recovery_usage_cache,
    recovery_root_key,
    recovery_usage_state,
    recovery_walk_in_flight,
    warm_recovery_usage,
)
from beatneat.application.recovery_ledger import (
    CountedFigures,
    LedgerUpdate,
    RecoveryLedgerNotWriting,
    flush_recovery_ledger,
    forget_recovery_ledger,
    ledger_key,
    stop_using_recovery_ledger,
    use_recovery_ledger,
)
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.models import AppSettingModel
from beatneat.db.writer_lease import (
    WriterLease,
    WriterLeaseUnavailableError,
    WriterRecoveringError,
)

_WAIT = 10.0
_FILES = 30
# A write that waits this long (s) waited on another transaction.
_STALL = 0.5


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(path_identity, "mapped_drive_roots", lambda: ())
    # A stall shows in seconds (60 s in the program).
    monkeypatch.setattr(engine_module, "_SQLITE_BUSY_TIMEOUT_MILLISECONDS", 3_000)
    # What waits in memory is tried again soon (5 s in the program).
    monkeypatch.setattr(recovery_ledger, "_RETRY_SECONDS", 0.2)
    clear_recovery_usage_cache()
    yield
    _wait_for(lambda: not recovery_capacity._WALKS_IN_FLIGHT)
    forget_recovery_ledger()
    clear_recovery_usage_cache()


@dataclass
class _Programs:
    database: Path
    server: WriterLease
    window: WriterLease
    server_engine: Engine
    window_engine: Engine
    server_factory: SessionFactory
    window_factory: SessionFactory


@pytest.fixture
def programs(tmp_path: Path) -> Iterator[_Programs]:
    """A writing server and a window that does not write, on one database."""

    database = tmp_path / "library.sqlite3"
    server_engine = create_database(database)
    window_engine = create_database(database)
    server = WriterLease(server_engine, kind="automation API server", heartbeat_seconds=3600)
    window = WriterLease(
        window_engine, kind="desktop app", heartbeat_seconds=3600, acquire_in_background=False
    )
    window.before_acquire = lambda: None  # the window's gate (it passes)
    assert server.start()
    assert not window.start()
    window._last_attempt = 0.0  # as long after its start as its guard tries the lease again
    yield _Programs(
        database,
        server,
        window,
        server_engine,
        window_engine,
        create_session_factory(server_engine),
        create_session_factory(window_engine),
    )
    window.stop()
    server.stop()
    server_engine.dispose()
    window_engine.dispose()


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "recovery" / "operation"
    folder.mkdir(parents=True)
    for index in range(_FILES):
        (folder / f"backup-{index}.mp3").write_bytes(b"x" * 100)
    return folder.parent


def _settings(root: Path) -> UserSettings:
    return UserSettings.model_validate(
        {
            "backup_directory": str(root),
            "recovery_limit_mode": "both",
            "recovery_max_file_count": 10_000,
            "recovery_max_bytes": 1024**3,
            "recovery_usage_check": "background_refresh",
            "recovery_usage_headroom_percent": 10,
        }
    )


def _write_check(root: Path, *, files: int = 1) -> Any:
    return assess_recovery_capacity_for(
        _settings(root), root, planned_file_count=files, planned_bytes=files * 100
    )


def _server_writes(engine: Engine, seconds: float) -> list[float]:
    """The writing server's own writes for ``seconds``: how long each waited."""

    waited: list[float] = []
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        started = time.monotonic()
        with engine.begin() as connection:
            connection.execute(
                text("UPDATE writer_leases SET heartbeat_at = heartbeat_at WHERE id = 1")
            )
        waited.append(time.monotonic() - started)
        time.sleep(0.05)
    return waited


def _stored(factory: SessionFactory, root: Path) -> dict[str, Any] | None:
    with factory() as session:
        value = session.scalar(
            select(AppSettingModel.value).where(
                AppSettingModel.key == ledger_key(recovery_root_key(root))
            )
        )
    return None if value is None else json.loads(value)


def _wait_for(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + _WAIT
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


def test_a_window_that_is_not_writing_never_holds_up_the_writing_server(
    programs: _Programs, root: Path
) -> None:
    """A Review visit in a window that does not write counts the folder: its count waits in
    memory, the server's writes never wait, and the window does not take writing."""

    ledger = use_recovery_ledger(programs.window_factory, by="window")
    warm_recovery_usage(root, refresh_seconds=900.0)

    waited = _server_writes(programs.server_engine, 2.0)
    _wait_for(lambda: not recovery_walk_in_flight(root))
    waited += _server_writes(programs.server_engine, 1.0)

    assert max(waited) < _STALL
    assert not programs.window.held
    assert programs.server.held
    assert _stored(programs.server_factory, root) is None  # nothing stored by the window
    assert not ledger.flush(0.5)  # its count waits in memory
    (state,) = recovery_usage_state(root)
    assert state["file_count"] == _FILES


def test_a_store_asked_of_a_window_that_is_not_writing_is_refused_at_once(
    programs: _Programs, root: Path
) -> None:
    ledger = use_recovery_ledger(programs.window_factory, by="window")
    now = time.time()
    update = LedgerUpdate(
        recovery_root_key(root),
        CountedFigures(now - 2, now - 1, _FILES, _FILES * 100, "window"),
        None,
        ledger.next_seq(),
        ledger.token,
    )
    waited: list[float] = []
    server = threading.Thread(
        target=lambda: waited.extend(_server_writes(programs.server_engine, 1.0)), daemon=True
    )
    server.start()

    started = time.monotonic()
    with pytest.raises(RecoveryLedgerNotWriting, match="not writing"):
        ledger.write(update, wait=True)
    assert time.monotonic() - started < _STALL
    server.join(_WAIT)

    assert max(waited) < _STALL
    assert not programs.window.held


def _rename_preflight(root: Path, settings: UserSettings) -> Any:
    """The window's check before Rename hands the rename to the server
    (``BackupControls.assess_recovery_capacity``: it answers from figures and holds room)."""

    orders: list[int] = []
    assessment = assess_recovery_capacity_for(
        settings,
        root,
        planned_file_count=3,
        planned_bytes=300,
        answer_from_figures=True,
        on_reserved=orders.append,
    )
    assert len(orders) == (
        1 if assessment.allowed and settings.recovery_limit_mode != "disabled" else 0
    )
    return assessment


@pytest.mark.parametrize("limits", ["both", "disabled"])
def test_a_rename_preflight_in_a_window_that_is_not_writing_works_beside_the_server(
    programs: _Programs, root: Path, limits: str
) -> None:
    """Review fix (round 2): the window refused every check that holds room ("This program is
    not writing now"), so Rename from a window that does not write always failed; 0.9.6 allowed
    it. The room is held in memory only, as in 0.9.6: nothing stored, writing not taken."""

    ledger = use_recovery_ledger(programs.window_factory, by="window")
    settings = _settings(root).model_copy(update={"recovery_limit_mode": limits})
    if limits == "disabled":
        assert _write_check(root, files=0).allowed  # figures to answer from

    assert _rename_preflight(root, settings).allowed
    _wait_for(lambda: not recovery_walk_in_flight(root))

    assert not programs.window.held
    assert programs.server.held
    assert _stored(programs.server_factory, root) is None
    assert not ledger.flush(0.5)  # it waits in memory
    if limits == "both":
        (state,) = recovery_usage_state(root)
        assert state["reserved_files"] == 3


def test_a_preflight_never_takes_a_free_lease(programs: _Programs, root: Path) -> None:
    """0.9.6 took writing only at the confirmed write's first statement: a preflight before the
    person confirms does not take it, even when nobody holds it."""

    use_recovery_ledger(programs.window_factory, by="window")
    programs.server.stop()
    programs.window._last_attempt = 0.0

    assert _rename_preflight(root, _settings(root)).allowed

    assert not programs.window.held


def test_a_window_that_takes_writing_stores_its_room_before_its_writes_are_admitted(
    programs: _Programs, root: Path
) -> None:
    """Review fix (round 3): after the acquisition is verified (``on_acquired``: nothing is
    written before it), and while ordinary writes are still held back."""

    ledger = use_recovery_ledger(programs.window_factory, by="window")
    assert _rename_preflight(root, _settings(root)).allowed  # held in memory
    programs.server.stop()
    programs.window._last_attempt = 0.0
    verified: list[dict[str, Any] | None] = []
    programs.window.on_acquired = lambda _at_start: verified.append(
        _stored(programs.server_factory, root)
    )
    admitted_while_storing: list[bool] = []
    real = recovery_ledger.RecoveryLedger.store_waiting_now

    def store(self: recovery_ledger.RecoveryLedger) -> bool:
        admitted_while_storing.append(programs.window.writes_admitted())
        return real(self)

    ledger.store_waiting_now = store.__get__(ledger)  # type: ignore[method-assign]

    # The confirmed write's first statement takes writing (the guard).
    with programs.window_engine.begin() as connection:
        connection.execute(text("UPDATE writer_leases SET heartbeat_at = heartbeat_at"))

    assert programs.window.held
    assert verified == [None]  # nothing written before the verification
    assert admitted_while_storing == [False]
    document = _stored(programs.server_factory, root)
    assert document is not None
    assert document["programs"][ledger.token]["files"] >= 3
    assert document["counted"]["files"] == _FILES


def test_an_acquisition_its_verification_lets_go_writes_nothing(
    programs: _Programs, root: Path
) -> None:
    """Review fix (round 3): the hooks stored their rows before ``on_acquired`` checked the
    upgrade hand-off; when that check let go at once, the give-back wrote again. 0.9.6 let go
    before writing anything, and so does this."""

    use_recovery_ledger(programs.window_factory, by="window")
    assert _rename_preflight(root, _settings(root)).allowed
    programs.server.stop()
    programs.window._last_attempt = 0.0
    programs.window.on_acquired = lambda _at_start: programs.window.release()

    with (
        pytest.raises(WriterLeaseUnavailableError),
        programs.window_engine.begin() as connection,
    ):
        connection.execute(text("UPDATE writer_leases SET heartbeat_at = heartbeat_at"))

    assert not programs.window.held
    assert _stored(programs.server_factory, root) is None


def test_room_that_cannot_be_stored_when_writing_is_taken_never_holds_a_write_up(
    programs: _Programs, root: Path
) -> None:
    """Review fix (round 4, the reviewer's probe): when the room waiting in memory could be
    neither stored nor marked as the window took writing, its writes were held back, and a
    refused write tried again from inside its own guard: a write that opens with BEGIN IMMEDIATE
    (a review decision, the tag editor) then waited on its own lock while the whole database
    stayed locked. Now the hooks wait at most a quarter of a second, the room stays in memory
    and is stored later by the background writer, and no write waits or is refused."""

    ledger = use_recovery_ledger(programs.window_factory, by="window")
    assert _rename_preflight(root, _settings(root)).allowed  # held in memory
    programs.server.stop()
    other = create_database(programs.database)
    holding = threading.Event()

    def hold_the_database(seconds: float) -> None:
        connection = other.raw_connection()
        try:
            connection.execute("BEGIN IMMEDIATE")
            holding.set()
            time.sleep(seconds)
            connection.rollback()
        finally:
            connection.close()

    blocker = threading.Thread(target=hold_the_database, args=(1.5,), daemon=True)

    def busy_when_verified(_at_start: bool) -> None:
        blocker.start()
        assert holding.wait(_WAIT)

    programs.window.on_acquired = busy_when_verified
    programs.window._last_attempt = 0.0

    started = time.monotonic()
    assert programs.window.acquire()
    assert time.monotonic() - started < 1.4  # the hooks gave up while the database was busy
    assert programs.window.writes_admitted()  # nothing holds the window's writes back
    blocker.join(_WAIT)

    waited: list[float] = []

    def another_programs_write() -> None:
        began = time.monotonic()
        with other.begin() as connection:
            connection.execute(text("UPDATE app_settings SET updated_at = updated_at WHERE 0"))
        waited.append(time.monotonic() - began)

    started = time.monotonic()
    with programs.window_engine.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")  # as review decisions and the tag editor
        connection.execute(
            text(
                "INSERT INTO app_settings (key, value, updated_at) "
                "VALUES ('probe', '1', '2026-01-01')"
            )
        )
        connection.exec_driver_sql("COMMIT")
    assert time.monotonic() - started < _STALL
    another = threading.Thread(target=another_programs_write, daemon=True)
    another.start()
    another.join(_WAIT)
    assert waited and max(waited) < _STALL

    # The background writer stores the room soon after.
    _wait_for(
        lambda: (
            (document := _stored(programs.server_factory, root)) is not None
            and ledger.token in document["programs"]
        )
    )
    other.dispose()


def test_a_refused_acquire_on_another_thread_never_admits_writes_early(tmp_path: Path) -> None:
    """Review fix (round 3, the reviewer's interleaving replayed by hand): thread A won the
    acquisition but had not yet taken the hooks when thread B's refused ``acquire`` took them,
    ran them, and let writes in before A's ``on_acquired`` (the hand-over check, the recovery
    start) had run. The hooks now go to A only, with its callback."""

    engine = create_database(tmp_path / "admitting.sqlite3")
    lease = WriterLease(engine, kind="desktop app", acquire_in_background=False)
    ran: list[str] = []
    lease.before_admitting.append(lambda: ran.append(f"hook on {threading.current_thread().name}"))
    lease.on_acquired = lambda _at_start: ran.append("callback")

    acquired, callback = lease._acquire()  # thread A, the first half of acquire()
    assert acquired
    other = threading.Thread(target=lease.acquire, name="B")
    other.start()
    other.join(_WAIT)

    assert lease._publishing
    assert not lease.writes_admitted()
    assert ran == []
    assert callback is not None
    try:
        callback(False)  # thread A, the rest of acquire()
    finally:
        lease._publishing = False
    assert ran == ["callback", f"hook on {threading.current_thread().name}"]
    assert lease.writes_admitted()
    lease.release()
    engine.dispose()


def test_a_window_that_takes_writing_marks_room_it_cannot_store(
    programs: _Programs, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_recovery_ledger(programs.window_factory, by="window")
    assert _rename_preflight(root, _settings(root)).allowed
    programs.server.stop()
    programs.window._last_attempt = 0.0

    def no_room(*_args: object) -> None:
        raise RuntimeError("the room could not be written")

    monkeypatch.setattr(recovery_ledger, "_apply_update", no_room)
    started = time.time()
    with programs.window_engine.begin() as connection:
        connection.execute(text("UPDATE writer_leases SET heartbeat_at = heartbeat_at"))

    document = _stored(programs.server_factory, root)
    assert document is not None
    assert document["not_counted_since"] >= started
    assert document["counted"] is None


def test_the_writing_server_stores_beside_its_own_lease(programs: _Programs, root: Path) -> None:
    ledger = use_recovery_ledger(programs.server_factory, by="server")
    waited: list[float] = []
    writes = threading.Thread(
        target=lambda: waited.extend(_server_writes(programs.server_engine, 1.5)), daemon=True
    )
    writes.start()

    assert _write_check(root).allowed
    assert flush_recovery_ledger(_WAIT)
    writes.join(_WAIT)

    assert max(waited) < _STALL
    document = _stored(programs.server_factory, root)
    assert document is not None
    assert document["counted"]["files"] == _FILES
    assert document["programs"][ledger.token]["files"] >= 1


def test_while_the_server_recovers_its_other_checks_hold_room_in_memory(
    programs: _Programs, root: Path
) -> None:
    """A writer's start-up recovery refuses every other write until it ends: the room of a write
    the recovery itself makes (an exempt write) is stored; another check holds its room in
    memory until writes are admitted."""

    ledger = use_recovery_ledger(programs.server_factory, by="server")
    assert _write_check(root, files=0).allowed

    def recovering() -> None:
        raise WriterRecoveringError("writer_recovering: checking interrupted work")

    programs.server.admit = recovering
    assert _write_check(root, files=2).allowed
    assert not ledger.flush(0.5)
    with programs.server.exempt():
        assert _write_check(root, files=1).allowed
    document = _stored(programs.server_factory, root)
    assert document is not None
    assert document["programs"][ledger.token]["files"] >= 3


def test_a_write_that_ends_after_the_lease_is_released_finds_no_room(
    programs: _Programs, root: Path
) -> None:
    """Review fix: the server stopped its ledger before its lease, and a program with no ledger
    took every write's room as stored. A write checked once the lease is released (the server is
    closing) is refused; one checked once the ledger stopped is refused too."""

    use_recovery_ledger(programs.server_factory, by="server")
    assert _write_check(root, files=0).allowed
    assert flush_recovery_ledger(_WAIT)

    programs.server.stop()
    with pytest.raises(RecoveryCapacityError, match="closing"):
        _write_check(root)
    stop_using_recovery_ledger()
    with pytest.raises(RecoveryCapacityError, match="closing"):
        _write_check(root)


def test_a_hand_over_gives_back_the_room_held_beyond_the_writes(
    programs: _Programs, root: Path
) -> None:
    """Review fix (round 2): the room held beyond a program's writes was counted by the program
    taking over within its minute, and refused writes within the headroom of a limit. A program
    gives it back before it lets writing go (``WriterLease.release``: the window's hand-over)."""

    ledger = use_recovery_ledger(programs.server_factory, by="server")
    assert _write_check(root, files=2).allowed
    document = _stored(programs.server_factory, root)
    assert document is not None
    assert document["programs"][ledger.token]["files"] > 2

    programs.server.release()

    document = _stored(programs.server_factory, root)
    assert document is not None
    held = document["programs"][ledger.token]
    assert (held["files"], held["bytes"]) == (2, 200)


def test_room_held_beyond_a_write_is_little_after_a_crash(tmp_path: Path) -> None:
    """A program that stops without letting go (a crash) leaves room for 15 more writes like its
    last, not the headroom share: a folder of 881 files (limit 1,000) still takes a write of 25
    from the program that takes over."""

    folder = tmp_path / "crash" / "operation"
    folder.mkdir(parents=True)
    for index in range(880):
        (folder / f"backup-{index}.mp3").write_bytes(b"x")
    root = folder.parent
    factory = create_session_factory(create_database(tmp_path / "crash.sqlite3"))
    settings = UserSettings.model_validate(
        {
            "backup_directory": str(root),
            "recovery_limit_mode": "file_count",
            "recovery_max_file_count": 1_000,
            "recovery_max_bytes": 1024**4,
            "recovery_usage_check": "background_refresh",
            "recovery_usage_headroom_percent": 10,
        }
    )
    use_recovery_ledger(factory, by="window")
    assert assess_recovery_capacity_for(
        settings, root, planned_file_count=1, planned_bytes=1
    ).allowed
    assert flush_recovery_ledger(_WAIT)
    (folder / "written.mp3").write_bytes(b"y")
    recovery_ledger._LEDGER[0] = None  # gone without letting go
    clear_recovery_usage_cache()
    use_recovery_ledger(factory, by="server")

    assessment = assess_recovery_capacity_for(
        settings, root, planned_file_count=25, planned_bytes=25
    )

    assert assessment.allowed
    (state,) = recovery_usage_state(root)
    assert state["other_programs"] == {
        "files": 1 + recovery_capacity._HELD_CREDIT_WRITES,
        "bytes": 1 + recovery_capacity._HELD_CREDIT_WRITES,
    }
