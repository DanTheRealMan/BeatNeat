"""Genres over time: the shared read kept on disk between app starts (a cache, never data).

The first figure after a start reads every Library track (``cube``), about 1.5 s for 150,000
tracks when the database file is in the operating system's cache and several seconds when it is
not. This store keeps that read in the app's cache folder, one file per database, so the first
figure after a restart loads it instead (a few hundred milliseconds) **only when nothing it read
has changed since**. The file names:

* the database's identity (``database_instance``: the file's own and the one migration 0160
  stores in it), so another database put at the same path never loads it;
* its change generations (``inventory`` and ``identification``, moved by triggers on every
  write) as the read's own transaction saw them;
* the number and the largest id of its tracks, the rules and filters the read counted with and
  the bundled family map's fingerprint.

Anything different and the store is ignored and replaced after a fresh read.

A string table holds each distinct text once; the columns hold its numbers. The file is
written in a background thread after a fresh read, to a temporary name then renamed, so a
crash never leaves half a file. Deleting the folder only costs one slower first read.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

FORMAT: Final = 2
_STRING_COLUMNS: Final = (
    "album",
    "album_title",
    "artist",
    "album_artist",
    "artist_key",
    "album_artist_key",
    "owner_key",
    "owner",
    "library_artist",
)
_NUMBER_COLUMNS: Final = ("ids", "release_year", "added_year")


IDENTITY_KEY: Final = "database-identity-v1"


def _main_file(session: Session) -> str:
    try:
        rows = session.connection().exec_driver_sql("PRAGMA database_list").all()
    except Exception:  # a diagnostic read: no file, no identity
        return ""
    return next((str(row[2] or "") for row in rows if row[1] == "main"), "")


def database_identity(session: Session) -> str | None:
    """A short name for the database file (None for one in memory): the store's file name."""

    path = _main_file(session)
    if not path:
        return None
    return hashlib.sha256(os.path.normcase(path).encode("utf-8")).hexdigest()[:20]


def database_instance(session: Session) -> str:
    """What tells this database from another one at the same path (empty in memory).

    * The file's own identity: its volume and file number, and its creation time where the
      system keeps one. A file put in place of another (a restore, a rename) has new ones.
    * The identity migration 0160 stores in the database (``database-identity-v1``). A
      database copied over the file in place keeps the file's identity but brings its own.
    """

    path = _main_file(session)
    if not path:
        return ""
    try:
        found = os.stat(path)
        parts = [str(found.st_dev), str(found.st_ino), str(getattr(found, "st_birthtime_ns", ""))]
    except OSError:
        parts = ["unreadable"]
    try:
        raw = (
            session.connection()
            .exec_driver_sql("SELECT value FROM app_settings WHERE key = ?", (IDENTITY_KEY,))
            .scalar()
        )
        stored = json.loads(raw) if isinstance(raw, str) else None
    except Exception:  # an older copy without the row, or an unreadable one: the file alone
        stored = None
    parts.append(str(stored.get("id", "")) if isinstance(stored, dict) else "")
    return ":".join(parts)


def library_marker(session: Session) -> tuple[int, int]:
    """How many tracks the database holds and its largest track id (with the generations,
    what tells a stored read from a changed library)."""

    row = session.execute(text("SELECT COUNT(*), COALESCE(MAX(id), 0) FROM inventory_records"))
    count, largest = row.one()
    return int(count), int(largest)


class CubeStore:
    """One folder of stored reads (see the module)."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._lock = threading.Lock()

    def path(self, identity: str) -> Path:
        return self.folder / f"cube-{identity}.json.gz"

    def load(self, identity: str, key: Mapping[str, Any]) -> dict[str, Any] | None:
        """The stored read when its key is ``key``; None otherwise. The file is JSON lines (a
        header, then one line per column), parsed a line at a time with a pause for a busy GUI
        thread between lines: no single parse holds the interpreter lock for long."""

        from beatneat.application.gui_yield import pause_for_gui

        path = self.path(identity)
        document: dict[str, Any] = {}
        try:
            with gzip.open(path, "rt", encoding="utf-8") as stream:
                header = json.loads(stream.readline())
                if (
                    not isinstance(header, dict)
                    or header.get("format") != FORMAT
                    or header.get("key") != json.loads(json.dumps(key))
                ):
                    return None
                for line in stream:
                    pause_for_gui()
                    item = json.loads(line)
                    if isinstance(item, list) and len(item) == 2 and isinstance(item[0], str):
                        document[item[0]] = item[1]
        except (OSError, ValueError, EOFError):
            return None
        strings = document.get("strings")
        if not isinstance(strings, list):
            return None
        columns: dict[str, Any] = {}
        try:
            for name in _NUMBER_COLUMNS:
                columns[name] = list(document[name])
            original = document.get("original_year")
            columns["original_year"] = None if original is None else list(original)
            for name in _STRING_COLUMNS:
                pause_for_gui()
                columns[name] = [None if index < 0 else strings[index] for index in document[name]]
            stored = [(pair[0], pair[1]) for pair in document["stored"]]
            columns["stored"] = [stored[index] for index in document["stored_index"]]
        except (KeyError, IndexError, TypeError):
            return None
        lengths = {len(values) for values in columns.values() if isinstance(values, list)}
        return columns if len(lengths) == 1 else None

    def save(self, identity: str, key: Mapping[str, Any], columns: Mapping[str, Any]) -> None:
        """Write a read (call it from a background thread)."""

        strings: dict[str, int] = {}

        def encode(values: Sequence[str | None]) -> list[int]:
            return [
                -1 if value is None else strings.setdefault(value, len(strings)) for value in values
            ]

        pairs: dict[tuple[str | None, str | None], int] = {}
        lines: list[tuple[str, Any]] = []
        for name in _NUMBER_COLUMNS:
            lines.append((name, list(columns[name])))
        original = columns.get("original_year")
        lines.append(("original_year", None if original is None else list(original)))
        for name in _STRING_COLUMNS:
            lines.append((name, encode(columns[name])))
        lines.append(
            ("stored_index", [pairs.setdefault(pair, len(pairs)) for pair in columns["stored"]])
        )
        lines.append(("stored", [list(pair) for pair in pairs]))
        lines.append(("strings", list(strings)))
        header = {"format": FORMAT, "key": key}
        with self._lock:
            self.folder.mkdir(parents=True, exist_ok=True)
            path = self.path(identity)
            partial = path.with_name(path.name + ".partial")
            with gzip.open(partial, "wt", encoding="utf-8", compresslevel=3) as stream:
                stream.write(json.dumps(header, separators=(",", ":")) + "\n")
                for name, values in lines:
                    stream.write(
                        json.dumps([name, values], separators=(",", ":"), ensure_ascii=False) + "\n"
                    )
            os.replace(partial, path)


__all__ = [
    "FORMAT",
    "IDENTITY_KEY",
    "CubeStore",
    "database_identity",
    "database_instance",
    "library_marker",
]
