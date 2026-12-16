"""0.7.98 part B: Plex health in system.status and plex.status.

Example: Plex answered "503 Service Unavailable" for 6+ hours while the NAS was fine; and two
of Plex's scheduled database backups were 0-byte "-tmp" files (the last good one a week older),
found only by hand. A fake Plex transport and a
synthetic Databases folder only.
"""

from __future__ import annotations

import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import plex_health
from beatneat.application.plex_health import (
    TRACKER,
    PlexAvailabilityTracker,
    check_database_backups,
)
from beatneat.application.plex_integration import PlexClient, PlexUnavailableError
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings

_START = datetime(2026, 11, 3, 8, 10, tzinfo=UTC)


class _Clock:
    def __init__(self, moment: datetime) -> None:
        self.moment = moment

    def __call__(self) -> datetime:
        return self.moment


def _databases(folder: Path) -> Path:
    folder.mkdir(parents=True)
    (folder / "com.plexapp.plugins.library.db").write_bytes(b"x" * 100)
    for day, size, suffix in (
        ("2026-10-25", 100, ""),
        ("2026-10-28", 100, ""),
        ("2026-10-31", 0, "-tmp"),
        ("2026-11-03", 0, "-tmp"),
    ):
        (folder / f"com.plexapp.plugins.library.db-{day}{suffix}").write_bytes(b"x" * size)
        (folder / f"com.plexapp.plugins.library.blobs.db-{day}{suffix}").write_bytes(b"y" * size)
    return folder


def test_the_tracker_reports_a_long_outage_and_keeps_it_across_a_restart(tmp_path: Path) -> None:
    clock = _Clock(_START)
    tracker = PlexAvailabilityTracker(clock)
    tracker.configure(tmp_path)
    tracker.answered()
    clock.moment = _START + timedelta(minutes=1)
    tracker.unavailable("http_503", "Plex rejected the request with HTTP 503.")
    clock.moment = _START + timedelta(minutes=11)
    short = tracker.snapshot(alert_minutes=30)
    later = PlexAvailabilityTracker(_Clock(_START + timedelta(hours=6)))
    later.configure(tmp_path)  # a restart during the outage
    long = later.snapshot(alert_minutes=30)
    later.answered()
    ended = later.snapshot(alert_minutes=30)

    assert short["state"] == "unavailable" and short["long_outage"] is False
    assert short["minutes"] == 10.0 and len(short["next_steps"]) == 1
    assert long["state"] == "unavailable" and long["long_outage"] is True
    assert long["unavailable_since"].startswith("2026-11-03T08:11")
    assert "has not answered for 359 minutes" in long["message"]
    assert long["last_cause"] == "http_503" and len(long["next_steps"]) == 3
    assert ended["state"] == "ok" and ended["last_outage"]["minutes"] == 359.0


def test_failed_plex_database_backups_are_reported(tmp_path: Path) -> None:
    folder = _databases(tmp_path / "Plug-in Support" / "Databases")
    failing = check_database_backups(folder, max_age_days=7, today=date(2026, 11, 4))
    for name in ("2026-10-31-tmp", "2026-11-03-tmp"):
        (folder / f"com.plexapp.plugins.library.db-{name}").unlink()
    stale = check_database_backups(folder, max_age_days=5, today=date(2026, 11, 4))
    ok = check_database_backups(folder, max_age_days=7, today=date(2026, 10, 29))
    for path in folder.glob("com.plexapp.plugins.library.db-*"):
        path.unlink()
    none = check_database_backups(folder, max_age_days=7)
    unreachable = check_database_backups(tmp_path / "missing", max_age_days=7)

    assert failing["status"] == "failing"
    assert failing["last_good"] == "2026-10-28" and failing["last_good_age_days"] == 7
    assert failing["failed_since_last_good"] == ["2026-10-31", "2026-11-03"]
    assert "2026-10-31 and 2026-11-03 failed" in failing["message"]
    assert any("Copy the 2026-10-28 backup" in step for step in failing["next_steps"])
    assert failing["live_database_bytes"] == 100
    assert stale["status"] == "stale" and ok["status"] == "ok"
    assert none["status"] == "none" and unreachable["status"] == "unreachable"


def _service(tmp_path: Path, **settings: Any) -> AutomationService:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    configured = UserSettings(
        plex_enabled=True,
        plex_credential_ref="keyring:synthetic",
        plex_library_key="1",
        **settings,
    )
    service._settings = lambda: configured  # type: ignore[method-assign]
    return service


def test_system_status_reports_the_outage_and_the_backups_without_waiting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _databases(tmp_path / "Databases")
    service = _service(tmp_path, plex_database_folder=str(folder), plex_outage_alert_minutes=30)
    try:
        monkeypatch.setattr(service, "plex_answers", lambda: False)
        clock = _Clock(_START)
        monkeypatch.setattr(TRACKER, "_clock", clock)
        TRACKER.unavailable("http_503", "Plex rejected the request with HTTP 503.")
        clock.moment = _START + timedelta(hours=6)
        first = service.system_status()["plex_health"]
        deadline = time.monotonic() + 10
        while service._plex_health_refreshing and time.monotonic() < deadline:
            time.sleep(0.05)
        second = service.system_status()["plex_health"]
    finally:
        service.close()
        TRACKER.reset()

    assert first["configured"] is True
    assert first["availability"]["long_outage"] is True
    assert second["database_backups"]["status"] == "failing"
    assert len(second["attention"]) == 2
    assert second["attention"][0].startswith("Plex has not answered for 360 minutes")
    assert any("free space" in step for step in second["next_steps"])


def test_plex_status_answers_with_the_outage_instead_of_refusing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def busy(*_args: object) -> bytes:
        raise PlexUnavailableError("Plex rejected the request with HTTP 503.", cause="http_503")

    service = _service(tmp_path)
    try:
        client = PlexClient("http://127.0.0.1:32400", transport=busy)
        monkeypatch.setattr(service, "_plex_client", lambda *_args, **_kwargs: client)
        status = service.invoke("plex.status", {})
        snapshot = TRACKER.snapshot(alert_minutes=30)
    finally:
        service.close()
        TRACKER.reset()

    assert status["available"] is False and status["server"] is None
    assert "503" in status["error"]
    assert status["health"]["availability"]["state"] == "unavailable"
    assert snapshot["last_cause"] == "http_503"  # the client told the tracker
    assert UserSettings().plex_outage_alert_minutes == 30
    assert UserSettings().plex_database_backup_check == "when_reachable"
    assert UserSettings().plex_database_folder is None
    assert plex_health.backup_check_due(None, 5) is True
