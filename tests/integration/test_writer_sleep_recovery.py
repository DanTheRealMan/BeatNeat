"""Only a dead writer's interrupted conversion belongs to the next process."""

from __future__ import annotations

import multiprocessing
from datetime import UTC, datetime, timedelta
from multiprocessing.connection import Connection
from pathlib import Path

import pytest
from tests.unit.application.test_format_conversion_transactions import (
    _NAS_FIXTURE_BYTES,
    _OPTIONS,
    _STAGE_BYTES,
    FakeCodec,
    _setup,
)

from beatneat.application import format_conversion_transactions as conversions
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation.writer_readiness import WriterReadiness
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.writer_lease import WriterLease, WriterRecoveringError

_OPERATION = "e" * 32


def _write(root: Path, pipe: Connection) -> None:
    codec = FakeCodec()
    sessions, backup, item, tx = _setup(root, "Track.flac", codec)
    now = datetime.now(UTC) - timedelta(hours=6)
    lease = WriterLease(sessions.kw["bind"], kind="automation call", now=lambda: now)
    publish = conversions._publish_without_replace

    def pause(stage: Path, destination: Path) -> None:
        nonlocal now
        if destination == item.source and not destination.exists():
            pipe.send("vacant")
            assert pipe.poll(120) and pipe.recv() == "wake"
            now = datetime.now(UTC)
            assert lease.renew()
            pipe.send("awake")
            assert pipe.poll(120) and pipe.recv() == "finish"
        publish(stage, destination)

    assert lease.start()
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(conversions, "_publish_without_replace", pause)
            result = tx.execute(
                item,
                options=_OPTIONS,
                recovery_root=backup,
                run_id="d" * 32,
                codec=codec,
                apply_tags=lambda *_: None,
                operation_id=_OPERATION,
            )
        assert result.state == "COMMITTED"
        assert item.source.read_bytes() == _STAGE_BYTES
        assert tx.undo(_OPERATION).state == "UNDONE"
    finally:
        lease.stop()
        sessions.kw["bind"].dispose()
        pipe.close()


@pytest.mark.parametrize("wake", [True, False], ids=["wake-and-undo", "crash"])
def test_startup_waits_for_the_process_that_vacated_the_song(tmp_path: Path, wake: bool) -> None:
    engine = create_database(tmp_path / "test.sqlite")
    sessions = create_session_factory(engine)
    recovery = []

    def recover():
        recovery.append(recover_media_transactions(sessions).format_conversions_examined)

    lease = WriterLease(engine, kind="automation API server", heartbeat_seconds=3600)
    ready = WriterReadiness(recover=recover, writes_in_flight=lambda: 0)
    ready.attach(lease)
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    writer = ctx.Process(target=_write, args=(tmp_path, child))
    writer.start()
    child.close()
    try:
        assert parent.poll(120) and parent.recv() == "vacant"
        source = tmp_path / "Track.flac"
        assert not source.exists()
        assert not lease.start()
        assert not recovery and not source.exists()
        with pytest.raises(WriterRecoveringError, match=str(writer.pid)):
            ready.admit_operation("review.apply.execute")
        tx = conversions.FormatConversionTransactions(sessions)
        assert tx.journal.entry(_OPERATION).state == "STAGED"
        if wake:
            parent.send("wake")
            assert parent.poll(120) and parent.recv() == "awake"
            assert not lease.acquire()
            assert not lease.waiting_for_owner
            parent.send("finish")
        else:
            writer.kill()
        writer.join(120)
        assert writer.exitcode is not None and (writer.exitcode == 0) is wake
        assert lease.acquire()
        assert ready.wait_for_recovery(timeout=60)
        assert recovery == [0 if wake else 1]
        assert tx.journal.entry(_OPERATION).state == ("UNDONE" if wake else "FAILED")
        assert source.read_bytes() == _NAS_FIXTURE_BYTES
        assert not tuple(tmp_path.glob(".convert-*"))
    finally:
        parent.close()
        if writer.is_alive():
            writer.kill()
            writer.join(30)
        lease.stop()
        engine.dispose()
