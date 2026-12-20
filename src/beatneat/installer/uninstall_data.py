"""Prove guided setup is setting aside only the program, wherever it was installed."""

from __future__ import annotations

import os
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

from beatneat.data_folders import DataFolderStartupError, verify_file_location
from beatneat.installer.environment import Locations
from beatneat.installer.layout import Manifest


def _inside(parent: Path, path: Path) -> bool:
    # A volume may ignore case even when this host's usual volumes do not.
    for physical in (False, True):
        root = parent.resolve() if physical else Path(os.path.abspath(parent))
        child = path.resolve() if physical else Path(os.path.abspath(path))
        if Path(str(child).casefold()).is_relative_to(Path(str(root).casefold())):
            return True
    return False


def _saved_folders(database: Path) -> Iterator[tuple[str, Path]]:
    """Read only the current library roots and recovery folder, never a settings dump."""
    try:
        verify_file_location(database)
        if not database.is_file():
            return
        for suffix in ("-wal", "-shm", "-journal"):
            verify_file_location(database.with_name(database.name + suffix))
    except DataFolderStartupError as exc:
        raise ValueError(str(exc)) from exc
    try:
        with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True, timeout=2)) as db:
            db.execute("PRAGMA trusted_schema = OFF")
            db.execute("PRAGMA query_only = ON")
            db.execute("BEGIN")
            tables = {
                row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            if "scan_roots" in tables:
                for (path,) in db.execute("SELECT path FROM scan_roots"):
                    if path:
                        yield "music folder", Path(path)
            if "app_settings" in tables:
                row = db.execute(
                    "SELECT json_extract(value, '$.backup_directory') FROM app_settings "
                    "WHERE key = 'user-settings-v1'"
                ).fetchone()
                if row and row[0]:
                    yield "recovery folder", Path(row[0])
    except (sqlite3.Error, OSError, TypeError) as exc:
        raise ValueError(
            f"Setup could not check the music and recovery folders in {database}. "
            "Close the application and try again."
        ) from exc


def _protected(locations: Locations, manifest: Manifest) -> Iterator[tuple[str, Path]]:
    for path in (*locations.data_families, *locations.app_data_roots):
        if path.exists():
            yield "data folder", path
    if manifest.data_dir:
        yield "data folder", Path(manifest.data_dir)
    if manifest.recovery_folder:
        yield "recovery folder", Path(manifest.recovery_folder)
    for item in manifest.options.get("library_folders", []):
        yield "music folder", Path(item)
    yield from _saved_folders(locations.database_path)


def check_program_folder(root: Path, locations: Locations, manifest: Manifest) -> None:
    """A program tree can have acquired user data since it was installed."""
    if root.is_symlink() or root.is_junction() or root.resolve() != Path(manifest.root).resolve():
        raise ValueError(f"Setup cannot verify the program folder at {root}.")
    for kind, path in _protected(locations, manifest):
        if _inside(root, path):
            raise ValueError(f"Setup cannot remove {root}. It contains a {kind} at {path}.")
        if _inside(path, root):
            raise ValueError(f"Setup cannot remove {root}. It is inside a {kind} at {path}.")
    check_program_files(root)


def program_tree_path(root: Path) -> Path:
    """Use the same absolute Windows spelling for every descendant of a checked root.

    The temporary uninstall name can push a package over MAX_PATH even when the
    original version fits. Prefix the root before descending, never a failing child.
    Do not resolve links or let the extended namespace reinterpret a component.
    """
    tree = root
    if os.name == "nt":
        absolute = Path(os.path.abspath(root))
        if (
            not absolute.is_absolute()
            or absolute.drive.startswith("\\\\.\\")
            or any(part.endswith((" ", ".")) or ":" in part for part in root.parts[1:])
        ):
            raise ValueError(f"Setup cannot verify the program folder at {root}.")
        name = str(absolute)
        if name.startswith("\\\\?\\"):
            tree = absolute
        elif name.startswith("\\\\"):
            tree = Path("\\\\?\\UNC\\" + name[2:])
        else:
            tree = Path("\\\\?\\" + name)
    if tree.is_symlink() or tree.is_junction():
        raise ValueError(f"Setup cannot verify the program folder at {root}.")
    return tree


def program_tree_identity(tree: Path) -> tuple[int, int]:
    """The directory the installer set aside, even after a rename on the same volume."""
    info = tree.stat(follow_symlinks=False)
    if not stat.S_ISDIR(info.st_mode) or not info.st_ino:
        raise ValueError(f"Setup cannot verify the program folder at {tree}.")
    return info.st_dev, info.st_ino


def check_program_files(root: Path, *, expected: tuple[int, int] | None = None) -> Path:
    """Check files again after closing the desktop and before removing the held tree.

    Do not descend through junctions or directory links. A complete SQLite database
    is a multiple of its page size, whose minimum is 512 bytes. Check those headers
    too, so a renamed database is protected even when it has no usual suffix.
    """
    try:
        tree = program_tree_path(root)
        if expected is not None and program_tree_identity(tree) != expected:
            raise ValueError(f"The program folder was replaced at {root}.")
        pending = [tree]
        while pending:
            with os.scandir(pending.pop()) as entries:
                for entry in entries:
                    if entry.is_symlink() or (os.name == "nt" and entry.is_junction()):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        pending.append(Path(entry.path))
                        continue
                    info = entry.stat(follow_symlinks=False)
                    if not stat.S_ISREG(info.st_mode):
                        continue
                    found = entry.name.casefold().endswith(
                        (".sqlite", ".sqlite3", ".db", ".sqlite3-wal", ".sqlite3-shm")
                    )
                    if not found and info.st_size and info.st_size % 512 == 0:
                        with open(entry.path, "rb") as stream:
                            found = stream.read(16) == b"SQLite format 3\x00"
                    if found:
                        raise ValueError(
                            f"Setup cannot remove {root}. It contains a database at {entry.path}."
                        )
        if expected is not None and program_tree_identity(tree) != expected:
            raise ValueError(f"The program folder was replaced at {root}.")
    except OSError as exc:
        raise ValueError(
            f"Setup could not check the files in {root}. Nothing there was removed."
        ) from exc
    return tree
