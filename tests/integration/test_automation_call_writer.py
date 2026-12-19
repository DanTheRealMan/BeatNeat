"""The desktop and either server must leave a live one-shot change alone."""

from __future__ import annotations

import json
import multiprocessing
from datetime import UTC, datetime, timedelta
from multiprocessing.connection import Connection
from pathlib import Path

import pytest

from beatneat.application.upgrade_reservation import API_SERVER_KIND, MCP_SERVER_KIND
from beatneat.automation.service import AutomationService
from beatneat.cli import _start_writer_lease, main
from beatneat.config import AppPaths
from beatneat.db import writer_lease
from beatneat.ui.app import create_desktop_writer, run_startup_recovery


def _scan(base: Path, pipe: Connection) -> None:
    paths = AppPaths.from_base(base)
    music = base / "music"
    music.mkdir()
    scan = AutomationService.scan
    then = datetime.now(UTC) - timedelta(hours=4)

    def pause(service, **kwargs):
        pipe.send("scanning")
        assert pipe.poll(300) and pipe.recv() == "resume"
        return scan(service, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
        patch.setattr(AutomationService, "scan", pause)
        patch.setattr(writer_lease, "_utc_now", lambda: then)
        args = [
            "automation",
            "call",
            "library.scan",
            "--input",
            json.dumps({"roots": [str(music)]}),
        ]
        assert main(args) == 0
    pipe.close()


def test_every_writer_waits_for_a_sleeping_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    AutomationService.open(paths).close()
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    command = ctx.Process(target=_scan, args=(tmp_path, child))
    command.start()
    child.close()
    try:
        assert parent.poll(180) and parent.recv() == "scanning"
        for kind in (API_SERVER_KIND, MCP_SERVER_KIND):
            service = AutomationService.open(paths)
            lease = _start_writer_lease(service, kind, kind)
            try:
                assert not lease.held
                activity = service.system_activity()
                assert activity["writer"]["recovery"]["runs"] == 0
                assert not activity["ready"]["writes"]
                waiting = activity["writer_lease"]["other_holder"]
                assert "automation call" in waiting and str(command.pid) in waiting
                assert "UTC" in waiting and "Ending that program" in waiting
                assert waiting in capsys.readouterr().err
            finally:
                lease.stop()
                service.close()
        service = AutomationService.open(paths)
        desktop = create_desktop_writer(
            service.engine, recover=lambda: run_startup_recovery(service.session_factory, paths)
        )
        try:
            assert not desktop.start()
            assert desktop.recovery_runs == 0
            assert str(command.pid) in (desktop.refusal() or "")
        finally:
            desktop.stop()
            service.close()
        assert main(["automation", "call", "library.scan"]) == 2
        assert "Wait for writing to be free" in capsys.readouterr().err
        assert main(["automation", "call", "library.inventory.list"]) == 0
        parent.send("resume")
        command.join(120)
        assert command.exitcode == 0
        assert writer_lease.live_holder(paths.database_path) is None
    finally:
        parent.close()
        if command.is_alive():
            command.kill()
            command.join(30)
