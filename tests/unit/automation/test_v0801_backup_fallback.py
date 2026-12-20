"""0.8.1 (unreleased): plex_health's database backups through Plex's log download.

Example: two of Plex's scheduled backups were 0-byte ``-tmp`` files (the last good one a week
older) while the 0.7.98 check said ``not_configured``: the QNAP Databases
folder is no Windows share. ``plex_database_backup_fallback`` = ``plex_logs`` reads the backup
task's runs from ``GET /diagnostics/logs`` (read-only) when the folder is not set or not
reachable. Fakes only: no Plex server.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.test_v0801_plex_backup_logs import _production_logs

from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths


class LogPlex:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload
        self.downloads = 0

    def download_logs(self) -> bytes:
        self.downloads += 1
        return self.payload

    def butler_tasks(self) -> tuple[dict[str, Any], ...]:
        return (
            {
                "name": "BackupDatabase",
                "title": "Backup Database",
                "enabled": True,
                "interval_days": 3,
                "schedule_randomized": False,
            },
        )


def _service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, client: Any, **settings: Any
) -> AutomationService:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    service.update_settings(
        {
            "plex_enabled": True,
            "plex_credential_ref": "keyring:synthetic",
            "plex_library_key": "1",
            **settings,
        }
    )
    monkeypatch.setattr(
        service, "_configured_plex", lambda **_kwargs: (service._settings(), client, None)
    )
    return service


def test_without_a_database_folder_the_logs_say_the_backups_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = LogPlex(_production_logs())
    service = _service(tmp_path, monkeypatch, client)
    try:
        first = service._plex_database_backups(service._settings())
        second = service._plex_database_backups(service._settings())
        health = service._plex_health_document(
            service._settings(),
            type("Tracker", (), {"snapshot": lambda self, **_k: {"next_steps": []}})(),
            first,
        )
    finally:
        service.close()

    assert first is not None and first["source"] == "plex_logs"
    assert first["status"] == "failing"
    assert first["last_good"] == "2026-10-28"
    assert first["failed_since_last_good"] == ["2026-10-31", "2026-11-03"]
    assert first["butler_task"]["interval_days"] == 3
    assert second is not None and second.get("cached") is True
    assert client.downloads == 1  # read at most once per plex_database_backup_log_hours
    assert any("2026-10-31" in line for line in health["attention"])
    assert health["settings"]["plex_database_backup_fallback"] == "plex_logs"


def test_an_unreachable_folder_falls_back_and_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = LogPlex(_production_logs())
    service = _service(
        tmp_path, monkeypatch, client, plex_database_folder=str(tmp_path / "no-share")
    )
    try:
        document = service._plex_database_backups(service._settings())
    finally:
        service.close()

    assert document is not None and document["source"] == "plex_logs"
    assert document["folder_check"]["status"] == "unreachable"


def test_off_keeps_the_0798_not_configured(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client = LogPlex(_production_logs())
    service = _service(tmp_path, monkeypatch, client, plex_database_backup_fallback="off")
    try:
        document = service._plex_database_backups(service._settings())
    finally:
        service.close()

    assert document is None
    assert client.downloads == 0


def test_a_log_download_that_fails_is_unknown_with_the_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Refusing(LogPlex):
        def download_logs(self) -> bytes:
            raise PermissionError("HTTP 401")

    service = _service(tmp_path, monkeypatch, Refusing(b""))
    try:
        document = service._plex_database_backups(service._settings())
    finally:
        service.close()

    assert document is not None and document["status"] == "unknown"
    assert "HTTP 401" in document["message"]
