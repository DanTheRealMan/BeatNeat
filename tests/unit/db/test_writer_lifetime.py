"""A quiet computer can wake with a file change still in progress."""

from __future__ import annotations

import os
import socket
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

from beatneat.automation.activity import lease_document
from beatneat.automation.writer_readiness import WriterReadiness
from beatneat.db import writer_lease
from beatneat.db.engine import create_database
from beatneat.db.writer_lease import (
    WriterLease,
    WriterRecoveringError,
    live_holder,
    live_other_holder,
)
from beatneat.ui.desktop_writer import DesktopWriter


def test_a_sleeping_writer_keeps_its_work_until_it_releases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Use two engines and another local pid. The process start reading is opaque.
    now = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    path = tmp_path / "library.sqlite"
    first, second = create_database(path), create_database(path)
    third = create_database(path)
    other_pid = os.getpid() + 1
    monkeypatch.setattr(writer_lease, "_process_exists", lambda pid: pid == other_pid)
    monkeypatch.setattr(writer_lease, "process_started_at", lambda pid: 99, raising=False)
    with monkeypatch.context() as step:
        step.setattr(os, "getpid", lambda: other_pid)
        owner = WriterLease(first, kind="desktop app", now=lambda: now)
        assert owner.acquire()
    now += timedelta(hours=7)
    server = WriterLease(second, kind="automation MCP server", now=lambda: now)
    recovered = []
    ready = WriterReadiness(
        recover=lambda: recovered.append(True), writes_in_flight=lambda: 0, label=server.kind
    )
    ready.attach(server)
    desktop = DesktopWriter(
        WriterLease(third, kind="desktop app", now=lambda: now, acquire_in_background=False),
        recover=lambda: pytest.fail("A sleeping writer cannot be recovered"),
    )
    try:
        assert not server.start()
        assert not desktop.start()
        assert live_other_holder(path, now=now) is not None
        assert not recovered
        with pytest.raises(WriterRecoveringError) as error:
            ready.admit_operation("review.apply.execute")
        for message in (
            live_holder(path, now=now),
            lease_document(server)["other_holder"],
            desktop.refusal(),
            str(error.value),
        ):
            assert isinstance(message, str)
            assert "desktop app" in message and str(other_pid) in message
            assert "03:04:05" in message and "UTC" in message and "end" in message.lower()
        desktop.stop()
        assert owner.renew()
        assert not server.acquire()
        assert "03:04:05" not in str(server.other_holder)
        owner.release()
        assert server.acquire()
        assert ready.wait_for_recovery(timeout=5)
        assert recovered == [True]
    finally:
        desktop.stop()
        server.stop()
        owner.release()
        first.dispose()
        second.dispose()
        third.dispose()


@pytest.mark.parametrize("case", ["reused", "unreadable", "missing_birth"])
def test_process_number_alone_is_not_the_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    path = tmp_path / "library.sqlite"
    engine = create_database(path)
    now = datetime.now(UTC)
    born = None if case == "missing_birth" else 11
    monkeypatch.setattr(writer_lease, "process_started_at", lambda pid: born, raising=False)
    owner = WriterLease(engine, kind="desktop app", now=lambda: now)
    waiting = WriterLease(engine, kind="automation API server", now=lambda: now)
    try:
        assert owner.acquire()
        born = 12 if case == "reused" else None
        if case != "reused":
            now += timedelta(hours=2)
            assert not waiting.acquire()
            assert live_holder(path, now=now)
        else:
            assert live_holder(path, now=now) is None
            assert waiting.acquire()
            assert not owner.renew()
    finally:
        waiting.release()
        owner.release()
        engine.dispose()


def test_remote_and_legacy_rows_still_expire(tmp_path: Path) -> None:
    path = tmp_path / "library.sqlite"
    engine = create_database(path)
    now = datetime.now(UTC)
    owner = WriterLease(engine, kind="desktop app", now=lambda: now)
    waiting = WriterLease(engine, kind="automation API server", now=lambda: now)
    try:
        assert owner.acquire()
        remote = "elsewhere:" + owner.holder.split(":", 1)[1]
        for holder in (remote, f"{socket.gethostname()}:{os.getpid()}:1234abcd"):
            with engine.begin() as connection:
                connection.execute(
                    text("UPDATE writer_leases SET holder=:holder, heartbeat_at=:stamp"),
                    {"holder": holder, "stamp": now.isoformat()},
                )
            assert not waiting.acquire()
            now += timedelta(seconds=91)
            assert live_holder(path, now=now) is None
            assert waiting.acquire()
    finally:
        waiting.release()
        owner.release()
        engine.dispose()
