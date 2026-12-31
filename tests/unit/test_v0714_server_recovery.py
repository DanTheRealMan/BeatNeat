"""v0.7.14: automation servers recover interrupted media transactions after taking the lease."""

import sys
from pathlib import Path
from types import FrameType, SimpleNamespace
from typing import Any

import pytest

import beatneat.application.transaction_recovery as recovery_module
from beatneat import cli
from beatneat.application.transaction_recovery import TransactionRecoverySummary
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths


def _summary(examined: int) -> TransactionRecoverySummary:
    return TransactionRecoverySummary(examined, examined, 0, 0)


def test_slow_recovery_reports_its_step_before_health_is_available(tmp_path, monkeypatch, capsys):
    import time
    from types import SimpleNamespace

    service = AutomationService.open(AppPaths.from_base(tmp_path))
    heard = []

    def slow(*_args, **_kwargs):
        time.sleep(3.4)
        heard.append(capsys.readouterr())
        return _summary(0)

    monkeypatch.setattr(recovery_module, "recover_media_transactions", slow)
    try:
        cli._run_startup_recovery(SimpleNamespace(session_factory=service.session_factory), "test")
    finally:
        service.close()
    assert not heard[0].out
    assert "Step 1 of" in heard[0].err and "file changes" in heard[0].err
    assert "3 seconds" in heard[0].err


def test_the_lease_holder_recovers_transactions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    calls: list[Any] = []
    monkeypatch.setattr(
        recovery_module,
        "recover_media_transactions",
        lambda session_factory, **_options: calls.append(session_factory) or _summary(13),
    )
    try:
        lease = cli._start_writer_lease(service, "automation API server", "automation api")
        lease.stop()
    finally:
        service.close()

    assert calls == [service.session_factory]
    assert "recovered 13 interrupted file transaction(s): 13 committed" in capsys.readouterr().err


def test_a_read_only_server_does_not_recover(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class BusyLease:
        other_holder = "background server (process 1, host:1:x)"
        waiting_for_owner = None

        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        def start(self) -> bool:
            return False

    monkeypatch.setattr("beatneat.db.writer_lease.WriterLease", BusyLease)
    monkeypatch.setattr(
        recovery_module,
        "recover_media_transactions",
        lambda _session_factory, **_options: pytest.fail("a read-only server must not recover"),
    )

    cli._start_writer_lease(
        SimpleNamespace(engine=object(), session_factory=object()), "kind", "label"
    )


def test_recovery_errors_never_stop_the_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path))

    def broken(_session_factory: object, **_options: object) -> TransactionRecoverySummary:
        raise RuntimeError("boom")

    monkeypatch.setattr(recovery_module, "recover_media_transactions", broken)
    try:
        lease = cli._start_writer_lease(service, "automation MCP server", "automation mcp")
        assert lease.held
        lease.stop()
    finally:
        service.close()

    assert "transaction recovery failed: RuntimeError" in capsys.readouterr().err


def test_recovery_runs_against_a_real_database(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    try:
        summary = recovery_module.recover_media_transactions(service.session_factory)
    finally:
        service.close()

    assert summary == TransactionRecoverySummary(0, 0, 0, 0)


def test_desktop_and_server_run_the_same_media_families_in_order(tmp_path: Path) -> None:
    """Catch a family added to just one writer without keeping a second roster here."""
    from beatneat.application.startup_progress import (
        StartupStep,
        observe_startup,
        startup_step,
    )
    from beatneat.ui import app

    calls: list[str] = []

    def record(frame: FrameType, event: str, _arg: object) -> None:
        if event != "call" or not frame.f_code.co_name.startswith("recover_"):
            return
        module = frame.f_globals.get("__name__", "")
        if not module.startswith("beatneat.application."):
            return
        # Interrupted jobs and server maintenance reports are separate from media recovery.
        if frame.f_code.co_name in {
            "recover_interrupted_jobs",
            "recover_reported_maintenance_events",
        }:
            return
        calls.append(f"{module}.{frame.f_code.co_qualname}")

    paths = AppPaths.from_base(tmp_path)
    service = AutomationService.open(paths)
    # Exercise the server's startup entry without starting a listener or a provider.
    server = SimpleNamespace(session_factory=service.session_factory, paths=paths)
    events = []
    previous = sys.getprofile()
    try:
        sys.setprofile(record)
        result = cli._run_startup_recovery(server, "test")
        assert "transactions" in result
        server_calls = calls.copy()
        calls.clear()
        with observe_startup(events.append), startup_step(StartupStep.RECOVERY) as progress:
            app.run_startup_recovery(service.session_factory, paths, progress)
    finally:
        sys.setprofile(previous)
        service.close()

    assert calls == server_calls
    assert calls.count(f"{recovery_module.__name__}.recover_media_transactions") == 1
    assert len(calls) > 1
    # One progress checkpoint per media part, plus the jobs and retired settings.
    completed = [
        event.completed
        for event in events
        if event.step == StartupStep.RECOVERY and event.completed is not None
    ]
    assert list(dict.fromkeys(completed)) == list(range(app._RECOVERY_PARTS + 1))


def test_the_lease_holder_reports_artwork_projections(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """0.7.15: pending artwork projections (incl. superseded ones retired) are reported."""

    service = AutomationService.open(AppPaths.from_base(tmp_path))
    monkeypatch.setattr(
        recovery_module,
        "recover_media_transactions",
        lambda _session_factory, **_options: TransactionRecoverySummary(0, 0, 0, 0, 100, 98),
    )
    try:
        cli._start_writer_lease(service, "automation API server", "automation api").stop()
    finally:
        service.close()

    err = capsys.readouterr().err
    assert "finished 98 of 100 pending artwork projection(s)" in err
    assert "interrupted file transaction" not in err
