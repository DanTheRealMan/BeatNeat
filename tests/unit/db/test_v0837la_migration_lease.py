"""0.8.37 (part LA): a schema upgrade never runs under another live writer.

Migrations (``create_database``) used to run before the writer lease was checked, so a newer
desktop or terminal opening the database of an older automation server that was still running
upgraded the schema under that server. Now a due upgrade is refused while another live process
holds the writer lease: the start stops, names that process, and changes nothing. Temporary
databases only; the "older server" is a lease row.
"""

from __future__ import annotations

import os
import socket
import sys
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text
from tests.unit.test_v0775_desktop_writer_lease import (  # noqa: F401
    _Harness,
    _insert_lease,
    harness,
)

from beatneat.cli import main as cli_main
from beatneat.config import AppPaths
from beatneat.db import sqlite_library
from beatneat.db.engine import create_database
from beatneat.db.writer_lease import (
    MigrationRefusedError,
    live_other_holder,
)
from beatneat.ui import app as app_module

OLDER_REVISION = "0095_duplicate_swap_proposals"
ELSEWHERE = "another-computer:4242:remote00"


def _older_database(path: Path, *, holder: str | None, process_id: int = 4242, age: int = 5) -> str:
    """A current-schema database stamped with an older revision, with a lease row."""

    engine = create_database(path)
    try:
        if holder is not None:
            _insert_lease(
                engine,
                holder=holder,
                process_id=process_id,
                heartbeat=datetime.now(UTC) - timedelta(seconds=age),
            )
        with engine.begin() as connection:
            head = str(connection.execute(text("SELECT version_num FROM alembic_version")).scalar())
            connection.execute(
                text("UPDATE alembic_version SET version_num = :v"), {"v": OLDER_REVISION}
            )
    finally:
        engine.dispose()
    return head


def _stored_revision(path: Path) -> str:
    connection = sqlite_library.connect(path)
    try:
        return str(connection.execute("SELECT version_num FROM alembic_version").fetchone()[0])
    finally:
        connection.close()


def test_an_upgrade_under_a_live_writer_elsewhere_is_refused_and_changes_nothing(
    tmp_path: Path,
) -> None:
    database = tmp_path / "inventory.sqlite3"
    head = _older_database(database, holder=ELSEWHERE)

    with pytest.raises(MigrationRefusedError) as refused:
        create_database(database)

    error = refused.value
    assert error.holder.holder == ELSEWHERE
    assert error.holder.process_id == 4242
    assert error.stored == OLDER_REVISION
    assert error.head == head
    assert "process 4242" in str(error) and "Nothing was changed" in str(error)
    assert _stored_revision(database) == OLDER_REVISION


def test_a_live_writer_on_this_computer_refuses_the_upgrade(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    # The test runner's parent process is alive on this computer and is not this process.
    parent = os.getppid()
    _older_database(database, holder=f"{socket.gethostname()}:{parent}:server00", process_id=parent)

    with pytest.raises(MigrationRefusedError):
        create_database(database)


def test_a_stale_gone_or_own_lease_never_refuses() -> None:
    # live_other_holder decides; a stale lease, a gone local process and this process's own
    # lease are no other live writer (an upgrade then runs as before).
    assert live_other_holder(Path("missing.sqlite3")) is None


@pytest.mark.parametrize(
    ("holder", "process_id", "age"),
    [
        (ELSEWHERE, 4242, 300),  # stale: no heartbeat for five minutes
        (f"{socket.gethostname()}:{os.getpid()}:self0000", os.getpid(), 5),  # this process
    ],
    ids=["stale", "own"],
)
def test_no_other_live_writer(tmp_path: Path, holder: str, process_id: int, age: int) -> None:
    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    try:
        _insert_lease(
            engine,
            holder=holder,
            process_id=process_id,
            heartbeat=datetime.now(UTC) - timedelta(seconds=age),
        )
    finally:
        engine.dispose()
    assert live_other_holder(database) is None


def test_the_desktop_stops_and_names_the_older_process(
    harness: _Harness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _older_database(harness.database, holder=ELSEWHERE)
    shown: list[tuple[str, str]] = []
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(
        QMessageBox,
        "critical",
        staticmethod(lambda _parent, title, text: shown.append((title, text))),
    )
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)

    assert app_module.launch_app() == 1

    assert harness.windows == []  # no window, no recovery
    assert harness.recovery_calls() == []
    ((title, message),) = shown
    assert title == app_module.MIGRATION_REFUSED_TITLE
    assert ELSEWHERE in message
    assert _stored_revision(harness.database) == OLDER_REVISION


def test_the_terminal_refuses_with_the_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    paths = AppPaths.from_base(tmp_path / "application")
    paths.data_dir.mkdir(parents=True, exist_ok=True)
    _older_database(paths.database_path, holder=ELSEWHERE)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))

    code = cli_main(["automation", "status"])

    assert code == 2
    error = capsys.readouterr().err
    assert "automation status:" in error and ELSEWHERE in error
    assert "Apply database updates" in error
    assert _stored_revision(paths.database_path) == OLDER_REVISION
