"""0.7.83: database validation, backup, compaction and restore on network (UNC) paths.

Example: ``maintenance.database.compact`` to a folder on a mapped drive (``M:``) wrote a
sound copy, then refused it and deleted it: ``Path.resolve()`` turned ``M:\\...`` into
``\\\\nas\\Media\\...`` and ``as_uri()`` made the server the URI's authority, which
SQLite rejects. These tests need no share: the URI shapes are checked as text on every platform,
a mapped drive's resolution is faked, and the real UNC round trips use this computer's own
administrative share when Windows offers one (skipped otherwise).
"""

from __future__ import annotations

import errno
import os
from contextlib import closing
from pathlib import Path

import pytest

import beatneat.application.database_maintenance as maintenance
from beatneat.application.database_maintenance import (
    DatabaseMaintenanceError,
    DatabaseMaintenanceService,
    publish_new_file,
)
from beatneat.application.database_retention import (
    DatabaseRetentionError,
    DatabaseRetentionService,
)
from beatneat.application.diagnostics import (
    inspect_application_database,
    live_database_quick_check,
    read_schema_revision,
)
from beatneat.db import sqlite_library
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.sqlite_uri import sqlite_file_uri
from beatneat.db.writer_lease import live_holder

BACKSLASH = "\\"


def _win(*parts: str) -> str:
    return BACKSLASH.join(parts)


# ---- the URI shapes (text only: every platform) ---------------------------------------------


def test_a_unc_path_keeps_the_server_in_the_path_with_an_empty_authority() -> None:
    unc = BACKSLASH * 2 + _win("nas", "Media", "MP3 Cleaner", "compact.sqlite3")

    uri = sqlite_file_uri(unc, windows=True, mode="ro")

    assert uri == "file:////nas/Media/MP3%20Cleaner/compact.sqlite3?mode=ro"
    # Not Path.as_uri()'s "file://nas/...", whose authority SQLite refuses.
    assert not uri.startswith("file://nas")


def test_a_drive_path_and_an_extended_length_path_give_the_drive_uri() -> None:
    drive = _win("M:", "Music", "copies", "inventory.sqlite3")
    extended_drive = BACKSLASH * 2 + "?" + BACKSLASH + drive
    extended_unc = BACKSLASH * 2 + _win("?", "UNC", "nas", "share", "db.sqlite3")

    assert sqlite_file_uri(drive, windows=True) == "file:///M:/Music/copies/inventory.sqlite3"
    assert sqlite_file_uri(drive.replace(BACKSLASH, "/"), windows=True) == (
        "file:///M:/Music/copies/inventory.sqlite3"
    )
    assert sqlite_file_uri(extended_drive, windows=True) == (
        "file:///M:/Music/copies/inventory.sqlite3"
    )
    assert sqlite_file_uri(extended_unc, windows=True, mode="ro", immutable="1") == (
        "file:////nas/share/db.sqlite3?mode=ro&immutable=1"
    )


def test_uri_delimiters_in_a_folder_name_are_encoded() -> None:
    drive = _win("C:", "a #b", "50% ?x", "inventory.sqlite3")
    posix = "/srv/a #b/50% ?x/inventory.sqlite3"

    assert sqlite_file_uri(drive, windows=True, mode="ro") == (
        "file:///C:/a%20%23b/50%25%20%3Fx/inventory.sqlite3?mode=ro"
    )
    assert sqlite_file_uri(posix, windows=False) == (
        "file:///srv/a%20%23b/50%25%20%3Fx/inventory.sqlite3"
    )


def test_paths_sqlite_cannot_name_are_refused() -> None:
    with pytest.raises(ValueError, match="server and a share"):
        sqlite_file_uri(BACKSLASH * 2 + "server", windows=True)
    with pytest.raises(ValueError, match="drive or network"):
        sqlite_file_uri(BACKSLASH * 2 + _win(".", "pipe", "x"), windows=True)
    if os.name != "nt":
        with pytest.raises(ValueError, match="absolute"):
            sqlite_file_uri(_win("relative", "x.sqlite3"), windows=True)


# ---- local round trips (every platform) -----------------------------------------------------


def test_a_folder_name_with_uri_delimiters_opens(tmp_path: Path) -> None:
    folder = tmp_path / "a #b" / "50% x"
    folder.mkdir(parents=True)
    database = folder / "inventory.sqlite3"
    create_database(database).dispose()

    assert inspect_application_database(database).status == "ok"
    assert read_schema_revision(database)[0] == "ready"
    assert live_database_quick_check(database) == "ok"
    with closing(
        sqlite_library.connect(sqlite_file_uri(database, mode="ro"), uri=True)
    ) as connection:
        assert connection.execute("SELECT count(*) FROM alembic_version").fetchone() == (1,)


def test_validation_never_follows_a_mapped_drive_to_its_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A fake mapped drive: ``resolve()`` answers with the share's UNC path, as Windows does
    for ``M:``. Validation keeps the drive path, so it never asks the (absent) server."""

    database = tmp_path / "copies" / "compact.sqlite3"
    database.parent.mkdir()
    create_database(database).dispose()
    real_resolve = Path.resolve
    asked: list[Path] = []

    def mapped_resolve(self: Path, strict: bool = False) -> Path:
        if self.is_relative_to(tmp_path):
            # The share's UNC path would be returned here; a test must never reach a real
            # server, so asking is the failure.
            asked.append(self)
            raise AssertionError(f"resolve() maps {self} to a server")
        return real_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", mapped_resolve)

    assert inspect_application_database(database).status == "ok"
    assert read_schema_revision(database)[0] == "ready"
    assert live_database_quick_check(database) == "ok"
    assert asked == []


def test_a_copy_publishes_without_hard_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An SMB share without hard links: ``os.link`` fails, the copy is still published and
    never replaces a file that appeared under its name."""

    def no_links(_source: object, _target: object) -> None:
        raise OSError(errno.EPERM, "hard links are not supported here")

    monkeypatch.setattr(os, "link", no_links)
    temporary = tmp_path / ".copy.tmp"
    temporary.write_bytes(b"new copy")
    target = tmp_path / "copy.sqlite3"

    publish_new_file(temporary, target)

    assert target.read_bytes() == b"new copy"
    assert not temporary.exists()

    temporary.write_bytes(b"second copy")
    with pytest.raises(FileExistsError):
        publish_new_file(temporary, target)
    assert target.read_bytes() == b"new copy"
    assert temporary.read_bytes() == b"second copy"


def test_backup_and_compaction_work_without_hard_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    database = data_dir / "inventory.sqlite3"
    engine = create_database(database)

    def no_links(_source: object, _target: object) -> None:
        raise OSError(errno.ENOTSUP, "operation not supported")

    monkeypatch.setattr(os, "link", no_links)
    try:
        backup = DatabaseMaintenanceService(database, data_dir).create_backup(
            tmp_path / "backup.sqlite3"
        )
        assert inspect_application_database(backup.path).status == "ok"
        retention = DatabaseRetentionService(
            create_session_factory(engine), database_path=database, data_dir=data_dir
        )
        receipt = retention.compact(tmp_path / "compact.sqlite3")
        assert receipt.path.is_file()
        assert receipt.created_folders == ()
        with pytest.raises(DatabaseRetentionError, match="already exists"):
            retention.compact(tmp_path / "compact.sqlite3")
    finally:
        engine.dispose()
    leftovers = [path.name for path in tmp_path.iterdir() if path.name.endswith(".tmp")]
    assert leftovers == []


def test_compaction_creates_a_missing_folder_and_removes_it_after_a_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    database = data_dir / "inventory.sqlite3"
    engine = create_database(database)
    retention = DatabaseRetentionService(
        create_session_factory(engine), database_path=database, data_dir=data_dir
    )
    try:
        target = tmp_path / "new" / "deeper" / "compact.sqlite3"
        receipt = retention.compact(target)
        assert target.is_file()
        assert receipt.created_folders == (tmp_path / "new", tmp_path / "new" / "deeper")

        def refuse(_path: Path) -> object:
            raise DatabaseMaintenanceError("The selected database failed validation.")

        monkeypatch.setattr(maintenance, "_validate_database", refuse)
        failed = tmp_path / "other" / "folder" / "compact.sqlite3"
        with pytest.raises(DatabaseRetentionError, match="integrity or schema"):
            retention.compact(failed)
        assert not (tmp_path / "other").exists()

        blocked = tmp_path / "a-file"
        blocked.write_text("in the way", encoding="utf-8")
        with pytest.raises(DatabaseRetentionError, match="cannot be created"):
            retention.compact(blocked / "compact.sqlite3")
    finally:
        engine.dispose()


# ---- real UNC paths (Windows with its administrative share) --------------------------------


def _admin_share_path(path: Path) -> Path | None:
    """``path`` through ``\\\\localhost\\C$``, or ``None`` when the share is not available."""

    if os.name != "nt":
        return None
    absolute = Path(os.path.abspath(path))
    drive = absolute.drive
    if len(drive) != 2 or drive[1] != ":":
        return None
    unc = Path(BACKSLASH * 2 + "localhost" + BACKSLASH + drive[0] + "$" + str(absolute)[2:])
    try:
        return unc if unc.exists() else None
    except OSError:
        return None


def test_a_database_on_a_unc_path_validates_backs_up_compacts_and_restores(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    database = data_dir / "inventory.sqlite3"
    engine = create_database(database)
    share_folder = tmp_path / "share"
    share_folder.mkdir()
    unc_folder = _admin_share_path(share_folder)
    if unc_folder is None:
        engine.dispose()
        pytest.skip("this computer offers no \\\\localhost\\C$ administrative share")
    try:
        assert str(unc_folder).startswith(BACKSLASH * 2)
        service = DatabaseMaintenanceService(database, data_dir)
        backup = service.create_backup(unc_folder / "backup.sqlite3")
        assert inspect_application_database(unc_folder / "backup.sqlite3").status == "ok"
        assert read_schema_revision(unc_folder / "backup.sqlite3")[0] == "ready"
        assert live_database_quick_check(unc_folder / "backup.sqlite3") == "ok"
        retention = DatabaseRetentionService(
            create_session_factory(engine), database_path=database, data_dir=data_dir
        )
        receipt = retention.compact(unc_folder / "new folder" / "compact.sqlite3")
        assert (share_folder / "new folder" / "compact.sqlite3").is_file()
        assert receipt.schema_revision == backup.schema_revision
        pending = service.schedule_restore(unc_folder / "new folder" / "compact.sqlite3")
        assert pending.sha256 == receipt.sha256
        assert service.cancel_pending_restore() is True
    finally:
        engine.dispose()


def test_a_mapped_drive_resolving_to_unc_still_validates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``resolve()`` of a mapped drive gives its UNC path; every reader that resolves (the
    restore's source, the lease probe) then opens the UNC path."""

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    database = data_dir / "inventory.sqlite3"
    create_database(database).dispose()
    if _admin_share_path(tmp_path) is None:
        pytest.skip("this computer offers no \\\\localhost\\C$ administrative share")
    source = tmp_path / "backup.sqlite3"
    DatabaseMaintenanceService(database, data_dir).create_backup(source)
    real_resolve = Path.resolve

    def mapped_resolve(self: Path, strict: bool = False) -> Path:
        resolved = real_resolve(self, strict=strict)
        if resolved.is_relative_to(real_resolve(tmp_path)):
            unc = _admin_share_path(resolved.parent)
            assert unc is not None
            return unc / resolved.name
        return resolved

    monkeypatch.setattr(Path, "resolve", mapped_resolve)
    service = DatabaseMaintenanceService(database, data_dir)
    pending = service.schedule_restore(source)
    assert pending.schema_revision == read_schema_revision(database)[1]
    assert service.cancel_pending_restore() is True
    assert live_holder(database) is None
