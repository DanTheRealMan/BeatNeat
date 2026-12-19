"""v0.7.9 writer lease: one long-running writer; a second server runs read-only."""

import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

from beatneat.db.engine import create_database
from beatneat.db.writer_lease import WriterLease, WriterLeaseUnavailableError


def test_write_stays_refused_during_a_rejected_acquisition_callback(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE during_callback (id INTEGER)"))
    lease = WriterLease(engine, kind="desktop app", acquire_in_background=False)
    rejected = threading.Event()
    observed = threading.Event()
    writes: list[str] = []
    lease.before_acquire = lambda: "The reservation is still present."

    def reject(_at_start: bool) -> None:
        observed.set()
        rejected.wait(2)
        lease.release()

    def try_write() -> None:
        try:
            with engine.begin() as connection:
                connection.execute(text("INSERT INTO during_callback VALUES (1)"))
        except WriterLeaseUnavailableError:
            return
        writes.append("wrote")

    lease.on_acquired = reject
    try:
        assert not lease.start()
        lease.before_acquire = lambda: None
        acquire_results: list[bool] = []
        acquiring = threading.Thread(target=lambda: acquire_results.append(lease.acquire()))
        acquiring.start()
        try:
            assert observed.wait(2)
            try_write()
        finally:
            rejected.set()
            acquiring.join(2)
        assert writes == []
        assert acquire_results == [False]
    finally:
        lease.stop()
        engine.dispose()


def test_second_server_is_read_only_until_the_holder_stops(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    first_engine = create_database(database)
    second_engine = create_database(database)
    first = WriterLease(first_engine, kind="automation API server", heartbeat_seconds=3600)
    second = WriterLease(second_engine, kind="automation MCP server", heartbeat_seconds=3600)
    try:
        assert first.start()
        assert not second.start()
        assert second.other_holder and "automation API server" in second.other_holder
        with second_engine.connect() as connection:  # reads still work
            assert connection.execute(text("SELECT count(*) FROM writer_leases")).scalar_one() == 1
        with (
            pytest.raises(WriterLeaseUnavailableError, match="read-only"),
            second_engine.begin() as connection,
        ):
            connection.execute(text("CREATE TABLE IF NOT EXISTS scratch (id INTEGER)"))
            connection.execute(text("INSERT INTO scratch (id) VALUES (1)"))
        with first_engine.begin() as connection:  # the holder writes
            connection.execute(text("CREATE TABLE IF NOT EXISTS scratch (id INTEGER)"))
            connection.execute(text("INSERT INTO scratch (id) VALUES (1)"))
        first.stop()
        second._last_attempt = 0.0  # the next write retries the lease at once
        with second_engine.begin() as connection:
            connection.execute(text("INSERT INTO scratch (id) VALUES (2)"))
        assert second.held
    finally:
        second.stop()
        first.stop()
        first_engine.dispose()
        second_engine.dispose()


def test_a_stale_legacy_lease_is_taken_over(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    clock = {"now": datetime(2026, 9, 27, tzinfo=UTC)}
    first = WriterLease(engine, kind="old", now=lambda: clock["now"], heartbeat_seconds=3600)
    first.holder = first.holder.rsplit(".p", 1)[0]  # An older writer had no start time.
    second = WriterLease(engine, kind="new", now=lambda: clock["now"], heartbeat_seconds=3600)
    try:
        assert first.acquire()
        assert not second.acquire()
        clock["now"] += timedelta(seconds=91)
        assert second.acquire()
        assert not first.renew()  # the old holder learns it lost the lease
    finally:
        second.release()
        engine.dispose()


def test_a_dead_local_holder_is_taken_over_at_once(tmp_path: Path) -> None:
    import socket
    import subprocess
    import sys

    from sqlalchemy import text as sql

    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    with engine.begin() as connection:
        connection.execute(
            sql(
                "INSERT INTO writer_leases (id, holder, kind, process_id, acquired_at, "
                "heartbeat_at) VALUES (1, :holder, 'automation API server', :pid, :now, :now)"
            ),
            {
                "holder": f"{socket.gethostname()}:{child.pid}:dead0000",
                "pid": child.pid,
                "now": datetime.now(UTC).isoformat(),
            },
        )
    lease = WriterLease(engine, kind="automation API server", heartbeat_seconds=3600)
    try:
        assert lease.acquire()  # the fresh lease's process is gone: no 90-second wait
    finally:
        lease.release()
        engine.dispose()


def test_preview_writer_identity_expires_on_drain_and_reacquisition(tmp_path: Path) -> None:
    from beatneat.automation.writer_readiness import WriterReadiness

    engine = create_database(tmp_path / "inventory.sqlite3")
    lease = WriterLease(engine, kind="automation API server", heartbeat_seconds=3600)
    readiness = WriterReadiness(
        recover=lambda: {}, writes_in_flight=lambda: 0, report=lambda _: None
    )
    readiness.attach(lease)
    try:
        assert readiness.preview_writer_identity() is None
        assert lease.start()
        first = readiness.preview_writer_identity()
        assert first is not None
        assert lease.renew()
        assert readiness.preview_writer_identity() == first

        readiness.request_drain(exit_when_drained=False)
        assert readiness.preview_writer_identity() is None
        readiness.cancel_drain()
        post_drain = readiness.preview_writer_identity()
        assert post_drain is not None and post_drain != first

        lease.release()
        assert readiness.preview_writer_identity() is None
        assert lease.acquire()
        assert readiness.wait_for_recovery(5)
        post_handover = readiness.preview_writer_identity()
        assert post_handover is not None and post_handover != post_drain
    finally:
        lease.stop()
        engine.dispose()


def test_preview_writer_identity_requires_successful_recovery(tmp_path: Path) -> None:
    from beatneat.automation.writer_readiness import WriterReadiness

    def failed_recovery() -> None:
        raise RuntimeError("recovery failed")

    engine = create_database(tmp_path / "inventory.sqlite3")
    lease = WriterLease(engine, kind="automation API server", heartbeat_seconds=3600)
    readiness = WriterReadiness(
        recover=failed_recovery, writes_in_flight=lambda: 0, report=lambda _: None
    )
    readiness.attach(lease)
    try:
        assert lease.start()
        assert readiness.preview_writer_identity() is None
    finally:
        lease.stop()
        engine.dispose()
