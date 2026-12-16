import os
import socket
from pathlib import Path
from types import SimpleNamespace

import pytest

from beatneat.application import data_cutover_copy
from beatneat.application.data_cutover_copy import (
    CutoverCancelled,
    ancillary_files,
    copy_ancillary,
    copy_database,
    inspect_snapshot,
    preflight,
    reserve_source,
)
from beatneat.application.data_cutover_state import CutoverBlocked
from beatneat.db import sqlite_library


def test_snapshot_keeps_committed_wal_and_checks_counts(tmp_path: Path) -> None:
    source, target = tmp_path / "source.sqlite3", tmp_path / "stage.sqlite3"
    writer = sqlite_library.connect(source)
    writer.executescript(
        """
        PRAGMA journal_mode=WAL;
        CREATE TABLE alembic_version(version_num);
        INSERT INTO alembic_version VALUES ('fixture_head');
        CREATE TABLE mutation_journal (id INTEGER PRIMARY KEY);
        INSERT INTO mutation_journal VALUES (1), (2);
        """
    )
    writer.commit()
    events = []
    try:
        with reserve_source(source) as original:
            proof = copy_database(
                source,
                target,
                original,
                progress=lambda phase, done, total: events.append((phase, done, total)),
            )
    finally:
        writer.close()
    assert proof.revision == "fixture_head"
    assert proof.journal_counts == {"mutation_journal": 2}
    assert proof.sha256 is not None
    assert inspect_snapshot(target) == proof
    assert events[0][0] == "copying"
    assert max(done for phase, done, _ in events if phase == "copying") > 0


def test_copy_refuses_an_existing_target_and_keeps_it(tmp_path: Path) -> None:
    source, target = tmp_path / "source.sqlite3", tmp_path / "target.sqlite3"
    with sqlite_library.connect(source) as connection:
        connection.executescript(
            "CREATE TABLE alembic_version(version_num);"
            "INSERT INTO alembic_version VALUES ('fixture_head');"
        )
    connection.close()
    target.write_bytes(b"another copy")
    with reserve_source(source) as original, pytest.raises(CutoverBlocked, match="already exists"):
        copy_database(source, target, original)
    assert target.read_bytes() == b"another copy"


def test_copy_can_cancel_before_writing_any_pages(tmp_path: Path) -> None:
    source, target = tmp_path / "source.sqlite3", tmp_path / "stage.sqlite3"
    with sqlite_library.connect(source) as connection:
        connection.executescript(
            "CREATE TABLE alembic_version(version_num);"
            "INSERT INTO alembic_version VALUES ('fixture_head');"
        )
    connection.close()
    with reserve_source(source) as original, pytest.raises(CutoverCancelled):
        copy_database(source, target, original, cancelled=lambda: True)
    assert not target.exists()
    assert source.exists()


def test_a_live_helper_stops_snapshot_admission(tmp_path: Path) -> None:
    source = tmp_path / "source.sqlite3"
    connection = sqlite_library.connect(source)
    try:
        with connection:
            connection.execute(
                "CREATE TABLE writer_leases(id, holder, kind, process_id, heartbeat_at)"
            )
            connection.execute(
                "INSERT INTO writer_leases VALUES (1, ?, 'automation MCP server', ?, 'old')",
                (f"{socket.gethostname()}:{os.getpid()}:fixture", os.getpid()),
            )
    finally:
        connection.close()

    with (
        pytest.raises(CutoverBlocked, match="automation MCP server still holds"),
        reserve_source(source),
    ):
        pytest.fail("A live helper admitted the copy.")


def test_space_report_precedes_copying(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(data_cutover_copy.shutil, "disk_usage", lambda _: SimpleNamespace(free=10))
    reports = []
    with pytest.raises(CutoverBlocked, match="10 bytes are available"):
        preflight(tmp_path, 100, 20, lambda *event: reports.append(event))
    assert reports == [("space", 64 * 1024 * 1024 + 120, 10)]
    assert list(tmp_path.iterdir()) == []


def test_sqlite_io_error_reports_last_confirmed_copy_position(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, target = tmp_path / "source.sqlite3", tmp_path / "stage.sqlite3"
    source.write_bytes(b"fixture")

    def failed_backup(_source, _target, *, progress, cancelled) -> None:
        progress("copying", 4096, 8192)
        raise sqlite_library.error_types()[0]("injected disk error")

    monkeypatch.setattr(data_cutover_copy, "_sqlite_backup", failed_backup)
    original = data_cutover_copy.SnapshotProof("fixture_head", {}, 8192)
    with pytest.raises(CutoverBlocked, match=r"source.sqlite3.*4,096 bytes"):
        copy_database(source, target, original)
    assert source.read_bytes() == b"fixture"
    assert not target.exists()


def test_copies_durable_files_and_never_streams_runtime_files(tmp_path: Path) -> None:
    source, stage = tmp_path / "source", tmp_path / "stage"
    source.mkdir()
    stage.mkdir()
    (source / "list-layouts.json").write_text("{}", encoding="utf-8")
    (source / "automation-api-token.txt").write_bytes(b"not-used-by-the-test")
    files = ancillary_files(source)
    assert [item.relative.as_posix() for item in files] == ["list-layouts.json"]
    assert set(copy_ancillary(source, stage, files, cancelled=None)) == {"list-layouts.json"}
    assert (stage / "list-layouts.json").read_text(encoding="utf-8") == "{}"
    assert list(stage.iterdir()) == [stage / "list-layouts.json"]
