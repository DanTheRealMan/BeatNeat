"""Offer a rollback backup before a native upgrade can start a schema migration."""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from contextlib import closing
from functools import cache
from pathlib import Path
from uuid import uuid4

from beatneat.installer.native_receipt import NativeReceipt
from beatneat.platform_paths import AppPaths, DataFolderStartupError


@cache
def packaged_revision() -> str:
    """Keep normal launches cheap. The installer tests compare this with Alembic."""
    return "0213_duplicate_entries"


def _prompt(destination: Path) -> str:
    from ctypes import windll

    answer = windll.user32.MessageBoxW(
        None,
        "BeatNeat needs to update your database. The previous program may need a backup "
        "to open it again.\n\nMake and verify a backup first?\n\n"
        f"{destination}\n\nYes makes the backup. With a large library that takes some minutes, and "
        "BeatNeat opens afterwards. No continues without one. Cancel closes BeatNeat.",
        "Before the database upgrade",
        0x23,  # Yes / No / Cancel
    )
    return {6: "backup", 7: "skip"}.get(answer, "cancel")


OPEN_DESKTOP = (
    "Open BeatNeat first. It offers a backup before upgrading your library. Then start the server."
)
_BUSY = frozenset({5, 6})  # SQLITE_BUSY and SQLITE_LOCKED


def _stored_revision(database: Path) -> str | None:
    """The library's schema, read at every start with Python's own SQLite in a few milliseconds.

    The bundled SQLite tests itself for about two seconds before its first use. The desktop does
    that while it loads, so a start without an upgrade must not wait for it here. ``None`` means
    that the file holds no readable schema: the normal start says what is wrong with it. A library
    that another program has locked is not let through, or it could be upgraded unasked.
    """

    import sqlite3

    from beatneat.db.sqlite_uri import sqlite_file_uri

    try:
        uri = sqlite_file_uri(database.absolute(), mode="ro")
        with closing(sqlite3.connect(uri, uri=True, timeout=5.0)) as connection:
            connection.execute("PRAGMA query_only = ON")
            rows = connection.execute("SELECT version_num FROM alembic_version").fetchall()
    except sqlite3.Error as exc:
        if (getattr(exc, "sqlite_errorcode", 0) or 0) & 0xFF in _BUSY:
            raise DataFolderStartupError(
                f"Another program is using the library at {database}. Close it, then open "
                "BeatNeat again."
            ) from exc
        return None
    except (OSError, ValueError):
        return None
    return rows[0][0] if len(rows) == 1 and isinstance(rows[0][0], str) else None


def _older(revision: str | None) -> bool:
    """An unknown revision belongs to a newer BeatNeat, which the normal start refuses."""
    if revision in (None, packaged_revision()):
        return False
    from beatneat.application.diagnostics import _SUPPORTED_SCHEMA_REVISIONS

    return revision in _SUPPORTED_SCHEMA_REVISIONS


def upgrade_waits() -> bool:
    """Whether the installed Windows program still has to ask before it upgrades the library."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return False
    database = AppPaths.from_platform().database_path
    return database.is_file() and _older(_stored_revision(database))


# Only a verified copy from this launch can be named in a later failure notice.
_launch_backup: tuple[Path, Path] | None = None


def launch_backup(database: Path) -> Path | None:
    if _launch_backup is None or _launch_backup[0] != database:
        return None
    return _launch_backup[1]


def prepare_backup(
    root: Path | None, paths: AppPaths, options: Sequence[str], *, ask: Callable[[Path], str]
) -> bool:
    global _launch_backup
    _launch_backup = None
    if options and (
        options[0] in {"doctor", "database-backup", "--native-uninstall-check"}
        or (tuple(options[:3]) == ("plugin", "sandbox", "remove") and "--uninstall" in options)
    ):
        return True
    if not paths.database_path.is_file():
        return True
    # Setup leaves this record only when it replaced MP3 Cleaner. Until 0.9.2 BeatNeat asked only
    # then, so an update from 0.9.0 to 0.9.1 upgraded the library without offering a backup.
    replaced = root is not None and (root / ".beatneat-previous.json").exists()
    if not replaced and not _older(_stored_revision(paths.database_path)):
        return True

    from beatneat.application.diagnostics import read_schema_revision

    status, revision = read_schema_revision(paths.database_path)
    if status != "ready":
        raise DataFolderStartupError(
            f"Could not check the database version at {paths.database_path}."
        )
    if revision == packaged_revision():
        return True
    if root is not None and replaced and NativeReceipt.read(root) is None:
        raise DataFolderStartupError("The native upgrade receipt disappeared. Reopen setup.")
    if options:
        raise DataFolderStartupError(OPEN_DESKTOP)

    from beatneat.application.database_maintenance import (
        DatabaseMaintenanceError,
        DatabaseMaintenanceService,
    )

    destination = paths.data_dir / f"inventory-before-upgrade-{uuid4().hex}.sqlite3"
    choice = ask(destination)
    if choice != "backup":
        return choice == "skip"
    service = DatabaseMaintenanceService(paths.database_path, paths.data_dir)
    try:
        space = service.check_backup_destination(destination)
        if space.available_bytes < space.required_bytes:
            raise DatabaseMaintenanceError("There is too little free space for the backup.")
        saved = service.create_backup(destination)
        if saved.schema_revision != revision:
            raise DatabaseMaintenanceError("The source revision changed during backup.")
    except (DatabaseMaintenanceError, OSError) as exc:
        raise DataFolderStartupError(
            f"Could not verify the backup at {destination}. {exc}"
        ) from exc
    _launch_backup = paths.database_path, destination
    return True


def prepare_native_backup(options: Sequence[str]) -> bool:
    installed = getattr(sys, "frozen", False)
    if sys.platform != "win32" or (not installed and options):
        return True
    try:
        root = Path(sys.executable).parent if installed else None
        return prepare_backup(root, AppPaths.from_platform(), options, ask=_prompt)
    except (DataFolderStartupError, OSError, ValueError) as exc:
        from ctypes import windll

        if options:
            if sys.stderr is None:
                # The server at sign-in runs in the program without a console: nobody would see why
                # it does not start.
                windll.user32.MessageBoxW(None, str(exc), "BeatNeat server", 0x40)
            raise DataFolderStartupError(str(exc)) from exc
        windll.user32.MessageBoxW(None, str(exc), "Database upgrade stopped", 0x10)
        return False


def prepare_native_launch(arguments: Sequence[str]) -> int | None:
    """Run after folder and update admission, before starting SQLite or CLI dispatch."""
    from beatneat.application.update_bootstrap import _independent, _options

    options = _options(arguments)
    if options[:1] == ["--native-uninstall-check"]:
        from beatneat.installer.native_uninstall import check_uninstall

        return check_uninstall(options[1:])
    if _independent(options) or options[:2] == ["automation", "drain"]:
        return None
    if not prepare_native_backup(options):
        return 1 if options else 0
    return None
