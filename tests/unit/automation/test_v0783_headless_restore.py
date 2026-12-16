"""0.7.83: the automation servers apply a scheduled database restore at their start.

Before 0.7.83 only the desktop applied one, so ``maintenance.database.restore`` on a machine
that runs only the API server never took effect (the operator had to run the
tool's code in-process with the server stopped). Now ``automation api`` and ``automation mcp``
apply it before they open the database, under the desktop's lease rule (postponed while another
live process holds the writer lease), report it in ``/v1/status/busy`` and on stderr, and
``automation restore-apply`` applies it with nothing running.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from beatneat import cli
from beatneat.application.database_maintenance import DatabaseMaintenanceService
from beatneat.application.startup_restore import apply_pending_restore_at_startup
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db import sqlite_library
from beatneat.db.engine import create_database
from beatneat.db.writer_lease import WriterLease

TOKEN = "test-token-v0783"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
# The API is driven in-process through TestClient (asyncio needs a loopback socket pair).
pytestmark = pytest.mark.allow_loopback
DESKTOP = "BeatNeat desktop"


def _marker(database: Path) -> str:
    with closing(sqlite_library.connect(database)) as connection:
        row = connection.execute("SELECT value FROM app_settings WHERE key = 'marker'").fetchone()
    return str(row[0])


def _set_marker(engine: Engine, value: str) -> None:
    with engine.begin() as connection:
        connection.exec_driver_sql("DELETE FROM app_settings WHERE key = 'marker'")
        connection.exec_driver_sql(
            "INSERT INTO app_settings (key, value, updated_at) VALUES "
            f"('marker', '\"{value}\"', CURRENT_TIMESTAMP)"
        )


@pytest.fixture
def scheduled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[AppPaths]:
    """A database whose marker is "current" with a restore of the "backup" state scheduled."""

    paths = AppPaths.from_base(tmp_path / "app")
    paths.data_dir.mkdir(parents=True)
    engine = create_database(paths.database_path)
    _set_marker(engine, "backup")
    maintenance = DatabaseMaintenanceService(paths.database_path, paths.data_dir)
    backup = maintenance.create_backup(tmp_path / "backup.sqlite3")
    _set_marker(engine, "current")
    engine.dispose()
    maintenance.schedule_restore(backup.path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    monkeypatch.setenv("BEATNEAT_API_TOKEN", TOKEN)
    yield paths


@pytest.fixture
def other_writer(scheduled: AppPaths) -> Iterator[WriterLease]:
    """Another live process (a desktop) holding the database writer lease."""

    engine = create_database(scheduled.database_path)
    lease = WriterLease(engine, kind=DESKTOP, heartbeat_seconds=3600)
    assert lease.start()
    try:
        yield lease
    finally:
        lease.stop()
        engine.dispose()


# ---- the shared rule -------------------------------------------------------------------------


def test_a_start_applies_postpones_or_reports_a_scheduled_restore(
    scheduled: AppPaths, tmp_path: Path
) -> None:
    postponed = apply_pending_restore_at_startup(
        scheduled.database_path, scheduled.data_dir, holder=lambda _path: "server (process 7)"
    )
    assert postponed.status == "postponed"
    assert postponed.holder == "server (process 7)"
    assert "postponed" in str(postponed.message())
    assert _marker(scheduled.database_path) == '"current"'

    applied = apply_pending_restore_at_startup(scheduled.database_path, scheduled.data_dir)
    assert applied.status == "applied"
    assert _marker(scheduled.database_path) == '"backup"'
    document = applied.document()
    assert document["rescue_backup"] is not None and Path(document["rescue_backup"]).is_file()
    assert document["restored_sha256"] == document["pending_sha256"]
    assert _marker(Path(document["rescue_backup"])) == '"current"'

    nothing = apply_pending_restore_at_startup(scheduled.database_path, scheduled.data_dir)
    assert nothing.status == "none" and nothing.message() is None

    maintenance = DatabaseMaintenanceService(scheduled.database_path, scheduled.data_dir)
    pending = maintenance.schedule_restore(tmp_path / "backup.sqlite3")
    pending.staged_path.write_bytes(b"changed after approval")
    before = scheduled.database_path.read_bytes()
    failed = apply_pending_restore_at_startup(scheduled.database_path, scheduled.data_dir)
    assert failed.status == "failed"
    assert "DatabaseMaintenanceError" in str(failed.error)
    assert scheduled.database_path.read_bytes() == before


# ---- the servers -----------------------------------------------------------------------------


def _serve_api(monkeypatch: pytest.MonkeyPatch, seen: dict[str, Any]) -> int:
    import uvicorn

    def fake_run(server: Any) -> None:
        with TestClient(server.config.app) as client:
            seen["busy"] = client.get("/v1/status/busy", headers=HEADERS).json()

    monkeypatch.setattr(uvicorn.Server, "run", fake_run)
    return cli.main(["automation", "api", "--port", "8796"])


def test_the_api_server_applies_a_scheduled_restore_before_it_opens_the_database(
    scheduled: AppPaths, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen: dict[str, Any] = {}

    assert _serve_api(monkeypatch, seen) == 0

    assert _marker(scheduled.database_path) == '"backup"'
    restore = seen["busy"]["database_restore"]
    assert restore["startup"]["status"] == "applied"
    assert restore["scheduled"] == {"scheduled": False}
    assert "the scheduled database restore was applied" in capsys.readouterr().err


def test_the_api_server_postpones_a_restore_while_another_process_writes(
    scheduled: AppPaths,
    other_writer: WriterLease,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    seen: dict[str, Any] = {}

    assert _serve_api(monkeypatch, seen) == 0

    assert _marker(scheduled.database_path) == '"current"'
    restore = seen["busy"]["database_restore"]
    assert restore["startup"]["status"] == "postponed"
    assert DESKTOP in restore["startup"]["holder"]
    assert restore["scheduled"]["scheduled"] is True
    assert "restore-apply" in restore["scheduled"]["applies"]
    err = capsys.readouterr().err
    assert "automation api: the scheduled database restore was postponed" in err


def test_the_mcp_server_applies_a_scheduled_restore(
    scheduled: AppPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    import beatneat.automation.mcp_server as mcp_module

    seen: dict[str, Any] = {}

    class _Server:
        def __init__(self, service: AutomationService, *, on_ready: Callable[[], None]) -> None:
            self.service = service
            self.on_ready = on_ready

        def run(self, **_options: Any) -> None:
            self.on_ready()
            seen["activity"] = self.service.system_activity()

    monkeypatch.setattr(mcp_module, "create_mcp_server", _Server)

    assert cli.main(["automation", "mcp"]) == 0

    assert _marker(scheduled.database_path) == '"backup"'
    assert seen["activity"]["database_restore"]["startup"]["status"] == "applied"


def test_a_call_or_status_never_applies_a_restore(
    scheduled: AppPaths, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["automation", "status", "--json"]) == 0
    capsys.readouterr()
    assert _marker(scheduled.database_path) == '"current"'
    service = AutomationService.open(scheduled)
    try:
        restore = service.system_activity()["database_restore"]
    finally:
        service.close()
    assert restore["startup"] is None
    assert restore["scheduled"]["scheduled"] is True


# ---- the terminal ----------------------------------------------------------------------------


def test_restore_apply_applies_postpones_and_reports(
    scheduled: AppPaths, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    engine = create_database(scheduled.database_path)
    lease = WriterLease(engine, kind=DESKTOP, heartbeat_seconds=3600)
    assert lease.start()
    try:
        assert cli.main(["automation", "restore-apply"]) == 1
        out = capsys.readouterr().out
        assert out.startswith("database restore: postponed")
        assert DESKTOP in out
        assert _marker(scheduled.database_path) == '"current"'
    finally:
        lease.stop()
        engine.dispose()

    assert cli.main(["automation", "restore-apply", "--json"]) == 0
    document = json.loads(capsys.readouterr().out)
    assert document["status"] == "applied"
    assert _marker(scheduled.database_path) == '"backup"'

    assert cli.main(["automation", "restore-apply"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "database restore: none",
        "no database restore or compaction is scheduled",
    ]

    maintenance = DatabaseMaintenanceService(scheduled.database_path, scheduled.data_dir)
    pending = maintenance.schedule_restore(tmp_path / "backup.sqlite3")
    pending.staged_path.write_bytes(b"changed after approval")
    assert cli.main(["automation", "restore-apply"]) == 2
    assert "the current database was kept" in capsys.readouterr().out


def test_a_scheduled_restore_says_where_it_applies(scheduled: AppPaths, tmp_path: Path) -> None:
    service = AutomationService.open(scheduled)
    try:
        preview = service.invoke(
            "maintenance.database.preview_restore", {"source": str(tmp_path / "backup.sqlite3")}
        )
        result = service.invoke(
            "maintenance.database.restore",
            {
                "source": str(tmp_path / "backup.sqlite3"),
                "confirmation_id": preview["confirmation_id"],
            },
        )
    finally:
        service.close()
    assert "automation server" in result["applies"]
    assert "restore-apply" in result["applies"]
