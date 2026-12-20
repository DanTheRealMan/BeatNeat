"""0.8.1 (unreleased): Plex's scheduled database backups judged from Plex's own log download.

Example: Plex's Butler task BackupDatabase leaves 0-byte "-tmp" files on two nights after the
last good backup (the fixture's 2026-10-31 and 2026-11-03 after 2026-10-28), and the Databases
folder on a QNAP is not a Windows share, so the folder check says not_configured. Zips built in
memory with fake "Plex Media Server*.log" files only: no Plex, no network.
"""

from __future__ import annotations

import io
import json
import struct
import zipfile
from collections.abc import Mapping
from datetime import date, datetime
from typing import Any

import pytest

from beatneat.application import plex_backup_logs
from beatneat.application.plex_backup_logs import (
    MAX_ARCHIVE_ENTRIES,
    backup_runs_from_logs,
    backup_status_from_logs,
    redact_log_line,
)

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_TODAY = date(2026, 11, 6)
_NOW = datetime(2026, 11, 6, 10, 0)
_BUTLER: tuple[dict[str, Any], ...] = (
    {
        "name": "OptimizeDatabase",
        "title": "Optimize Database",
        "description": "",
        "enabled": True,
        "interval_days": 7,
        "schedule_randomized": False,
    },
    {
        "name": "BackupDatabase",
        "title": "Backup Database",
        "description": "Create a backup copy of the server's database in the configured "
        "backup directory",
        "enabled": True,
        "interval_days": 3,
        "schedule_randomized": False,
    },
)


def _stamp(at: datetime) -> str:
    return (
        f"{_MONTHS[at.month - 1]} {at.day:02d}, {at.year} {at:%H:%M:%S}."
        f"{at.microsecond // 1000:03d}"
    )


def _line(at: datetime, message: str, level: str = "DEBUG", thread: str = "140234567890") -> str:
    return f"{_stamp(at)} [{thread}] {level} - {message}"


def _log(*lines: str, newline: str = "\n") -> bytes:
    return (newline.join(lines) + newline).encode("utf-8")


def _zip(entries: Mapping[str, bytes], *, compression: int = zipfile.ZIP_DEFLATED) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def _status(
    payload: bytes,
    *,
    butler: tuple[dict[str, Any], ...] | None = _BUTLER,
    max_age_days: int = 7,
    now: datetime = _NOW,
) -> dict[str, Any]:
    document = backup_status_from_logs(
        backup_runs_from_logs(payload),
        butler=butler,
        max_age_days=max_age_days,
        today=now.date(),
        now=now,
    )
    json.dumps(document)  # always serialisable
    return document


def _production_logs() -> bytes:
    """The 2026-10-28 good run, the 10-31 failure (said in a continuation line), the 11-03 run
    that never finished, rotated over four logs (one in a folder, CRLF), with other logs."""

    oldest = _log(
        _line(datetime(2026, 10, 27, 23, 0), "Butler: task BackupDatabase scheduled for 02:03"),
        _line(
            datetime(2026, 10, 28, 2, 3, 1, 120_000),
            "Butler: Starting task BackupDatabase",
            thread="0x7f3a2b1c0700",
        ),
        _line(
            datetime(2026, 10, 28, 2, 3, 2),
            "Database backup: copying the database to /share/PlexData/Plex Media Server/"
            "Plug-in Support/Databases/com.plexapp.plugins.library.db-2026-10-28-tmp",
        ),
        _line(
            datetime(2026, 10, 28, 2, 4, 40), "Butler: Task BackupDatabase completed", level="INFO"
        ),
        _line(datetime(2026, 10, 28, 5, 0), "Library scan finished", level="INFO"),
    )
    failed = _log(
        _line(datetime(2026, 10, 31, 1, 59), "Something else entirely", level="INFO"),
        _line(datetime(2026, 10, 31, 2, 3), "Butler: Starting task BackupDatabase", thread="12345"),
        _line(
            datetime(2026, 10, 31, 2, 3, 1),
            "Database backup: copying to com.plexapp.plugins.library.db-2026-10-31-tmp",
        ),
        _line(datetime(2026, 10, 31, 2, 3, 5), "Database backup: the copy stopped:"),
        "    SQLITE_FULL: database or disk is full",
        "    (statement aborts at 3)",
        _line(datetime(2026, 10, 31, 9, 0), "Done with the morning chores", level="INFO"),
        newline="\r\n",
    )
    middle = b"".join(
        (
            _line(datetime(2026, 11, 1, 12, 0), "Played caf").encode() + b"\xe9 \xff\xfe\n",
            _line(datetime(2026, 11, 2, 12, 0), "Nothing about it", level="VERBOSE").encode(),
            b"\n\x80\x81 continuation with broken bytes\n",
        )
    )
    current = _log(
        _line(datetime(2026, 11, 3, 2, 3), "Butler: Starting task BackupDatabase"),
        _line(
            datetime(2026, 11, 3, 2, 3, 2),
            "Database backup: copying to com.plexapp.plugins.library.db-2026-11-03-tmp",
        ),
        _line(datetime(2026, 11, 3, 8, 0), "Unrelated: transcoder session ended", level="INFO"),
        _line(datetime(2026, 11, 6, 9, 30), "Still alive", level="INFO"),
    )
    return _zip(
        {
            "Plex Media Server.3.log": oldest,
            "Logs/Plex Media Server.2.log": failed,
            "Plex Media Server.1.log": middle,
            "Plex Media Server.log": current,
            # Not Plex Media Server logs: never read, even when they mention the backup.
            "Plex Media Scanner.log": _log(
                _line(datetime(2026, 11, 5, 2, 3), "Butler: Starting task BackupDatabase"),
                _line(datetime(2026, 11, 5, 2, 4), "Butler: Task BackupDatabase completed"),
            ),
            "PMS Plugin Logs/com.plexapp.system.log": b"Database backup completed\n",
        }
    )


def test_the_failing_pattern_names_the_last_good_backup() -> None:
    document = _status(_production_logs())

    assert document["source"] == "plex_logs"
    assert document["status"] == "failing"
    assert document["last_good"] == "2026-10-28"
    assert document["last_good_age_days"] == 9
    assert document["failed_since_last_good"] == ["2026-10-31", "2026-11-03"]
    assert document["max_age_days"] == 7
    assert "2026-10-31 and 2026-11-03" in document["message"]
    assert "2026-10-28" in document["message"]
    assert any("free space" in step for step in document["next_steps"])
    assert any("2026-10-28 backup" in step for step in document["next_steps"])
    assert document["patterns_verified"] is True

    runs = document["runs"]
    assert [run["date"] for run in runs] == ["2026-11-03", "2026-10-31", "2026-10-28"]
    assert [run["outcome"] for run in runs] == ["unfinished", "failed", "succeeded"]
    assert runs[0]["in_progress"] is False and runs[0]["finished_at"] is None
    assert runs[2]["started_at"] == "2026-10-28T02:03:01.120000"
    assert runs[2]["finished_at"] == "2026-10-28T02:04:40"
    assert runs[2]["backup_files"] == ["com.plexapp.plugins.library.db-2026-10-28-tmp"]
    assert all(run["start_line_seen"] for run in runs)
    failure_text = " ".join(item["text"] for item in runs[1]["evidence"])
    assert "SQLITE_FULL: database or disk is full" in failure_text  # from a continuation line
    assert runs[1]["evidence"][0]["file"] == "Logs/Plex Media Server.2.log"
    assert all(len(item["text"]) <= 300 for run in runs for item in run["evidence"])
    # The scanner's log (a "completed" run on 11-05) was not read.
    assert "2026-11-05" not in json.dumps(runs)

    logs = document["logs_read"]
    assert [item["name"] for item in logs] == [
        "Plex Media Server.3.log",
        "Logs/Plex Media Server.2.log",
        "Plex Media Server.1.log",
        "Plex Media Server.log",
    ]
    assert logs[0]["first_at"] == "2026-10-27T23:00:00"
    assert logs[-1]["last_at"] == "2026-11-06T09:30:00"
    assert logs[1]["lines"] == 7 and logs[1]["dated_lines"] == 5  # CRLF, two continuations
    assert logs[2]["lines"] == 3 and logs[2]["error"] is None  # non-UTF-8 bytes replaced
    assert document["logs_span"] == {
        "first_at": "2026-10-27T23:00:00",
        "last_at": "2026-11-06T09:30:00",
    }
    assert document["archive_entries"] == 6
    assert document["butler_task"]["enabled"] is True
    assert document["butler_task"]["interval_days"] == 3
    # The schedule notice is not a run.
    assert document["other_mentions"]["count"] == 1
    assert "scheduled for 02:03" in document["other_mentions"]["samples"][0]["text"]


def test_a_recent_success_is_ok() -> None:
    payload = _zip(
        {
            "Plex Media Server.log": _log(
                _line(datetime(2026, 11, 2, 2, 3), "Butler: Starting task BackupDatabase"),
                _line(datetime(2026, 11, 2, 2, 4), "Butler: Task BackupDatabase completed"),
                _line(
                    datetime(2026, 11, 5, 2, 3, 0, 5_000),
                    "Butler: Starting task BackupDatabase",
                    level="VERBOSE",
                    thread="0x7f00aa11bb22",
                ),
                _line(
                    datetime(2026, 11, 5, 2, 3, 30),
                    "Database backup finished: "
                    "com.plexapp.plugins.library.db-2026-11-05 (0 errors)",
                    level="INFO",
                ),
                _line(datetime(2026, 11, 6, 9, 0), "Other", level="INFO"),
            )
        }
    )

    document = _status(payload)

    assert document["status"] == "ok"
    assert document["last_good"] == "2026-11-05"
    assert document["last_good_age_days"] == 1
    assert document["failed_since_last_good"] == []
    assert document["next_steps"] == []
    assert [run["outcome"] for run in document["runs"]] == ["succeeded", "succeeded"]
    assert document["runs"][0]["backup_files"] == ["com.plexapp.plugins.library.db-2026-11-05"]


def test_an_old_success_only_is_stale() -> None:
    payload = _zip(
        {
            "Plex Media Server.1.log": _log(
                _line(datetime(2026, 10, 20, 2, 3), "Butler: Starting task BackupDatabase"),
                _line(datetime(2026, 10, 20, 2, 4), "Butler: Task BackupDatabase completed"),
            ),
            "Plex Media Server.log": _log(
                _line(datetime(2026, 11, 6, 9, 0), "Other", level="INFO"),
            ),
        }
    )

    document = _status(payload, max_age_days=7)

    assert document["status"] == "stale"
    assert document["last_good"] == "2026-10-20"
    assert document["last_good_age_days"] == 17
    assert document["failed_since_last_good"] == []
    assert "more than 7" in document["message"]
    assert document["next_steps"]


def test_no_backup_line_in_rotated_logs_is_unknown_and_says_what_was_read() -> None:
    payload = _zip(
        {
            "Logs/Plex Media Server.log": _log(
                _line(
                    datetime(2026, 11, 5, 4, 0),
                    "Request: [192.0.2.10:5000] GET /library",
                    level="INFO",
                ),
                _line(datetime(2026, 11, 6, 9, 0), "Other", level="INFO"),
            ),
        }
    )

    document = _status(payload)

    assert document["status"] == "unknown"
    assert document["runs"] == []
    assert document["last_good"] is None and document["failed_since_last_good"] == []
    assert "Logs/Plex Media Server.log" in document["message"]
    assert "2026-11-05 04:00" in document["message"]
    assert "every 3 days" in document["message"]
    assert "rotated" in document["message"]
    assert document["next_steps"]
    assert "error" not in document


def test_lines_without_plexs_format_are_unknown_and_say_so() -> None:
    document = _status(_zip({"Plex Media Server.log": b"just\nsome\ntext about backup\n"}))

    assert document["status"] == "unknown"
    assert "none of their 3 line(s) has Plex's log-line format" in document["message"]


def test_a_disabled_or_absent_butler_task_is_none() -> None:
    disabled = tuple(
        {**task, "enabled": False} if task["name"] == "BackupDatabase" else task for task in _BUTLER
    )

    document = _status(_production_logs(), butler=disabled)

    assert document["status"] == "none"
    assert "turned off" in document["message"]
    assert document["butler_task"]["found"] is True
    assert document["butler_task"]["enabled"] is False
    assert any("Scheduled Tasks" in step for step in document["next_steps"])

    absent = _status(_production_logs(), butler=_BUTLER[:1])
    assert absent["status"] == "none"
    assert absent["butler_task"] == {"found": False, "tasks_listed": 1}

    not_read = _status(_production_logs(), butler=None)
    assert not_read["status"] == "failing"
    assert not_read["butler_task"] is None


def test_a_backup_still_running_does_not_fail_the_check() -> None:
    payload = _zip(
        {
            "Plex Media Server.log": _log(
                _line(datetime(2026, 11, 3, 2, 3), "Butler: Starting task BackupDatabase"),
                _line(datetime(2026, 11, 3, 2, 4), "Butler: Task BackupDatabase completed"),
                _line(datetime(2026, 11, 6, 2, 3), "Butler: Starting task BackupDatabase"),
                _line(
                    datetime(2026, 11, 6, 2, 3, 2),
                    "Database backup: copying to com.plexapp.plugins.library.db-2026-11-06-tmp",
                ),
            )
        }
    )

    running = _status(payload, now=datetime(2026, 11, 6, 2, 30))
    assert running["status"] == "ok"
    assert running["last_good"] == "2026-11-03"
    assert "still running" in running["message"]
    assert running["runs"][0]["in_progress"] is True

    later = _status(payload, now=datetime(2026, 11, 6, 9, 0))
    assert later["status"] == "failing"
    assert later["failed_since_last_good"] == ["2026-11-06"]
    assert later["runs"][0]["in_progress"] is False


def test_a_manual_rerun_after_a_failure_is_its_own_run() -> None:
    payload = _zip(
        {
            "Plex Media Server.log": _log(
                _line(datetime(2026, 11, 6, 2, 3), "Butler: Starting task BackupDatabase"),
                _line(
                    datetime(2026, 11, 6, 2, 3, 5),
                    "Database backup failed: No space left on device",
                    level="ERROR",
                ),
                _line(
                    datetime(2026, 11, 6, 2, 40),
                    "Request: [192.0.2.10:5555 (Subnet)] PUT /butler/BackupDatabase (12 live) "
                    "#1a Signed-in Token (owner)",
                ),
                _line(
                    datetime(2026, 11, 6, 2, 40, 1),
                    "Completed: [192.0.2.10:5555] 200 PUT /butler/BackupDatabase (12 live) 3ms",
                ),
                _line(datetime(2026, 11, 6, 2, 42), "Butler: Task BackupDatabase completed"),
            )
        }
    )

    document = _status(payload)

    assert [run["outcome"] for run in document["runs"]] == ["succeeded", "failed"]
    assert document["status"] == "ok"
    assert document["other_mentions"]["count"] == 1  # the HTTP "Completed:" line


def test_a_storage_error_inside_an_open_run_fails_it() -> None:
    payload = _zip(
        {
            "Plex Media Server.log": _log(
                _line(datetime(2026, 11, 5, 2, 3), "Butler: Starting task BackupDatabase"),
                _line(
                    datetime(2026, 11, 5, 2, 3, 4),
                    "SQLITE3:0x80000001, 13, os_unix.c: write failed: database or disk is full",
                    level="ERROR",
                ),
                _line(datetime(2026, 11, 5, 4, 0), "Unrelated: disk is full", level="ERROR"),
            )
        }
    )

    document = _status(payload)

    assert document["status"] == "failing"
    run = document["runs"][0]
    assert run["outcome"] == "failed"
    assert [item["kind"] for item in run["evidence"]] == ["backup", "storage_error"]


def test_tokens_never_leak_into_the_document() -> None:
    payload = _zip(
        {
            "Plex Media Server.log": _log(
                _line(
                    datetime(2026, 11, 5, 2, 3),
                    "Request: [192.0.2.10:5555 (Subnet)] PUT /butler/BackupDatabase?"
                    "X-Plex-Token=abc123&X-Plex-Client-Identifier=x (12 live)",
                ),
                "    X-Plex-Token: abc123",
                "    Authorization: Bearer abc123",
                _line(
                    datetime(2026, 11, 5, 2, 3, 1),
                    'Database backup: PlexOnlineToken="abc123" token=abc123 '
                    "url=http%3A%2F%2Fhost%2F%3FX-Plex-Token%3Dabc123%26a%3D1",
                ),
                _line(
                    datetime(2026, 11, 5, 2, 4),
                    '{"X-Plex-Token":"abc123"} Butler: Task BackupDatabase completed',
                ),
                _line(
                    datetime(2026, 11, 5, 3, 0),
                    "Butler: BackupDatabase next run scheduled, X-Plex-Token abc123",
                ),
            )
        }
    )

    document = _status(payload)
    text = json.dumps(document)

    assert "abc123" not in text
    assert "REDACTED" in text
    assert document["status"] == "ok"
    assert document["other_mentions"]["count"] == 1


def test_redaction_forms() -> None:
    assert redact_log_line("GET /a?X-Plex-Token=abc123&b=1") == "GET /a?X-Plex-Token=REDACTED&b=1"
    assert redact_log_line("X-Plex-Token: abc123") == "X-Plex-Token: REDACTED"
    assert redact_log_line("X-Plex-Token abc123def") == "X-Plex-Token REDACTED"
    assert redact_log_line('<User authToken="abc123" />') == '<User authToken="REDACTED" />'
    assert redact_log_line("password=hunter2 ok") == "password=REDACTED ok"
    assert redact_log_line("Signed-in Token (owner)") == "Signed-in Token (owner)"
    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJl"
    assert redact_log_line(f"jwt {jwt}") == "jwt REDACTED"
    long = redact_log_line("x" * 1_000 + " X-Plex-Token=abc123")
    assert len(long) == 300 and long.endswith("...") and "abc123" not in long
    assert redact_log_line("a\x00b\x1bc") == "a?b?c"


def _forge_declared_size(payload: bytes, size: int) -> bytes:
    data = bytearray(payload)
    position = data.find(b"PK\x01\x02")
    while position >= 0:
        struct.pack_into("<I", data, position + 24, size)
        position = data.find(b"PK\x01\x02", position + 4)
    return bytes(data)


def test_a_zip_bomb_is_refused_with_a_clear_document() -> None:
    small = _zip(
        {"Plex Media Server.log": _log(_line(datetime(2026, 11, 5, 2, 3), "x"))},
        compression=zipfile.ZIP_STORED,
    )
    forged = _forge_declared_size(small, 300 * 1024 * 1024)

    scan = backup_runs_from_logs(forged)
    assert scan.error == "too_large"
    assert scan.runs == () and scan.logs_read == ()

    document = _status(forged)
    assert document["status"] == "unknown"
    assert document["error"]["code"] == "too_large"
    assert "zip bomb" in document["message"]
    assert document["next_steps"]


def test_the_declared_sizes_of_all_the_logs_count(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plex_backup_logs, "MAX_LOG_UNCOMPRESSED_BYTES", 1024 * 1024)
    zeros = b"\0" * (600 * 1024)  # deflates to a few hundred bytes each
    payload = _zip({"Plex Media Server.log": zeros, "Plex Media Server.1.log": zeros})

    assert len(payload) < 10_000
    assert backup_runs_from_logs(payload).error == "too_large"


def test_too_many_entries_are_refused() -> None:
    payload = _zip(
        {f"PMS Plugin Logs/{index}.log": b"" for index in range(MAX_ARCHIVE_ENTRIES + 1)}
    )

    scan = backup_runs_from_logs(payload)

    assert scan.error == "too_many_entries"
    document = _status(payload)
    assert document["status"] == "unknown"
    assert document["error"]["code"] == "too_many_entries"
    assert "refused as unsafe" in document["message"]


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        (b"", "empty"),
        (b"<html><body>503 Service Unavailable</body></html>", "not_a_zip"),
        (b"PK\x03\x04" + b"\0" * 200, "not_a_zip"),
    ],
)
def test_a_payload_that_is_not_a_zip_gives_an_error_document(payload: bytes, code: str) -> None:
    document = _status(payload)

    assert document["status"] == "unknown"
    assert document["error"]["code"] == code
    assert document["message"].startswith("Plex's log download could not be used")
    assert document["runs"] == [] and document["logs_read"] == []


def test_a_truncated_zip_gives_an_error_document() -> None:
    payload = _production_logs()

    document = _status(payload[: len(payload) // 2])

    assert document["status"] == "unknown"
    assert document["error"]["code"] == "not_a_zip"


def test_a_zip_without_plex_media_server_logs_says_so() -> None:
    document = _status(_zip({"Plex Media Scanner.log": b"x\n", "Plex Tuner Service.log": b"y\n"}))

    assert document["status"] == "unknown"
    assert document["error"]["code"] == "no_plex_logs"
    assert "Plex Media Scanner.log" in document["message"]


def test_an_entry_in_an_unsupported_compression_is_skipped() -> None:
    payload = _zip(
        {
            "Plex Media Server.log": _log(
                _line(datetime(2026, 11, 5, 2, 3), "Butler: Starting task BackupDatabase"),
            )
        },
        compression=zipfile.ZIP_BZIP2,
    )

    document = _status(payload)

    assert document["status"] == "unknown"
    assert "compression method 12" in document["logs_read"][0]["error"]


def test_the_line_limit_reads_the_newest_log_first() -> None:
    payload = _zip(
        {
            "Plex Media Server.1.log": _log(
                _line(datetime(2026, 11, 1, 2, 3), "Butler: Starting task BackupDatabase"),
                _line(datetime(2026, 11, 1, 2, 4), "Butler: Task BackupDatabase completed"),
            ),
            "Plex Media Server.log": _log(
                _line(datetime(2026, 11, 5, 2, 3), "Butler: Starting task BackupDatabase"),
                _line(datetime(2026, 11, 5, 2, 4), "Butler: Task BackupDatabase completed"),
                _line(datetime(2026, 11, 5, 3, 0), "Other", level="INFO"),
            ),
        }
    )

    scan = backup_runs_from_logs(payload, max_lines=2)

    assert [run.day for run in scan.runs] == [date(2026, 11, 5)]
    by_name = {item.name: item for item in scan.logs_read}
    assert by_name["Plex Media Server.log"].truncated is True
    assert by_name["Plex Media Server.1.log"].truncated is True
    assert by_name["Plex Media Server.1.log"].lines == 0
    with pytest.raises(ValueError):
        backup_runs_from_logs(payload, max_lines=0)


def test_an_aware_now_is_read_as_local_time() -> None:
    payload = _zip(
        {
            "Plex Media Server.log": _log(
                _line(datetime(2026, 11, 5, 2, 3), "Butler: Starting task BackupDatabase"),
                _line(datetime(2026, 11, 5, 2, 4), "Butler: Task BackupDatabase completed"),
            )
        }
    )
    aware = datetime(2026, 11, 6, 10, 0).astimezone()

    document = backup_status_from_logs(
        backup_runs_from_logs(payload), butler=_BUTLER, max_age_days=7, now=aware
    )

    assert document["status"] == "ok"
    assert document["last_good_age_days"] == 1


# The real wording (0.8.6): Plex Media Server 1.43.5's log of a Butler run on a
# QNAP, copied line for line (no token appears in these lines). Each database is backed up in
# turn, seconds apart, and the two make one run.
_REAL_LIBRARY = "[Database backup/com.plexapp.plugins.library.db]"
_REAL_BLOBS = "[Database backup/com.plexapp.plugins.library.blobs.db]"


def _real_run(day: int, *, library_code: int = 0) -> list[str]:
    def at(hour: int, minute: int, second: int, millis: int) -> datetime:
        return datetime(2026, 11, day, hour, minute, second, millis * 1000)

    lines = [
        _line(
            at(2, 0, 44, 460), "Butler: we're in the window, starting.", thread="139753260829496"
        ),
        _line(at(2, 0, 44, 460), "Butler: Waking up!", thread="139753260829496"),
        _line(
            at(2, 0, 44, 460),
            "Butler: Scheduling randomized task 'RefreshPeriodicMetadata' in 21 minutes.",
            thread="139753260829496",
        ),
        _line(
            at(2, 0, 44, 462),
            f"{_REAL_LIBRARY} Activity: registered new activity "
            '8dc93a17-4a79-489b-b70d-f9871a976dc1 - "Database"',
            thread="139753258720056",
        ),
        _line(
            at(2, 1, 12, 405),
            f"{_REAL_LIBRARY} Beginning database backup",
            thread="139753258720056",
        ),
    ]
    lines += [
        _line(at(2, 1, 12, 405), f"{_REAL_LIBRARY} Captured session {n}.", thread="139753258720056")
        for n in range(20)
    ]
    lines += [
        _line(
            at(2, 1, 15, 334),
            f"{_REAL_LIBRARY} Database backup completed: {library_code}",
            thread="139753258720056",
        ),
        _line(
            at(2, 1, 15, 335),
            f"{_REAL_LIBRARY} Activity: Ended activity 8dc93a17-4a79-489b-b70d-f9871a976dc1.",
            thread="139753258720056",
        ),
    ]
    if library_code == 0:
        lines.append(
            _line(at(2, 1, 15, 335), "Butler: backed up your database", thread="139753258720056")
        )
    lines += [
        _line(
            at(2, 1, 15, 336),
            f"{_REAL_BLOBS} Activity: registered new activity "
            '4f980ab1-c6c6-4105-ba2d-6e887d448fda - "Database"',
            thread="139753258720056",
        ),
        _line(
            at(2, 1, 30, 985), f"{_REAL_BLOBS} Beginning database backup", thread="139753258720056"
        ),
        _line(at(2, 1, 30, 985), f"{_REAL_BLOBS} Captured session 0.", thread="139753258720056"),
        _line(at(2, 1, 30, 985), f"{_REAL_BLOBS} Captured session 1.", thread="139753258720056"),
        _line(
            at(2, 1, 33, 26),
            f"{_REAL_BLOBS} Database backup completed: 0",
            thread="139753258720056",
        ),
        _line(at(2, 1, 33, 26), "Butler: backed up your database", thread="139753258720056"),
        _line(
            at(2, 3, 58, 135),
            "Activity: registered new sub-activity 06fbe8bf-b53f-445d-aef9-737246c0aa9c - "
            '"BackupDatabase" parent: f2987174-193f-4940-9456-c8e3eb93094d overall progress: '
            "0.0% (0/1)",
            thread="139753258720056",
        ),
        _line(
            at(2, 21, 44, 461),
            "Butler: Starting delayed task RefreshPeriodicMetadata.",
            thread="139753260829496",
        ),
    ]
    return lines


def test_the_real_plex_wording_reads_as_one_successful_run_per_night() -> None:
    assert plex_backup_logs.PATTERNS_VERIFIED is True
    scan = backup_runs_from_logs(
        _zip({"Plex Media Server.log": _log(*_real_run(6), *_real_run(9))})
    )
    assert [run.outcome for run in scan.runs] == ["succeeded", "succeeded"]
    newest = scan.runs[-1]
    assert newest.start_line_seen is True
    assert newest.started_at == datetime(2026, 11, 9, 2, 0, 44, 462_000)
    assert newest.finished_at == datetime(2026, 11, 9, 2, 1, 33, 26_000)
    # 25 library lines, 6 blobs lines and the "BackupDatabase" sub-activity line.
    assert newest.lines == 32
    document = _status(
        _zip({"Plex Media Server.log": _log(*_real_run(9))}), now=datetime(2026, 11, 9, 10, 0)
    )
    assert document["status"] == "ok"
    assert document["patterns_verified"] is True


def test_a_non_zero_result_code_fails_the_copy() -> None:
    scan = backup_runs_from_logs(
        _zip({"Plex Media Server.log": _log(*_real_run(9, library_code=11))})
    )
    assert [run.outcome for run in scan.runs] == ["failed"]
    assert any("completed: 11" in item.text for item in scan.runs[0].evidence)
    document = _status(
        _zip({"Plex Media Server.log": _log(*_real_run(9, library_code=11))}),
        now=datetime(2026, 11, 9, 10, 0),
    )
    assert document["status"] == "failing"
