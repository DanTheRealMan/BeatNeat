"""Whole-library proof, racing journal commits, and cancellation, with a fake scanner."""

from collections import deque

import pytest
from sqlalchemy import event
from tests.unit.db.test_media_server_receipts import (
    ENTRY,
    RUN,
    _conversion,
    _record_removal,
    database,
)
from tests.unit.db.test_navidrome_scan_state import SCOPE

from beatneat.application.media_server_settings import NavidromeConnection, NavidromePathMapping
from beatneat.config import UserSettings
from beatneat.db.navidrome_scan_state import read_scan_snapshot
from beatneat.db.plex_repair_journal import NewJournalEvent
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.providers.media_server_http import MediaServerRequestError
from beatneat.providers.media_server_navidrome import NavidromeScanResult, NavidromeScanTarget

__all__ = ["database"]


def _status(second=0, kind="quick", state="idle"):
    return NavidromeScanResult(state, False, kind, f"2026-12-03T02:01:{second:02d}.234567891Z")


class _Scanner:
    def __init__(self, *replies):
        self.replies = deque(replies)
        self.requests = []
        self.reads = 0
        self.owner = object()
        self.stopped = False
        self.now = 1000
        self.before_status = lambda: None
        self.at_start = lambda: None
        self.last = None

    def read_status(self, **kwargs):
        self.reads += 1
        self.before_status()
        if self.replies:
            self.last = self.replies.popleft()
        assert self.last is not None
        if isinstance(self.last, Exception):
            raise self.last
        return self.last

    def request_scan(self, *, restored=(), **kwargs):
        self.requests.append(tuple(restored))
        self.at_start()

    def pause(self, duration):
        self.now += duration


def _save(database, connection):
    with database.begin() as session:
        UserSettingsRepository(session).save(UserSettings(media_server_navidrome=connection))


def _connection(tmp_path):
    return NavidromeConnection(
        enabled=True,
        username="listener",
        url="https://one.example.test",
        mappings=(NavidromePathMapping(local_root=str(tmp_path / "Music"), library_id=3),),
    )


def _worker(database, scanner, connection):
    from beatneat.application.navidrome_scans import NavidromeScanWorker

    return NavidromeScanWorker(
        database,
        lambda: connection,
        lambda _: scanner,
        owner=lambda: scanner.owner,
        clock=lambda: scanner.now,
        monotonic=lambda: scanner.now,
        pause=scanner.pause,
    )


def _run(database, scanner, connection):
    return _worker(database, scanner, connection).scan(cancelled=lambda: scanner.stopped)


def _undo(database, tmp_path):
    path = tmp_path / "Music" / "Album" / "Track.wav"
    journal = _conversion(
        database, path, path.with_suffix(".flac"), tmp_path / "Recovery", retire_source=True
    )
    proof = {"size": 12, "sha256": "d" * 64}
    journal.append(NewJournalEvent(ENTRY, "UNDO_STARTED", RUN, str(path), "Undo started", proof))
    journal.append(NewJournalEvent(ENTRY, "UNDONE", RUN, str(path), "Original restored", proof))


def test_whole_scan_waits_for_idle_and_for_a_new_completion(database, tmp_path):
    connection = _connection(tmp_path)
    _save(database, connection)
    scanner = _Scanner(
        _status(state="running"),
        _status(),
        _status(),
        _status(1, state="running"),
        _status(2, "full"),
    )
    assert _run(database, scanner, connection)["status"] == "proven"
    assert scanner.reads == 5 and scanner.requests == [()]
    observed = read_scan_snapshot(database, SCOPE)
    assert observed.covered == observed.positions and observed.proof_kind == "full"
    assert _run(database, scanner, connection)["status"] == "current"
    assert scanner.reads == 5


@pytest.mark.parametrize(
    "reply",
    [
        _status(),
        _status(1, "quick-selective"),
        _status(2, "full-selective"),
        _status(1, None),
        NavidromeScanResult("idle", False, "quick", None),
        NavidromeScanResult("idle", False, "full", "2026-12-03T03:01:00.234567891+01:00"),
    ],
)
def test_acceptance_or_restart_or_an_intervening_selective_scan_cannot_retire_work(
    database, tmp_path, reply
):
    connection = _connection(tmp_path)
    _save(database, connection)
    scanner = _Scanner(_status(), reply)
    result = _run(database, scanner, connection)
    assert result["status"] == "waiting" and result["reason"] in {"busy", "unconfirmed"}
    pending = read_scan_snapshot(database, SCOPE)
    assert pending.covered is None and pending.next_attempt_at > scanner.now
    assert scanner.requests == [()]


def test_intervening_whole_scan_counts_even_when_the_reply_was_lost(database, tmp_path):
    connection = _connection(tmp_path)
    _save(database, connection)
    scanner = _Scanner(_status(), _status(1))

    def lost():
        raise MediaServerRequestError("Server address should stay private", reason="slow")

    scanner.at_start = lost
    assert _run(database, scanner, connection)["status"] == "proven"
    assert scanner.requests == [()]


def test_a_scan_error_never_advances_proof_or_automatically_retries_early(database, tmp_path):
    connection = _connection(tmp_path)
    _save(database, connection)
    scanner = _Scanner(_status(), _status(1, state="failed"))
    result = _run(database, scanner, connection)
    assert result["reason"] == "scan_error"
    assert read_scan_snapshot(database, SCOPE).covered is None
    scanner.now += 3599
    assert _worker(database, scanner, connection).scan()["reason"] == "scan_error"
    assert scanner.requests == [()]
    scanner.now += 2
    failed = _status(1, state="failed")
    scanner.replies.extend([failed, failed, _status(2)])
    assert _run(database, scanner, connection)["status"] == "proven"
    assert scanner.requests == [(), ()]


@pytest.mark.parametrize("stop", ["cancel", "owner", "disable", "login"])
def test_a_late_answer_cannot_advance_a_stopped_or_replaced_attempt(database, tmp_path, stop):
    connection = _connection(tmp_path)
    _save(database, connection)
    scanner = _Scanner(_status(), _status(2))

    def interrupt():
        if scanner.reads == 2:
            if stop == "owner":
                scanner.owner = object()
            elif stop == "cancel":
                scanner.stopped = True
            else:
                update = {"enabled": False} if stop == "disable" else {"username": "other"}
                _save(database, connection.model_copy(update=update))

    scanner.before_status = interrupt
    assert _run(database, scanner, connection)["status"] == "stopped"
    stored = read_scan_snapshot(database, SCOPE)
    assert stored.covered is None and stored.problem is None


def test_a_commit_during_the_idle_read_waits_for_the_next_scan(database, tmp_path):
    connection = _connection(tmp_path)
    _save(database, connection)
    scanner = _Scanner(_status(), _status(1), _status(2))

    def write():
        if scanner.reads == 1:
            _record_removal(database, tmp_path / "Music" / "Later.mp3")

    scanner.before_status = write
    assert _run(database, scanner, connection)["status"] == "proven"
    assert scanner.reads == 2 and scanner.requests == [()]
    assert [event.operation_id for event in read_scan_snapshot(database, SCOPE).events] == [ENTRY]


def test_long_scans_finish_or_stop_without_triggering_another_request(database, tmp_path):
    connection = _connection(tmp_path)
    _save(database, connection)
    scanner = _Scanner(_status(), *[_status(state="running")] * 60, _status(5))
    assert _run(database, scanner, connection)["status"] == "proven"
    assert scanner.now > 1600 and scanner.requests == [()]
    scanner.replies.append(_status(state="running"))

    def cancel():
        if scanner.now > 3200:
            scanner.stopped = True

    scanner.before_status = cancel
    worker = _worker(database, scanner, connection)
    assert worker.scan(force=True, cancelled=lambda: scanner.stopped)["status"] == "stopped"
    assert scanner.requests == [()]


def test_first_scan_needs_a_real_time_only_after_the_request(database, tmp_path):
    connection = _connection(tmp_path)
    _save(database, connection)
    empty = NavidromeScanResult("idle", False, None, None)
    scanner = _Scanner(empty, empty, _status(1, "full"))
    assert _run(database, scanner, connection)["status"] == "proven"
    assert scanner.requests == [()] and scanner.reads == 3


def test_scan_now_can_retry_an_old_error_but_a_new_error_still_counts(database, tmp_path):
    connection = _connection(tmp_path)
    _save(database, connection)
    failure = _status(1, state="failed")
    scanner = _Scanner(_status(), failure)
    worker = _worker(database, scanner, connection)
    assert worker.scan()["reason"] == "scan_error"
    scanner.replies.extend([failure, _status(state="running"), failure])
    assert worker.scan(force=True)["reason"] == "scan_error"
    scanner.replies.extend([failure, failure, _status(2)])
    assert worker.scan(force=True)["status"] == "proven"
    assert scanner.requests == [(), (), ()]


def test_a_programming_error_is_not_a_receipt_problem(database, tmp_path):
    connection = _connection(tmp_path)
    _save(database, connection)
    scanner = _Scanner(_status())

    def fail():
        raise ValueError("unexpected argument")

    scanner.at_start = fail
    with pytest.raises(ValueError, match="unexpected argument"):
        _run(database, scanner, connection)


def test_restore_requests_drop_descendants_and_prove_each_portion(database, tmp_path, monkeypatch):
    from beatneat.application import navidrome_scans

    connection = _connection(tmp_path)
    _save(database, connection)
    _undo(database, tmp_path)
    targets = (
        NavidromeScanTarget(3, "Artist/Album"),
        NavidromeScanTarget(3, "Artist"),
        NavidromeScanTarget(3, "Artists"),
        NavidromeScanTarget(2, "Artist"),
        NavidromeScanTarget(2, ""),
        *(NavidromeScanTarget(3, f"Album {n}") for n in range(1998)),
    )
    monkeypatch.setattr(navidrome_scans, "_restored", lambda *_: targets)
    scanner = _Scanner(_status(), _status(1), _status(2, "full"), _status(3, "full"), _status(4))
    assert _run(database, scanner, connection)["reason"] == "unconfirmed"
    assert [len(portion) for portion in scanner.requests] == [0, 1000, 1000, 1]
    assert {target for portion in scanner.requests for target in portion} == (
        set(targets) - {targets[0], targets[3]}
    )
    assert read_scan_snapshot(database, SCOPE).covered is None


def test_a_later_write_waits_for_the_next_scan_even_if_the_server_finished(database, tmp_path):
    connection = _connection(tmp_path)
    _save(database, connection)
    scanner = _Scanner(_status(), _status(1))
    scanner.at_start = lambda: _record_removal(database, tmp_path / "Music" / "Later.mp3")
    assert _run(database, scanner, connection)["status"] == "proven"
    assert [item.operation_id for item in read_scan_snapshot(database, SCOPE).events] == [ENTRY]


@pytest.mark.parametrize("kind", ["full-selective", "full", "quick", "quick-selective"])
def test_undo_retires_after_a_whole_scan_then_a_full_scan_of_only_the_restored_folder(
    database, tmp_path, kind
):
    connection = _connection(tmp_path)
    _save(database, connection)
    _undo(database, tmp_path)
    scanner = _Scanner(_status(), _status(1), _status(2, kind))
    proven = kind in {"full-selective", "full"}
    assert (_run(database, scanner, connection)["status"] == "proven") is proven
    assert scanner.requests == [(), (NavidromeScanTarget(3, "Album"),)]
    assert (read_scan_snapshot(database, SCOPE).covered is not None) is proven


@pytest.mark.parametrize("when", ["before", "during"])
@pytest.mark.parametrize(
    ("folder", "retire", "wait"),
    [
        ("Album/Disc 1", True, True),
        ("Album", True, True),
        ("Albums", True, False),
        ("Other", True, False),
        ("Album", False, False),
    ],
)
def test_reread_defers_only_for_incoming_moves(database, tmp_path, when, folder, retire, wait):
    connection = _connection(tmp_path)
    _save(database, connection)
    _undo(database, tmp_path)
    scanner = _Scanner(_status(), _status(1), _status(2, "full-selective"))

    def move():
        _conversion(
            database,
            tmp_path / "Music" / "Album" / "Original.wav",
            tmp_path / "Music" / folder / "Moved.flac",
            tmp_path / "Recovery",
            retire_source=retire,
            operation_id=RUN,
            commit=when == "during",
        )
        scanner.at_start = lambda: None

    if when == "before":
        move()
    else:
        scanner.at_start = move
    result = _run(database, scanner, connection)
    assert result["status"] == ("waiting" if wait else "proven")
    assert scanner.requests == ([()] if wait else [(), (NavidromeScanTarget(3, "Album"),)])
    assert read_scan_snapshot(database, SCOPE).reread_started_at is None


def test_stopped_reread_keeps_only_its_time_until_idle_is_seen(database, tmp_path):
    connection = _connection(tmp_path)
    _save(database, connection)
    _undo(database, tmp_path)
    scanner = _Scanner(_status(), _status(1))

    def stop():
        if len(scanner.requests) == 2:
            assert read_scan_snapshot(database, SCOPE).reread_started_at == scanner.now
            scanner.stopped = True

    scanner.at_start = stop
    assert _run(database, scanner, connection)["status"] == "stopped"
    snapshot = read_scan_snapshot(database, SCOPE)
    assert snapshot.reread_started_at == scanner.now and snapshot.covered is None
    resumed = _Scanner(_status(2), _status(3), _status(4, "full-selective"))
    assert _run(database, resumed, connection)["status"] == "proven"
    assert read_scan_snapshot(database, SCOPE).reread_started_at is None


def test_no_writer_or_disabled_connection_does_not_read_the_journals(database, tmp_path):
    connection = _connection(tmp_path)
    _save(database, connection)
    engine = database.kw["bind"]

    def forbid(*args):
        pytest.fail("No scan state read without a writer and enabled connection")

    event.listen(engine, "before_cursor_execute", forbid)
    try:
        scanner = _Scanner()
        assert (
            _run(database, scanner, connection.model_copy(update={"enabled": False}))["status"]
            == "disabled"
        )
        scanner.owner = None
        assert _run(database, scanner, connection)["status"] == "stopped"
    finally:
        event.remove(engine, "before_cursor_execute", forbid)
    assert not scanner.requests and not scanner.reads


def test_only_one_attempt_can_be_in_flight(database, tmp_path):
    connection = _connection(tmp_path)
    _save(database, connection)
    scanner = _Scanner(_status(), _status(1))
    nested = _Scanner()

    def reenter():
        assert _run(database, nested, connection)["reason"] == "busy"

    scanner.at_start = reenter
    assert _run(database, scanner, connection)["status"] == "proven"
    assert not nested.requests


def test_missing_receipt_evidence_counts_only_as_a_reread_target(database, tmp_path):
    connection = _connection(tmp_path)
    _save(database, connection)
    path = tmp_path / "Music" / "Original.wav"
    _conversion(
        database,
        path,
        tmp_path / "Recovery" / "Original.flac",
        tmp_path / "Recovery",
        retire_source=True,
    )
    scanner = _Scanner(_status(), _status(1), _status(2, "full-selective"))
    result = _run(database, scanner, connection)
    assert result["status"] == "proven" and result["change_count"] == 1
    assert str(path) not in str(result)
    assert scanner.requests == [(), (NavidromeScanTarget(3, ""),)]
    assert read_scan_snapshot(database, SCOPE).covered is not None


def test_an_unusable_path_preserves_a_plain_warning_and_later_changes(database, tmp_path):
    connection = _connection(tmp_path)
    _save(database, connection)
    _record_removal(database, tmp_path / "Other.mp3", overrides={"path": "damaged"})
    _record_removal(database, tmp_path / "Music" / "One.mp3", operation_id=RUN)
    scanner = _Scanner(_status(), _status(1))
    result = _run(database, scanner, connection)
    assert result["status"] == "proven" and result["change_count"] == 2
    assert result["warning"] == "1 change couldn't be checked. Navidrome may show its old details."
    assert scanner.requests == [()]
    assert read_scan_snapshot(database, SCOPE).covered is not None


def test_a_damaged_removal_still_names_a_folder_to_reread(database, tmp_path):
    connection = _connection(tmp_path)
    _save(database, connection)
    folder = tmp_path / "Music" / "Album"
    _record_removal(database, folder / "One.mp3", overrides={"path": "damaged"})
    _record_removal(database, folder / "Two.mp3", operation_id=RUN)
    scanner = _Scanner(_status(), _status(1), _status(2, "full-selective"))
    result = _run(database, scanner, connection)
    assert result["status"] == "proven" and result["change_count"] == 2
    assert "warning" not in result
    assert scanner.requests == [(), (NavidromeScanTarget(3, "Album"),)]


def test_short_read_transactions_and_a_retry_reuse_already_verified_events(
    database, tmp_path, monkeypatch
):
    from beatneat.db import media_server_receipts, navidrome_scan_state

    connection = _connection(tmp_path)
    _save(database, connection)
    for index in range(5):
        _record_removal(database, tmp_path / "Music" / f"{index}.mp3", operation_id=f"{index:032x}")
    real_verify = media_server_receipts.verify_scan_receipts
    connections, sizes = [], []

    def verify(session, events):
        assert all(connection.closed for connection in connections)
        connections.append(session.connection())
        sizes.append(len(events))
        return real_verify(session, events)

    monkeypatch.setattr(navidrome_scan_state, "_READ_BATCH", 2)
    monkeypatch.setattr(media_server_receipts, "verify_scan_receipts", verify)
    scanner = _Scanner(MediaServerRequestError("Away", reason="unreachable"))
    worker = _worker(database, scanner, connection)
    assert worker.scan()["reason"] == "unreachable"
    assert sizes == [2, 2, 1] and all(connection.closed for connection in connections)
    _record_removal(database, tmp_path / "Music" / "Later.mp3")
    scanner.replies.extend([_status(), _status(1)])
    assert worker.scan(force=True)["change_count"] == 6
    assert sizes == [2, 2, 1, 1]


@pytest.mark.parametrize("finish", [_status(1), _status(1, state="failed")])
def test_cancel_during_the_result_write_rolls_back_even_the_last_problem(
    database, tmp_path, finish
):
    connection = _connection(tmp_path)
    _save(database, connection)
    scanner = _Scanner(_status(), finish)
    engine = database.kw["bind"]

    def cancel(connection, cursor, statement, parameters, context, many):
        if statement.startswith("UPDATE navidrome_scan_state"):
            scanner.stopped = True

    event.listen(engine, "before_cursor_execute", cancel)
    try:
        assert _run(database, scanner, connection)["status"] == "stopped"
    finally:
        event.remove(engine, "before_cursor_execute", cancel)
    assert scanner.stopped
    stored = read_scan_snapshot(database, SCOPE)
    assert stored.covered is None and stored.problem is None


def test_an_upgraded_server_needs_a_live_writer_and_a_first_proof(database, tmp_path):
    from beatneat.application.navidrome_scans import NavidromeScanWorker
    from beatneat.db.writer_lease import WriterLease

    connection = _connection(tmp_path)
    scanner = _Scanner(_status(), _status(1))
    worker = NavidromeScanWorker(database, lambda: connection, lambda _: scanner)
    assert worker.scan()["status"] == "stopped"
    assert not scanner.requests
    lease = WriterLease(database.kw["bind"], kind="desktop")
    try:
        assert lease.start()
        assert worker.scan()["status"] == "proven"
    finally:
        lease.stop()
    assert scanner.requests == [()]
    assert read_scan_snapshot(database, SCOPE).covered is not None


def test_retry_after_scan_problem_is_never_early_even_on_a_fractional_second(database, tmp_path):
    connection = _connection(tmp_path)
    _save(database, connection)
    scanner = _Scanner(_status(), _status(1, state="failed"))
    scanner.now += 0.99
    assert _run(database, scanner, connection)["reason"] == "scan_error"
    assert read_scan_snapshot(database, SCOPE).next_attempt_at >= scanner.now + 3600


def test_manual_scan_stops_after_one_minute_without_proof(database, tmp_path):
    connection = _connection(tmp_path)
    _save(database, connection)
    scanner = _Scanner(_status())
    notes = []
    result = _worker(database, scanner, connection).scan(force=True, wait=True, report=notes.append)
    assert scanner.requests == [()] and scanner.now == 1060
    assert result["status"] == "waiting" and result["accepted"]
    assert notes[-1] == "idle"
    assert read_scan_snapshot(database, SCOPE).problem == "unconfirmed"
