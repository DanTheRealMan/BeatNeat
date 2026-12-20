from __future__ import annotations

import threading
from pathlib import Path

import pytest

from beatneat import cli
from beatneat.application.upgrade_reservation import UpgradeReservationStore
from beatneat.automation.service import AutomationService
from beatneat.automation.writer_readiness import WriterReadiness
from beatneat.config import AppPaths
from beatneat.db.writer_lease import WriterLease, WriterLeaseUnavailableError
from beatneat.ui.desktop_writer import DESKTOP_WRITER_KIND, DesktopWriter

_KIND = "automation API server"


def test_replacement_clears_only_its_observed_reservation_after_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path)
    store = UpgradeReservationStore(paths.data_dir)
    old_service = AutomationService.open(paths)
    old_lease = cli._start_writer_lease(old_service, _KIND, "test api")
    try:
        result = old_service.drain_writes(exit_when_drained=True)
        pending = store.current()
        assert pending is not None
        assert pending.holder == old_lease.holder
        assert result["writer"]["restart_reservation"] == pending.identifier
        assert "restart_reservation" not in old_service.drain_writes()["writer"]
    finally:
        old_lease.stop()
        old_service.close()
    readiness = old_service.writer_readiness
    assert readiness is not None and readiness.draining and store.current() == pending
    monitor = readiness._drain_thread
    assert monitor is not None and not monitor.is_alive()
    with pytest.raises(ValueError, match="closed"):
        readiness.cancel_drain()
    with pytest.raises(ValueError, match="closed"):
        readiness.request_drain()

    def recover(_service: object, _label: str) -> dict[str, object]:
        assert store.current() == pending
        return {}

    monkeypatch.setattr(cli, "_run_startup_recovery", recover)
    replacement = AutomationService.open(paths)
    lease = cli._start_writer_lease(replacement, _KIND, "replacement api")
    try:
        assert lease.held and not store.pending()
    finally:
        lease.stop()
        replacement.close()


def test_only_the_desktop_that_received_the_exact_handoff_can_take_it(tmp_path: Path) -> None:
    paths = AppPaths.from_base(tmp_path)
    old_service = AutomationService.open(paths)
    old_lease = cli._start_writer_lease(old_service, _KIND, "test api")
    pending = None
    try:
        old_service.drain_writes()
        pending = UpgradeReservationStore(paths.data_dir).current()
        assert pending is not None
    finally:
        old_lease.stop()
        old_service.close()

    service = AutomationService.open(paths)
    lease = WriterLease(service.engine, kind=DESKTOP_WRITER_KIND, acquire_in_background=False)
    started: list[str] = []
    writer = DesktopWriter(lease, recover=lambda: started.append("recovered") or 0)
    try:
        assert not writer.start()
        assert writer.check_change() is not None and not lease.held
        assert writer.check_takeover(old_lease.holder, "wrong") is not None and not lease.held
        writer.check_takeover(old_lease.holder, pending.identifier)
        assert lease.held and not UpgradeReservationStore(paths.data_dir).pending()
        assert lease.acquired_count == 1
    finally:
        writer.stop()
        service.close()


def test_explicit_cancel_removes_the_owned_reservation(tmp_path: Path) -> None:
    paths = AppPaths.from_base(tmp_path)
    store = UpgradeReservationStore(paths.data_dir)
    service = AutomationService.open(paths)
    lease = cli._start_writer_lease(service, _KIND, "test api")
    try:
        service.drain_writes(exit_when_drained=False)
        assert store.pending()
        assert service.cancel_drain()["writer"]["cancelled"]
        assert not store.pending()
    finally:
        lease.stop()
        service.close()


def test_wrong_server_kind_and_failed_recovery_leave_the_reservation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path)
    service = AutomationService.open(paths)
    store = UpgradeReservationStore(paths.data_dir)
    pending = store.publish("synthetic-server:previous", kind=_KIND)
    wrong_kind = cli._start_writer_lease(service, "automation MCP server", "test mcp")
    try:
        assert not wrong_kind.held and store.current() == pending
    finally:
        wrong_kind.stop()
        service.close()

    monkeypatch.setattr(cli, "_run_startup_recovery", lambda *args: {"jobs_error": "Synthetic"})
    replacement = AutomationService.open(paths)
    lease = cli._start_writer_lease(replacement, _KIND, "test api")
    try:
        assert lease.held and store.current() == pending
        assert replacement.writer_readiness is not None
        assert not replacement.writer_readiness.writes_accepted
        with pytest.raises(WriterLeaseUnavailableError, match="being updated"):
            replacement.writer_readiness.admit_operation("library.roots.add")
    finally:
        lease.stop()
        replacement.close()


def test_closing_while_a_write_is_in_flight_stops_the_poll_without_calling_exit(
    tmp_path: Path,
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    counted = threading.Event()
    exited = threading.Event()

    def busy() -> int:
        if threading.current_thread() is readiness._drain_thread:
            counted.set()
        return 1

    readiness = WriterReadiness(
        recover=lambda: {}, writes_in_flight=busy, poll_seconds=60, report=lambda _: None
    )
    readiness.exit_hook = exited.set
    service.writer_readiness = readiness
    try:
        service.drain_writes()
        monitor = readiness._drain_thread
        assert monitor is not None and counted.wait(5)
    finally:
        service.close()
    assert not monitor.is_alive() and not exited.is_set()
    assert readiness.draining and not readiness.writes_accepted


def test_exit_hook_can_close_the_service_from_the_drain_thread(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    readiness = WriterReadiness(
        recover=lambda: {}, writes_in_flight=lambda: 0, exit_delay_seconds=0, report=lambda _: None
    )
    service.writer_readiness = readiness
    closed = threading.Event()

    def exit_server() -> None:
        service.close()
        closed.set()

    readiness.exit_hook = exit_server
    service.drain_writes()
    assert closed.wait(5)
    with pytest.raises(ValueError, match="closed"):
        readiness.request_drain()


def test_installation_restart_waits_for_readers_and_cannot_be_cancelled() -> None:
    existing = [1]
    ended = threading.Event()
    readiness = WriterReadiness(
        recover=lambda: {},
        writes_in_flight=lambda: 0,
        activities_in_flight=lambda: existing[0],
        exit_delay_seconds=0,
        poll_seconds=0.01,
        report=lambda message: None,
    )
    readiness.exit_hook = ended.set
    readiness.restart_after_installation_change()
    assert readiness.draining and not ended.wait(0.05)
    with pytest.raises(ValueError, match="Restart"):
        readiness.cancel_drain()
    existing[0] = 0
    assert ended.wait(2)
