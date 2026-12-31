"""Navidrome after writes: one scan of everything soon after the last one, and Scan now."""

from __future__ import annotations

import threading
import time
from typing import Any

import pytest
from tests.unit.application.test_navidrome_scan_worker import (
    _connection,
    _save,
    _Scanner,
    _status,
    _undo,
    database,
)

from beatneat.application.media_server_health import read_media_server_health
from beatneat.application.navidrome_scans import NavidromeScanWorker
from beatneat.automation import navidrome_operations
from beatneat.automation.media_server_operations import MediaServerOperations
from beatneat.automation.navidrome_operations import NavidromeOperations
from beatneat.config import UserSettings
from beatneat.db.writer_lease import WriterLease
from beatneat.providers.media_server_http import MediaServerRequestError

__all__ = ["database"]


def _operations(database: Any, tmp_path: Any, scanner: _Scanner, **changes: Any) -> Any:
    connection = _connection(tmp_path).model_copy(update=changes)
    settings = UserSettings(media_server_navidrome=connection)
    operations = NavidromeOperations(
        database, lambda: settings, lambda _: scanner, health_data_directory=tmp_path
    )
    operations.worker = NavidromeScanWorker(
        database,
        lambda: connection,
        lambda _: scanner,
        owner=lambda: scanner.owner,
        clock=lambda: scanner.now,
        monotonic=lambda: scanner.now,
        pause=scanner.pause,
    )
    return operations, settings


@pytest.fixture
def lease(database: Any) -> Any:
    held = WriterLease(database.kw["bind"], kind="test")
    assert held.start()
    yield held
    held.stop()


@pytest.fixture
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(navidrome_operations, "QUIET_SECONDS", 0.05)
    monkeypatch.setattr(navidrome_operations, "LONGEST_SECONDS", 0.4)


def _until(condition: Any, seconds: float = 10.0) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "It did not happen in time."
        time.sleep(0.01)


def test_a_write_asks_for_one_scan_after_the_last_one(
    database: Any, tmp_path: Any, lease: Any, quick: None
) -> None:
    _save(database, _connection(tmp_path))
    scanner = _Scanner(_status(), _status(1), _status(2, "full-selective"))
    operations, settings = _operations(database, tmp_path, scanner)
    _undo(database, tmp_path)
    # A conversion and its Undo.
    assert operations.waiting()["change_count"] == 2
    assert operations.waiting()["message"] == "Navidrome hasn't read 2 changes yet."
    for _ in range(5):
        assert operations.follow_write()["status"] == "waiting"
    _until(lambda: operations.waiting()["status"] == "no_changes")
    # The whole library once, then the folder whose old date came back.
    assert [bool(targets) for targets in scanner.requests] == [False, True]
    _until(lambda: read_media_server_health(settings, tmp_path)[0].state == "ok")
    assert operations.stop()
    assert not any(t.name == "navidrome-scans" for t in threading.enumerate())


def test_writes_that_never_pause_are_read_too(
    database: Any, tmp_path: Any, lease: Any, quick: None
) -> None:
    _save(database, _connection(tmp_path))
    scanner = _Scanner(_status(), _status(1))
    operations, _settings = _operations(database, tmp_path, scanner)
    _undo(database, tmp_path)
    began = time.monotonic()
    while not scanner.requests:
        operations.follow_write()
        time.sleep(0.02)
        assert time.monotonic() - began < 5
    assert time.monotonic() - began >= 0.3
    operations.stop()


def test_a_program_that_does_not_write_starts_nothing(
    database: Any, tmp_path: Any, quick: None
) -> None:
    _save(database, _connection(tmp_path))
    scanner = _Scanner()
    operations, _settings = _operations(database, tmp_path, scanner)
    operations.start()
    assert operations.follow_write()["status"] == "waiting"
    off, _settings = _operations(database, tmp_path, scanner, enabled=False)
    off.start()
    assert off.follow_write() == {"status": "disabled"}
    assert off.waiting() == {"status": "disabled", "change_count": 0}
    assert not any(t.name == "navidrome-scans" for t in threading.enumerate())
    assert scanner.reads == 0


def test_the_thread_ends_with_the_writing(
    database: Any, tmp_path: Any, lease: Any, quick: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(navidrome_operations, "_IDLE_SECONDS", 0.05)
    _save(database, _connection(tmp_path))
    operations, _settings = _operations(database, tmp_path, _Scanner(_status(), _status(1)))
    operations.start()
    assert any(t.name == "navidrome-scans" for t in threading.enumerate())
    lease.stop()
    _until(lambda: not any(t.name == "navidrome-scans" for t in threading.enumerate()))


def test_a_server_that_is_away_is_asked_again_and_home_says_so(
    database: Any, tmp_path: Any, lease: Any, quick: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import navidrome_scans

    monkeypatch.setattr(navidrome_scans, "_BACKOFF", (1,))
    _save(database, _connection(tmp_path))
    away = MediaServerRequestError("away", reason="unreachable")
    scanner = _Scanner(away)
    operations, settings = _operations(database, tmp_path, scanner)
    _undo(database, tmp_path)
    operations.follow_write()
    _until(lambda: read_media_server_health(settings, tmp_path)[0].state == "not_answering")
    assert read_media_server_health(settings, tmp_path)[0].waiting == 2
    document = operations.waiting()
    assert (document["status"], document["reason"]) == ("waiting", "unreachable")
    assert document["change_count"] == 2
    scanner.replies.extend((_status(), _status(1), _status(2, "full-selective")))
    scanner.now += 3600
    _until(lambda: operations.waiting()["status"] == "no_changes")
    operations.stop()


def test_scan_now_waits_for_an_attempt_that_is_going_on(database: Any, tmp_path: Any) -> None:
    from beatneat.application.navidrome_scans import _SCANNER

    _save(database, _connection(tmp_path))
    scanner = _Scanner(_status(), _status(1), _status(1), _status(2))
    operations, _settings = _operations(database, tmp_path, scanner)
    assert _SCANNER.acquire(blocking=False)
    release = threading.Timer(0.4, _SCANNER.release)
    release.start()
    steps: list[tuple[int, int, str]] = []
    result = operations.scan_now(progress=lambda *step: steps.append(step))
    assert result["status"] == "proven"
    assert steps[-1][:2] == (1, 1)
    assert all(step[:2] == (0, 1) for step in steps[:-1])
    assert "no scan running" in steps[-2][2]
    # Nothing new since then, and the person asks all the same.
    assert operations.scan_now()["status"] == "proven"
    assert len(scanner.requests) == 2
    assert _SCANNER.acquire(blocking=False)
    try:
        assert operations.scan_now(is_cancelled=lambda: True)["status"] == "stopped"
    finally:
        _SCANNER.release()


def test_a_write_names_navidrome_without_a_request_or_a_row(database: Any, tmp_path: Any) -> None:
    """The write itself costs one look at the settings."""

    scanner = _Scanner()
    operations, _settings = _operations(database, tmp_path, scanner)
    receipt = "a" * 32

    class _Nothing:
        def any_integration_enabled(self) -> bool:
            return True

        def refresh_changes(self, _changes: Any) -> dict[str, Any]:
            return {}

        def check_lidarr(self, _roots: Any) -> dict[str, Any]:
            return {"status": "disabled"}

    shared = MediaServerOperations(
        _Nothing(),  # type: ignore[arg-type]
        lambda _receipt: [(str(tmp_path / "Music" / "Song.mp3"), "Modified")],
        navidrome=operations,
    )
    result = shared.refresh_receipts((receipt,), automatic=True)
    assert result["servers"]["navidrome"]["status"] == "waiting"
    assert scanner.reads == 0 and not scanner.requests
    with pytest.raises(ValueError, match="jriver or kodi"):
        shared.programs.preview(server="navidrome")
    assert shared.programs.waiting()["servers"]["navidrome"]["change_count"] == 0
