"""Playlists that a change left as another program saved them (0.9.11).

A Rename, a tag change or a conversion that ends while a program such as a player has saved one of
its playlists leaves that version alone. ``playlist_versions_kept`` names the playlist and
BeatNeat's copy of its old version, so Activity can say what happened. Append-only; the triggers of
migration ``0204_playlist_versions_kept`` hold the same rules.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from time import time_ns

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from beatneat.db.engine import SessionFactory

_FOUND = text("SELECT path FROM playlist_versions_kept WHERE operation_id=:operation_id")
_INSERT = text(
    "INSERT INTO playlist_versions_kept(operation_id,path,backup_path,kept_at_ns) "
    "VALUES (:operation_id,:path,:backup_path,:kept_at_ns)"
)
_READ = text(
    "SELECT operation_id,path,backup_path FROM playlist_versions_kept "
    "WHERE operation_id IN :ids ORDER BY sequence"
).bindparams(bindparam("ids", expanding=True))
_NEWEST = text(
    "SELECT operation_id,max(kept_at_ns) AS kept_at_ns FROM playlist_versions_kept "
    "GROUP BY operation_id ORDER BY max(sequence) DESC LIMIT :limit"
)
_CHUNK = 500
_NAMED = 3


@dataclass(frozen=True, slots=True)
class KeptPlaylist:
    """``path`` stays as another program saved it. ``backup``: BeatNeat's copy of the version
    before the change (None: it had made none yet)."""

    path: Path
    backup: Path | None = None


@dataclass(frozen=True, slots=True)
class KeptPlaylists:
    """The playlists one change left, and when it ended."""

    operation_id: str
    at: datetime
    playlists: tuple[KeptPlaylist, ...]


def kept_names(kept: Sequence[KeptPlaylist]) -> str:
    """Which playlists, as a row names them."""

    names = list(dict.fromkeys(playlist.path.name for playlist in kept))
    more = f" (+{len(names) - _NAMED:,})" if len(names) > _NAMED else ""
    return ", ".join(names[:_NAMED]) + more


def kept_copies(kept: Sequence[KeptPlaylist]) -> str:
    """Where BeatNeat's copy of the old version is, or the folder of several ("": nowhere)."""

    copies = [playlist.backup for playlist in kept if playlist.backup is not None]
    if len(copies) < 2:
        return "".join(str(copy) for copy in copies)
    try:
        return os.path.commonpath([copy.parent for copy in copies])
    except ValueError:  # on several drives
        return str(copies[0].parent)


def record_kept_playlists(
    factory: SessionFactory, operation_id: str, kept: Iterable[KeptPlaylist]
) -> None:
    """Name them once: a recovery that is interrupted records them again."""

    rows = {str(playlist.path): playlist.backup for playlist in kept}
    if not rows:
        return
    with factory.begin() as session:
        there = set(session.scalars(_FOUND, {"operation_id": operation_id}))
        for path, backup in rows.items():
            if path not in there:
                session.execute(
                    _INSERT,
                    {
                        "operation_id": operation_id,
                        "path": path,
                        "backup_path": None if backup is None else str(backup),
                        "kept_at_ns": time_ns(),
                    },
                )


def recent_kept_playlists(session: Session, limit: int) -> list[KeptPlaylists]:
    """The newest ``limit`` changes that left a playlist, with all of theirs."""

    rows = session.execute(_NEWEST, {"limit": limit}).all()
    found: dict[str, list[KeptPlaylist]] = {str(row.operation_id): [] for row in rows}
    moments = {str(row.operation_id): int(row.kept_at_ns) for row in rows}
    ids = list(found)
    for start in range(0, len(ids), _CHUNK):
        for operation_id, path, backup in session.execute(
            _READ, {"ids": ids[start : start + _CHUNK]}
        ):
            kept = KeptPlaylist(Path(path), None if backup is None else Path(backup))
            found[operation_id].append(kept)
    return [
        KeptPlaylists(each, datetime.fromtimestamp(moments[each] / 1e9, UTC), tuple(kept))
        for each, kept in found.items()
    ]


__all__ = [
    "KeptPlaylist",
    "KeptPlaylists",
    "kept_copies",
    "kept_names",
    "recent_kept_playlists",
    "record_kept_playlists",
]
