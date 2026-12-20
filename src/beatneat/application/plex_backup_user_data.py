"""Removed copies' Plex user data, read from a Plex database backup (0.7.98 part A).

Plex's ``autoEmptyTrash`` deletes an item whose file is gone, with the listener's rating, plays and
tags, so the user data of copies past duplicate removals took away is only in Plex's own database
backups (``com.plexapp.plugins.library.db-YYYY-MM-DD``, written every few days). This module reads
such a backup **read-only** (an immutable ``file:`` URI on the application's SQLite library,
``db/sqlite_library.connect``; nothing is written, no lock or journal file is created):

* tracks: ``media_parts.file`` -> ``media_items`` -> ``metadata_items`` (``metadata_type`` 10),
  every file mapped to its Windows path with the Plex folder mapping (``plex_windows_root`` /
  ``plex_server_root``; the QNAP ``/share/CACHEDEVn_DATA/<share>`` alias maps like its share) and
  matched by normalized path. The tables are scanned once in plain joins: Plex's full-text tables
  use its own ``collating`` tokenizer, which no other SQLite has, so ``pragma quick_check`` and any
  FTS query fail; they are never touched;
* user data: ``metadata_item_settings`` by ``guid`` for one account (``account_id``, default 1:
  the server owner; the API carries data for the token's account only): ``rating``,
  ``view_count``, ``last_viewed_at``, ``skip_count``, ``last_skipped_at`` (columns a server
  version lacks are read as empty);
* tags: ``taggings`` -> ``tags`` by ``tag_type``: 1 genre, 2 collection, 11 label, 300 mood,
  301 style (styles are reported only; Plex keeps them on albums and artists). The database does
  not say which mood or genre a listener added, so ``locked`` is unknown (None).

A backup file with a non-empty ``-wal`` beside it is refused (a live or unfinished database: copy
the backup first).

The 0.7.98 merge: a bare file name (``com.plexapp.plugins.library.db-YYYY-MM-DD``) is looked up in
part B's machine-local ``plex_database_folder`` (Plex's ``Databases`` folder as this computer
reaches it, where ``plex_health.check_database_backups`` lists the scheduled backups;
:func:`resolve_backup_path`); the live database's own names are refused there.
"""

from __future__ import annotations

import contextlib
import os
import threading
import unicodedata
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePath, PureWindowsPath
from typing import Any, Final

from beatneat.db import sqlite_library
from beatneat.db.repositories import normalize_path
from beatneat.db.sqlite_uri import sqlite_file_uri
from beatneat.domain.plex_user_data import PlexUserData

TAG_TYPES: Final[Mapping[int, str]] = {
    1: "genre",
    2: "collection",
    11: "label",
    300: "mood",
    301: "style",
}
TRACK_TYPE: Final = 10
_REQUIRED_TABLES: Final = ("media_parts", "media_items", "metadata_items", "metadata_item_settings")
_SETTING_COLUMNS: Final = (
    "rating",
    "view_count",
    "last_viewed_at",
    "skip_count",
    "last_skipped_at",
)
_CHUNK: Final = 500
MAX_BACKUP_BYTES: Final = 64 * 1024**3
# The live databases of Plex's Databases folder: never read in place (a bare name naming one is
# refused; a copy of it elsewhere may be named by its full path).
_LIVE_DATABASE_NAMES: Final = frozenset(
    {
        "com.plexapp.plugins.library.db",
        "com.plexapp.plugins.library.blobs.db",
    }
)


class PlexBackupError(ValueError):
    """The backup cannot be read as a Plex library database."""


@dataclass(slots=True)
class BackupItem:
    """One track item of the backup that holds a wanted file."""

    item_id: int
    guid: str | None
    title: str | None
    plex_path: str


@dataclass(slots=True)
class BackupRead:
    """What a read found: user data by normalized Windows path, and facts about the backup."""

    user_data: dict[str, PlexUserData] = field(default_factory=dict)
    items: dict[str, BackupItem] = field(default_factory=dict)
    styles: dict[str, tuple[str, ...]] = field(default_factory=dict)
    facts: dict[str, Any] = field(default_factory=dict)


def _key(path: str) -> str:
    """A path's match key: normalized like the Library's paths, in Unicode NFC."""

    return normalize_path(Path(unicodedata.normalize("NFC", path)))


def match_key(path: str | Path) -> str:
    return _key(str(path))


def resolve_backup_path(value: Path | str, database_folder: str | None) -> Path:
    """Where a named backup is read (the 0.7.98 merge).

    A bare file name (no folder) is looked up in ``database_folder`` (``plex_database_folder``,
    machine-local) when that is set: Plex writes its scheduled backups
    (``com.plexapp.plugins.library.db-YYYY-MM-DD``) beside the live database there. The live
    database's own names are refused (copy it first and name the copy). Any other path, or a bare
    name without the setting, is used as given."""

    path = Path(value)
    folder = (database_folder or "").strip()
    if not folder or path.anchor or len(path.parts) != 1:
        return path
    if path.name.casefold() in _LIVE_DATABASE_NAMES:
        raise PlexBackupError(
            f"{path.name} is Plex's live database: name a scheduled backup "
            "(com.plexapp.plugins.library.db-YYYY-MM-DD) or the full path of a copy."
        )
    return Path(folder) / path.name


def _validated(path: Path) -> Path:
    candidate = Path(path).expanduser().absolute()
    if candidate.is_symlink() or not candidate.is_file():
        raise PlexBackupError(f"The Plex database backup is not a file: {candidate}")
    size = candidate.stat().st_size
    if not 0 < size <= MAX_BACKUP_BYTES:
        raise PlexBackupError("The Plex database backup is empty or too large.")
    wal = candidate.with_name(candidate.name + "-wal")
    with contextlib.suppress(OSError):
        if wal.is_file() and wal.stat().st_size > 0:
            raise PlexBackupError(
                "The file has a write-ahead log beside it (a live or unfinished database); copy "
                "the backup to another folder first and name the copy."
            )
    return candidate


@contextlib.contextmanager
def open_backup(path: Path, *, library_folder: Path | None = None) -> Iterator[Any]:
    """A read-only connection to a Plex database backup (immutable: no lock, no journal)."""

    candidate = _validated(path)
    uri = sqlite_file_uri(candidate, mode="ro", immutable="1")
    try:
        connection = sqlite_library.connect(
            uri, uri=True, timeout=5.0, library_folder=library_folder
        )
    except sqlite_library.error_types() as exc:
        raise PlexBackupError(f"The Plex database backup could not be opened: {exc}") from exc
    try:
        yield connection
    finally:
        connection.close()


def _tables(connection: Any) -> set[str]:
    return {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'fts%'"
        )
    }


def _columns(connection: Any, table: str) -> set[str]:
    if table not in _REQUIRED_TABLES and table not in {"taggings", "tags", "accounts"}:
        raise ValueError("Only the Plex tables this reader knows are inspected.")
    return {str(row[1]) for row in connection.execute(f"PRAGMA table_info({table})")}


def backup_facts(connection: Any) -> dict[str, Any]:
    """The tables, accounts and track count of a backup (read-only)."""

    tables = _tables(connection)
    missing = [table for table in _REQUIRED_TABLES if table not in tables]
    if missing:
        raise PlexBackupError(
            "The file is not a Plex library database (missing tables: " + ", ".join(missing) + ")."
        )
    accounts: list[dict[str, Any]] = []
    if "accounts" in tables and {"id", "name"} <= _columns(connection, "accounts"):
        accounts = [
            {"id": int(row[0]), "name": None if row[1] is None else str(row[1])}
            for row in connection.execute("SELECT id, name FROM accounts ORDER BY id")
        ]
    tracks = connection.execute(
        "SELECT count(*) FROM metadata_items WHERE metadata_type = ?", (TRACK_TYPE,)
    ).fetchone()[0]
    settings_columns = _columns(connection, "metadata_item_settings")
    return {
        "tracks": int(tracks),
        "accounts": accounts,
        "settings_columns": sorted(
            column for column in _SETTING_COLUMNS if column in settings_columns
        ),
        "tags_readable": {"taggings", "tags"} <= tables,
    }


def read_backup_user_data(
    path: Path,
    wanted: Sequence[str | Path],
    *,
    to_windows: Callable[[str], PurePath | None],
    account_id: int = 1,
    library_folder: Path | None = None,
) -> BackupRead:
    """The user data of the wanted files (Windows paths) in a Plex database backup."""

    if isinstance(account_id, bool) or not isinstance(account_id, int) or account_id < 0:
        raise ValueError("account_id is a Plex account number (1: the server owner).")
    keys = {_key(str(item)): str(item) for item in wanted}
    # The wanted paths are Windows paths: PureWindowsPath splits them on any host (a POSIX Path
    # keeps "M:\Music\..." as one name and the filter dropped every file on Linux CI).
    names = {
        unicodedata.normalize("NFC", PureWindowsPath(str(item)).name).casefold() for item in wanted
    }
    result = BackupRead()
    with open_backup(path, library_folder=library_folder) as connection:
        result.facts = backup_facts(connection)
        result.facts["account_id"] = account_id
        mapped = 0
        unmapped = 0
        for plex_path, item_id, guid, title in connection.execute(
            "SELECT mp.file, mi.id, mi.guid, mi.title FROM media_parts mp "
            "JOIN media_items m ON m.id = mp.media_item_id "
            "JOIN metadata_items mi ON mi.id = m.metadata_item_id "
            "WHERE mi.metadata_type = ?",
            (TRACK_TYPE,),
        ):
            if not plex_path:
                continue
            name = unicodedata.normalize("NFC", str(plex_path).rsplit("/", 1)[-1]).casefold()
            if name not in names:
                continue  # cheap filter before the mapping: only wanted file names
            local = to_windows(str(plex_path))
            if local is None:
                unmapped += 1
                continue
            mapped += 1
            key = _key(str(local))
            if key in keys and key not in result.items:
                result.items[key] = BackupItem(
                    item_id=int(item_id),
                    guid=None if guid is None else str(guid),
                    title=None if title is None else str(title),
                    plex_path=str(plex_path),
                )
        result.facts["parts_mapped"] = mapped
        result.facts["parts_outside_mapping"] = unmapped
        guids = {item.guid for item in result.items.values() if item.guid}
        columns = [
            column for column in _SETTING_COLUMNS if column in set(result.facts["settings_columns"])
        ]
        settings: dict[str, dict[str, Any]] = {}
        if guids:
            selected = ", ".join(columns) if columns else "NULL"
            statement = (
                f"SELECT guid, {selected} FROM metadata_item_settings "  # nosec B608 # fixed names
                "WHERE account_id = ?"
            )
            for row in connection.execute(statement, (account_id,)):
                guid = None if row[0] is None else str(row[0])
                if guid in guids:
                    values = dict(zip(columns, row[1:], strict=False))
                    previous = settings.get(guid)
                    if previous is None or int(values.get("view_count") or 0) > int(
                        previous.get("view_count") or 0
                    ):
                        settings[guid] = values
        tags: dict[int, dict[str, list[str]]] = {}
        if result.facts["tags_readable"] and result.items:
            ids = sorted({item.item_id for item in result.items.values()})
            for start in range(0, len(ids), _CHUNK):
                chunk = ids[start : start + _CHUNK]
                marks = ",".join("?" for _ in chunk)
                types = ",".join(str(value) for value in TAG_TYPES)
                for item_id, tag_type, tag in connection.execute(
                    "SELECT tg.metadata_item_id, t.tag_type, t.tag FROM taggings tg "  # nosec B608
                    "JOIN tags t ON t.id = tg.tag_id "
                    f"WHERE tg.metadata_item_id IN ({marks}) AND t.tag_type IN ({types}) "
                    "ORDER BY tg.metadata_item_id, tg.rowid",
                    chunk,
                ):
                    kind = TAG_TYPES.get(int(tag_type))
                    if kind is None or tag is None:
                        continue
                    tags.setdefault(int(item_id), {}).setdefault(kind, []).append(str(tag))
    for key, item in result.items.items():
        values = settings.get(item.guid or "", {})
        item_tags = tags.get(item.item_id, {})
        styles = tuple(item_tags.pop("style", []))
        if styles:
            result.styles[key] = styles
        result.user_data[key] = PlexUserData.of(
            rating_key=str(item.item_id),
            guid=item.guid,
            title=item.title,
            user_rating=values.get("rating"),
            view_count=values.get("view_count"),
            last_viewed_at=values.get("last_viewed_at"),
            skip_count=values.get("skip_count"),
            last_skipped_at=values.get("last_skipped_at"),
            tags=item_tags,
            locked=None,
            source="backup",
            account_id=account_id,
        )
    return result


# -- 0.7.99: one read per backup for the server's lifetime ------------------------
#
# Rationale: the audit, the restore preview and the restore execute each read a 1 GB backup
# again from a hard disk. A backup file never changes once Plex wrote it; its reads
# are kept by its identity (path, size, modification time), the account and the folder mapping,
# with the wanted files they were read for: a later read for the same or fewer files is served
# from memory (``duplicate_user_data_backup_cache`` = ``server_lifetime``).

_CACHE_SIZE: Final = 4
_CACHE: dict[tuple[str, int, int, int, str], tuple[frozenset[str], BackupRead]] = {}
_CACHE_ORDER: list[tuple[str, int, int, int, str]] = []
_CACHE_LOCK = threading.Lock()


def clear_backup_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()
        _CACHE_ORDER.clear()


def _filtered(read: BackupRead, keys: set[str], *, cached: bool) -> BackupRead:
    return BackupRead(
        user_data={key: value for key, value in read.user_data.items() if key in keys},
        items={key: value for key, value in read.items.items() if key in keys},
        styles={key: value for key, value in read.styles.items() if key in keys},
        facts={**read.facts, "cached": cached},
    )


def read_backup_user_data_cached(
    path: Path,
    wanted: Sequence[str | Path],
    *,
    to_windows: Callable[[str], PurePath | None],
    mapping: str,
    account_id: int = 1,
    library_folder: Path | None = None,
    cache: bool = True,
) -> BackupRead:
    """:func:`read_backup_user_data`, served from memory when the same backup (path, size,
    modification time), account and folder ``mapping`` were read for these files or more."""

    if not cache:
        return read_backup_user_data(
            path,
            wanted,
            to_windows=to_windows,
            account_id=account_id,
            library_folder=library_folder,
        )
    identity = backup_identity(path)
    key = (
        str(identity["path"]),
        int(identity["size_bytes"]),
        int(identity["modified_time_ns"]),
        int(account_id),
        mapping,
    )
    keys = {_key(str(item)) for item in wanted}
    with _CACHE_LOCK:
        entry = _CACHE.get(key)
        if entry is not None and keys <= entry[0]:
            _CACHE_ORDER.remove(key)
            _CACHE_ORDER.append(key)
            return _filtered(entry[1], keys, cached=True)
    read = read_backup_user_data(
        path, wanted, to_windows=to_windows, account_id=account_id, library_folder=library_folder
    )
    with _CACHE_LOCK:
        if key in _CACHE:
            _CACHE_ORDER.remove(key)
        _CACHE[key] = (frozenset(keys), read)
        _CACHE_ORDER.append(key)
        while len(_CACHE_ORDER) > _CACHE_SIZE:
            _CACHE.pop(_CACHE_ORDER.pop(0), None)
    return _filtered(read, keys, cached=False)


def backup_identity(path: Path) -> dict[str, Any]:
    """The backup's path, size and modification time (bound into a restore's confirmation)."""

    candidate = _validated(path)
    stat = candidate.stat()
    return {
        "path": str(candidate),
        "size_bytes": stat.st_size,
        "modified_time_ns": stat.st_mtime_ns,
        "name": os.path.basename(candidate),
    }


__all__ = [
    "TAG_TYPES",
    "BackupItem",
    "BackupRead",
    "PlexBackupError",
    "backup_facts",
    "backup_identity",
    "clear_backup_cache",
    "match_key",
    "open_backup",
    "read_backup_user_data",
    "read_backup_user_data_cached",
    "resolve_backup_path",
]
