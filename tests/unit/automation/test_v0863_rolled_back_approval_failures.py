"""0.8.63: a failure of the whole run stops a give-back; what was given back keeps its run id.

A failure of one file (``test_v0863_rolled_back_approval_guards``) leaves out that file. One that
would meet every file (the write lease lost, a busy or failing database) ends the run at once: the
rest is left out with the same reason, untried. With nothing given back the error is raised as it
would be anywhere else (HTTP 503 with its retry, a non-zero exit code); with something given back
the result is partial and names its run. Synthetic files only.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.exc import DatabaseError, IntegrityError, OperationalError
from sqlalchemy.orm import Session
from tests.unit.automation.sqlite_lock_support import LockHolder, child_environment
from tests.unit.automation.test_v0863_rolled_back_approval_guards import (
    _execute,
    _given,
    _journal_events,
    _rows,
    _stranded,
    _undo_takes_back,
)
from tests.unit.automation.test_v0863_rolled_back_approvals import (
    EXECUTE,
    PREVIEW,
    UNDO,
    _approved_paths,
)

import beatneat.automation.rolled_back_approval_operations as operations
from beatneat.automation.rolled_back_approval_operations import LEFT_OUT_REASONS
from beatneat.automation.service import AutomationService
from beatneat.db import sqlite_library
from beatneat.db.plex_repair_journal import RepairJournal
from beatneat.db.writer_lease import WriterLease, WriterLeaseUnavailableError

LOGGER = operations.__name__
FULL = OperationalError("INSERT", {}, sqlite3.OperationalError("database or disk is full"))
MALFORMED = DatabaseError("SELECT", {}, sqlite3.DatabaseError("database disk image is malformed"))


def _steal(service: AutomationService, lease: WriterLease) -> None:
    """Another process took the lease, and this one's heartbeat noticed."""

    with closing(
        sqlite_library.connect(str(service.engine.url.database), isolation_level=None, timeout=5)
    ) as other:
        other.execute(
            "UPDATE writer_leases SET holder = 'other-pc:4:abcd', kind = 'desktop', "
            "process_id = 4, heartbeat_at = ?",
            (lease._now().isoformat(),),
        )
    lease.held = False


def _fails_at(monkeypatch: pytest.MonkeyPatch, position: int, error: Exception) -> list[str]:
    """The database fails inside the give-back of file ``position``; the files that were tried."""

    real, tried = operations.restore_approval, []

    def restore(session: Session, facts: Any) -> Any:
        tried.append(str(facts.path))
        if len(tried) == position + 1:
            raise error
        return real(session, facts)

    monkeypatch.setattr(operations, "restore_approval", restore)
    return tried


def _traces(caplog: pytest.LogCaptureFixture) -> list[str]:
    """What was logged with its traceback: each record's error, by type."""

    return [
        record.exc_info[0].__name__
        for record in caplog.records
        if record.name == LOGGER and record.exc_info and record.exc_info[0] is not None
    ]


# ---- the write lease -----------------------------------------------------------------------------


@pytest.mark.allow_loopback
def test_a_lease_lost_after_admission_is_a_503_over_http(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi.testclient import TestClient

    from beatneat.automation.api import create_api_app

    service, selections = _stranded(tmp_path, "http", monkeypatch, count=4)
    paths = [item["path"] for item in selections[:3]]
    with closing(service):
        preview = service.invoke(PREVIEW, {})
        before = [_rows(service, path) for path in paths]
        lease = WriterLease(service.engine, kind="automation server")
        assert lease.start()
        real = operations.RolledBackApprovalOperations._classify

        def classify(self: Any, **arguments: Any) -> Any:
            found = real(self, **arguments)
            _steal(service, lease)
            return found

        monkeypatch.setattr(operations.RolledBackApprovalOperations, "_classify", classify)
        app = create_api_app(service, api_token="t" * 20)
        with TestClient(app, raise_server_exceptions=False) as client:
            answer = client.post(
                "/v1/review/rolled-back-approvals/execute",
                json={"confirmation_id": preview["confirmation_id"]},
                headers={"Authorization": "Bearer " + "t" * 20},
            )
        assert answer.status_code == 503 and int(answer.headers["Retry-After"]) > 0
        assert answer.json()["detail"]["error"] == "writer_lease_unavailable"
        lease.stop()
        assert [_rows(service, path) for path in paths] == before
        assert _journal_events(service) == 0


def test_a_lease_lost_at_the_second_file_stops_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    service, selections = _stranded(tmp_path, "lease", monkeypatch, count=5)
    first, *rest = (item["path"] for item in selections[:4])
    with closing(service):
        preview = service.invoke(PREVIEW, {})
        lease = WriterLease(service.engine, kind="automation server")
        assert lease.start()
        reported: list[int] = []

        def progress(done: int, total: int, _message: str) -> None:
            if done < total:
                reported.append(done)
            if done == 1:
                _steal(service, lease)

        started = time.monotonic()
        with caplog.at_level(logging.INFO, LOGGER):
            result = _execute(service, preview, progress=progress)
        assert time.monotonic() - started < 10
        # The test goes on through this engine, as another program (0.9.11).
        lease.stop(for_good=False)
        assert _given(result) == [first] and result["status"] == "partial"
        assert [(item["path"], item["reason"]) for item in result["left_out"]] == [
            (path, "writer_unavailable") for path in rest
        ]
        assert {item["reason_text"] for item in result["left_out"]} == {
            LEFT_OUT_REASONS["writer_unavailable"]
        }
        assert reported == [0, 1]  # no file after it is tried
        assert _traces(caplog) == ["WriterLeaseUnavailableError"]
        _undo_takes_back(service, result, [first])


def test_a_lease_lost_at_the_first_file_is_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _selections = _stranded(tmp_path, "lease-first", monkeypatch, count=4)
    with closing(service):
        preview = service.invoke(PREVIEW, {})
        lease = WriterLease(service.engine, kind="automation server")
        assert lease.start()
        _steal(service, lease)
        with pytest.raises(WriterLeaseUnavailableError):
            _execute(service, preview)
        lease.stop()
        assert _journal_events(service) == 0


# ---- a failing database --------------------------------------------------------------------------


@pytest.mark.parametrize("error", [FULL, MALFORMED], ids=["disk_full", "malformed"])
def test_a_database_error_at_the_first_file_is_raised(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: Exception,
) -> None:
    service, selections = _stranded(tmp_path, "db-first", monkeypatch, count=4)
    paths = [item["path"] for item in selections[:3]]
    with closing(service):
        preview = service.invoke(PREVIEW, {})
        before = [_rows(service, path) for path in paths]
        tried = _fails_at(monkeypatch, 0, error)
        with caplog.at_level(logging.INFO, LOGGER), pytest.raises(type(error)) as raised:
            service.invoke(EXECUTE, {"confirmation_id": preview["confirmation_id"]})
        assert raised.value is error and tried == paths[:1]
        assert _traces(caplog) == [type(error).__name__]
        assert [_rows(service, path) for path in paths] == before
        assert _journal_events(service) == 0


@pytest.mark.parametrize("error", [FULL, MALFORMED], ids=["disk_full", "malformed"])
def test_a_database_error_at_the_second_file_leaves_out_the_rest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: DatabaseError,
) -> None:
    service, selections = _stranded(tmp_path, "db-second", monkeypatch, count=5)
    first, *rest = (item["path"] for item in selections[:4])
    with closing(service):
        preview = service.invoke(PREVIEW, {})
        before = [_rows(service, path) for path in rest]
        with monkeypatch.context() as patch, caplog.at_level(logging.INFO, LOGGER):
            tried = _fails_at(patch, 1, error)
            result = _execute(service, preview)
        assert tried == [first, rest[0]] and _given(result) == [first]
        assert result["status"] == "partial"
        words = LEFT_OUT_REASONS["failed"].rstrip(".") + f": {error.orig}."
        assert [
            (item["path"], item["reason"], item["reason_text"]) for item in result["left_out"]
        ] == [(path, "failed", words) for path in rest]
        assert _traces(caplog) == [type(error).__name__]
        assert [_rows(service, path) for path in rest] == before
        _undo_takes_back(service, result, [first])


def test_a_record_the_database_refuses_is_one_file_s_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A constraint is about the one record: the next file is tried."""

    error = IntegrityError("UPDATE", {}, sqlite3.IntegrityError("CHECK constraint failed"))
    service, selections = _stranded(tmp_path, "constraint", monkeypatch, count=4)
    first, second, third = (item["path"] for item in selections[:3])
    with closing(service):
        preview = service.invoke(PREVIEW, {})
        with monkeypatch.context() as patch, caplog.at_level(logging.INFO, LOGGER):
            tried = _fails_at(patch, 1, error)
            result = _execute(service, preview)
        assert tried == [first, second, third] and _given(result) == [first, third]
        assert [item["reason"] for item in result["left_out"]] == ["failed"]
        assert _traces(caplog) == ["IntegrityError"]


@pytest.mark.parametrize("position", [0, 1])
def test_the_command_line_exits_with_an_error_when_nothing_was_given_back(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    position: int,
) -> None:
    from beatneat import cli

    service, _selections = _stranded(tmp_path, "cli", monkeypatch, count=4)
    with closing(service):
        preview = service.invoke(PREVIEW, {})
        error = WriterLeaseUnavailableError("Another BeatNeat process writes.")
        with monkeypatch.context() as patch:
            _fails_at(patch, position, error)
            patch.setattr(AutomationService, "open", lambda **_arguments: service)
            patch.setattr(service, "close", lambda: None)
            code = cli.main(
                [
                    "automation",
                    "call",
                    EXECUTE,
                    "--input",
                    json.dumps({"confirmation_id": preview["confirmation_id"]}),
                ]
            )
        out = capsys.readouterr()
        if position:
            document = json.loads(out.out)
            assert code == 0 and document["status"] == "partial" and document["undo"]
        else:
            assert code != 0 and "Another BeatNeat process writes." in out.err


# ---- a defect ------------------------------------------------------------------------------------


def test_a_code_defect_is_logged_with_its_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    service, selections = _stranded(tmp_path, "defect", monkeypatch, count=3)
    paths = [item["path"] for item in selections[:2]]
    with closing(service):
        preview = service.invoke(PREVIEW, {})
        before = [_rows(service, path) for path in paths]
        with monkeypatch.context() as patch, caplog.at_level(logging.INFO, LOGGER):
            patch.setattr(operations, "restore_approval", lambda _s, _f: {}["missing_key"])
            result = _execute(service, preview)
        assert _traces(caplog) == ["KeyError", "KeyError"]
        assert all("missing_key" in (r.exc_text or "") or r.exc_info for r in caplog.records[1:])
        assert (result["status"], result["restored"], result["undo"]) == ("left_out", [], None)
        assert len(result["run_id"]) == 32
        for item in result["left_out"]:
            assert item["reason"] == "failed"
            assert item["reason_text"].endswith(
                "KeyError: 'missing_key' (the log has the details)."
            )
        with pytest.raises(ValueError, match="nothing to undo"):
            service.invoke(UNDO, {"run_id": result["run_id"]})
        assert [_rows(service, path) for path in paths] == before


# ---- a busy database -----------------------------------------------------------------------------


def test_a_locked_database_is_waited_for_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Another process holds the write lock for the whole run of six files."""

    monkeypatch.setattr("beatneat.db.engine._SQLITE_BUSY_TIMEOUT_MILLISECONDS", 2_000)
    service, _selections = _stranded(tmp_path, "busy", monkeypatch, count=7)
    with closing(service), LockHolder(service.engine.url.database) as other:
        preview = service.invoke(PREVIEW, {})
        assert len(preview["items"]) == 6
        other.take()
        started = time.monotonic()
        with caplog.at_level(logging.INFO, LOGGER), pytest.raises(OperationalError, match="locked"):
            _execute(service, preview)
        assert 1.8 < time.monotonic() - started < 8  # once per file would be 12 s
        other.release()
        assert _traces(caplog) == ["OperationalError"] and _journal_events(service) == 0
        # The connection's own patience is as it was.
        with service.session_factory() as session:
            assert session.connection().exec_driver_sql("PRAGMA busy_timeout").scalar_one() == 2_000


def test_the_waits_of_one_run_share_one_bound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first file waits most of it and gets the lock; the second gets only what is left."""

    monkeypatch.setattr("beatneat.db.engine._SQLITE_BUSY_TIMEOUT_MILLISECONDS", 8_000)
    service, selections = _stranded(tmp_path, "bound", monkeypatch, count=5)
    first, *rest = (item["path"] for item in selections[:4])
    with closing(service), LockHolder(service.engine.url.database) as other:
        preview = service.invoke(PREVIEW, {})
        reported: list[float] = []

        def progress(done: int, _total: int, _message: str) -> None:
            reported.append(time.monotonic())
            if done == 0:
                other.take(5)
            elif done == 1:
                other.take()

        result = _execute(service, preview, progress=progress)
        other.release()
        assert reported[1] - reported[0] > 4.5  # it waited, and got the lock
        assert 1 < reported[-1] - reported[1] < 6  # 3 s are left; a wait of its own would be 8 s
        assert _given(result) == [first] and result["status"] == "partial"
        assert [(item["path"], item["reason"]) for item in result["left_out"]] == [
            (path, "database_busy") for path in rest
        ]
        _undo_takes_back(service, result, [first])


# ---- Ctrl+C --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "scenario",
    ["waiting", "in_a_file[1]", "in_a_file[2]", "between_two_files"],
)
def test_ctrl_c_is_a_clean_stop(tmp_path: Path, scenario: str) -> None:
    """Every Ctrl+C on the command line only stops the rest (``ctrl_c_scenarios_v0863``), each
    scenario in a child process: one that came through would end this test's worker."""

    file = Path(__file__).with_name("ctrl_c_scenarios_v0863.py")
    child = subprocess.run(
        [
            *(sys.executable, "-m", "pytest", "-q", "-p", "no:xdist", "-p", "no:cacheprovider"),
            *("--basetemp", str(tmp_path / "child"), f"{file}::test_{scenario}"),
        ],
        cwd=Path(__file__).parents[3],
        env=child_environment(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    assert child.returncode == 0 and "1 passed" in child.stdout, child.stdout + child.stderr


def test_a_second_cancel_while_the_first_is_handled_keeps_the_run_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first one comes after the second file's commit, the next while the journal is asked
    whether it was committed: the run id still comes back, and Undo reaches both files."""

    service, selections = _stranded(tmp_path, "second-cancel", monkeypatch, count=5)
    first, second, *rest = (item["path"] for item in selections[:4])
    with closing(service):
        preview = service.invoke(PREVIEW, {})
        before = [_rows(service, path) for path in (first, second)]
        real, calls = RepairJournal.append_built, []

        def then_cancel(self: RepairJournal, *args: Any, **kwargs: Any) -> Any:
            written = real(self, *args, **kwargs)
            calls.append(written)
            if len(calls) == 2:
                raise KeyboardInterrupt
            return written

        def cancel(_self: RepairJournal, _entry: str) -> Any:
            raise KeyboardInterrupt

        with monkeypatch.context() as patch:
            patch.setattr(RepairJournal, "append_built", then_cancel)
            patch.setattr(RepairJournal, "entry", cancel)
            result = _execute(service, preview)
        assert _given(result) == [first] and result["status"] == "partial"
        assert [(item["path"], item["reason"]) for item in result["left_out"]] == [
            (second, "unclear"),
            *((path, "cancelled") for path in rest),
        ]
        undone = service.invoke(UNDO, result["undo"]["arguments"])
        assert (undone["undone_count"], undone["left_count"]) == (2, 0)
        assert [_rows(service, path) for path in (first, second)] == before


# ---- the journal cannot be read ------------------------------------------------------------------


def _unreadable(_self: RepairJournal, _entry: str) -> Any:
    raise OperationalError("SELECT", {}, sqlite3.OperationalError("disk I/O error"))


@pytest.mark.parametrize(
    "error",
    [RuntimeError("boom"), OSError("gone"), KeyboardInterrupt(), FULL],
    ids=["defect", "file", "cancel", "database"],
)
def test_an_outcome_the_journal_cannot_tell_keeps_the_run_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: BaseException
) -> None:
    service, selections = _stranded(tmp_path, "unclear", monkeypatch, count=2)
    path = selections[0]["path"]
    with closing(service):
        preview = service.invoke(PREVIEW, {})
        before = _rows(service, path)
        real = RepairJournal.append_built

        def then_fail(self: RepairJournal, *args: Any, **kwargs: Any) -> Any:
            real(self, *args, **kwargs)
            raise error

        with monkeypatch.context() as patch:
            patch.setattr(RepairJournal, "append_built", then_fail)
            patch.setattr(RepairJournal, "entry", _unreadable)
            result = _execute(service, preview)
        assert (result["status"], result["restored"]) == ("partial", [])
        assert [item["reason"] for item in result["left_out"]] == ["unclear"]
        assert result["left_out"][0]["reason_text"] == LEFT_OUT_REASONS["unclear"]
        assert "Undo" in result["message"] and path in _approved_paths(service)
        _undo_takes_back(service, result, [path])
        assert _rows(service, path) == before


@pytest.mark.parametrize(
    "fail", [lambda _s, _f: {}["missing_key"], None], ids=["defect", "database"]
)
def test_an_error_before_the_commit_needs_no_journal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail: Callable[..., Any] | None
) -> None:
    """Nothing was committed, so nothing is unclear, also when the journal cannot be read."""

    service, _selections = _stranded(tmp_path, "clear", monkeypatch)
    with closing(service):
        preview = service.invoke(PREVIEW, {})
        with monkeypatch.context() as patch:
            patch.setattr(RepairJournal, "entry", _unreadable)
            if fail is None:
                _fails_at(patch, 0, MALFORMED)
                with pytest.raises(DatabaseError):
                    _execute(service, preview)
            else:
                patch.setattr(operations, "restore_approval", fail)
                result = _execute(service, preview)
                assert (result["status"], result["undo"]) == ("left_out", None)
        assert _journal_events(service) == 0
