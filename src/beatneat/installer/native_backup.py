"""Offer a rollback backup before a native upgrade can start a schema migration."""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from functools import cache
from pathlib import Path
from uuid import uuid4

from beatneat.installer.native_receipt import NativeReceipt
from beatneat.platform_paths import AppPaths, DataFolderStartupError


@cache
def packaged_revision() -> str:
    """Keep normal launches cheap. The installer tests compare this with Alembic."""
    return "0188_audio_trim_findings"


def _prompt(destination: Path) -> str:
    from ctypes import windll

    answer = windll.user32.MessageBoxW(
        None,
        "BeatNeat needs to update your database. The previous program may need a backup "
        "to open it again.\n\nMake and verify a backup first?\n\n"
        f"{destination}\n\nYes makes the backup. No continues without one. Cancel closes BeatNeat.",
        "Before the database upgrade",
        0x23,  # Yes / No / Cancel
    )
    return {6: "backup", 7: "skip"}.get(answer, "cancel")


def prepare_backup(
    root: Path, paths: AppPaths, options: Sequence[str], *, ask: Callable[[Path], str]
) -> bool:
    if options and (
        options[0] in {"doctor", "database-backup", "--native-uninstall-check"}
        or (tuple(options[:3]) == ("plugin", "sandbox", "remove") and "--uninstall" in options)
    ):
        return True
    if not (root / ".beatneat-previous.json").exists() or not paths.database_path.is_file():
        return True

    from beatneat.application.diagnostics import read_schema_revision

    status, revision = read_schema_revision(paths.database_path)
    if status != "ready":
        raise DataFolderStartupError(
            f"Could not check the database version at {paths.database_path}."
        )
    if revision == packaged_revision():
        return True
    if NativeReceipt.read(root) is None:
        raise DataFolderStartupError("The native upgrade receipt disappeared. Reopen setup.")
    if options:
        raise DataFolderStartupError(
            "Open the BeatNeat desktop first to review the database upgrade."
        )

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
    return True


def prepare_native_backup(options: Sequence[str]) -> bool:
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return True
    try:
        return prepare_backup(
            Path(sys.executable).parent, AppPaths.from_platform(), options, ask=_prompt
        )
    except (DataFolderStartupError, OSError, ValueError) as exc:
        if options:
            raise DataFolderStartupError(str(exc)) from exc
        from ctypes import windll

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
