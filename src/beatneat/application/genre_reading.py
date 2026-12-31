"""Read every genre of the Library files read before 0.8.36: ``library.genres.read`` (0.8.36,
part LM).

Migration 0093 added ``inventory_records.genres`` (every genre a file holds, in order). A scan
fills it for each file it reads, but a scan reads only files that changed, so the rows read
before 0.8.36 keep NULL there and show their first genre only. This read fills them:

* **What it reads:** each selected file's genre tag only (ID3 TCON, Vorbis GENRE, MP4 ``©gen``,
  WMA ``WM/Genre``, APEv2 Genre), with Mutagen, never the audio and never a write. The values are
  split as every reader splits them (``domain/genre_values.split_genre_values``).
* **Which rows:** the library's rows (``status`` ok) whose ``genres`` is NULL, oldest first, or the
  given paths; ``limit`` bounds a pilot.
* **Where it stores:** ``genres`` only, and only while the row still has the size and
  modification time the read saw (a file that changed meanwhile is left for the next scan).
* **How:** files are read on ``workers`` threads (waits on a network share overlap; the default
  is the ``nas_read_lanes`` setting), and the results are stored in transactions of
  :data:`BATCH` rows, so a large library never holds the writer for long. It stops between
  batches (``is_cancelled``) and a resume selects the rows still missing.

Read-only for media; writes the database (one column).
"""

from __future__ import annotations

import os
import time
from collections import Counter
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Final, cast

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.inventory_scope import library_sql
from beatneat.domain.genre_values import genres_document, split_genre_values

BATCH: Final = 500
MAX_WORKERS: Final = 16
DEFAULT_WORKERS: Final = 4
# The genre key of each container, by Mutagen's tag class.
_ID3_SUFFIXES: Final = frozenset({".mp3", ".mp2"})
_SELECT: Final = (
    "SELECT id, path, size_bytes, modified_time_ns FROM inventory_records "
    "WHERE status = 'ok' AND genres IS NULL"
)
_UPDATE: Final = (
    "UPDATE inventory_records SET genres = :genres WHERE id = :id AND size_bytes = :size "
    "AND modified_time_ns = :mtime AND genres IS NULL"
)


def read_file_genres(path: Path) -> tuple[str, ...]:
    """Every genre ``path``'s tag holds, in order (read-only; the audio is not read).

    Raises ``OSError`` when the file is not a readable audio file."""

    from mutagen import File as MutagenFile
    from mutagen.id3 import ID3, ID3NoHeaderError

    if path.suffix.casefold() in _ID3_SUFFIXES:
        try:
            tags = cast(Any, ID3)(path)
        except ID3NoHeaderError:
            return ()
        frame = tags.get("TCON")
        return () if frame is None else split_genre_values(str(item) for item in frame.text)
    audio = MutagenFile(path)
    if audio is None:
        raise OSError("not a readable audio file")
    tags = audio.tags
    if tags is None:
        return ()
    if hasattr(tags, "getall"):  # an ID3 tag inside another container (WAV, AIFF)
        frame = tags.get("TCON")
        return () if frame is None else split_genre_values(str(item) for item in frame.text)
    for key in ("GENRE", "genre", "\N{COPYRIGHT SIGN}gen", "WM/Genre", "Genre"):
        try:
            values = tags[key]
        except (KeyError, ValueError, TypeError):
            continue
        items = values if isinstance(values, list) else list(values)
        return split_genre_values(str(getattr(item, "value", item)) for item in items)
    return ()


def missing_count(session: Session) -> int:
    """How many of the library's rows have no genres read yet."""

    library, values = library_sql(session)
    return int(
        session.execute(
            text(f"SELECT count(*) FROM ({_SELECT} AND {library})"),  # nosec B608 # bound values
            values,
        ).scalar_one()
    )


def read_genres(
    session_factory: sessionmaker[Session],
    *,
    paths: Sequence[str] | None = None,
    limit: int | None = None,
    workers: int = DEFAULT_WORKERS,
    reader: Callable[[Path], tuple[str, ...]] = read_file_genres,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    """Read and store the genres of the rows that have none yet (see the module)."""

    if limit is not None and limit < 1:
        raise ValueError("limit is at least 1.")
    started = time.perf_counter()
    with session_factory() as session:
        rows: list[Any]
        if paths is None:
            library, values = library_sql(session)
            most = "" if limit is None else f" LIMIT {int(limit)}"
            statement = f"{_SELECT} AND {library} ORDER BY id{most}"
            rows = list(session.execute(text(statement), values))
        else:
            keys = sorted({os.path.normcase(os.path.abspath(path)) for path in paths})
            rows = []
            for start in range(0, len(keys), 900):
                rows.extend(
                    session.execute(
                        text(_SELECT + " AND normalized_path IN :keys ORDER BY id").bindparams(
                            bindparam("keys", expanding=True)
                        ),
                        {"keys": keys[start : start + 900]},
                    )
                )
            rows = rows[:limit] if limit is not None else rows
    outcomes: Counter[str] = Counter()
    several = 0
    stored = 0
    stopped = False
    total = len(rows)
    lanes = max(1, min(int(workers), MAX_WORKERS))

    def read_one(row: Any) -> tuple[Any, str, tuple[str, ...]]:
        path = Path(str(row[1]))
        try:
            stat = path.stat()
        except OSError:
            return row, "unavailable", ()
        if stat.st_size != int(row[2]) or stat.st_mtime_ns != int(row[3]):
            return row, "changed_since_scan", ()
        try:
            return row, "read", reader(path)
        except Exception:
            return row, "unreadable", ()

    with ThreadPoolExecutor(max_workers=lanes, thread_name_prefix="mp3-genres-read") as pool:
        for start in range(0, total, BATCH):
            if is_cancelled is not None and is_cancelled():
                stopped = True
                break
            results = list(pool.map(read_one, rows[start : start + BATCH]))
            updates = [
                {
                    "genres": genres_document(genres),
                    "id": int(row[0]),
                    "size": int(row[2]),
                    "mtime": int(row[3]),
                }
                for row, outcome, genres in results
                if outcome == "read"
            ]
            for _row, outcome, genres in results:
                outcomes[outcome] += 1
                if outcome == "read" and len(genres) > 1:
                    several += 1
            if updates:
                with session_factory.begin() as session:
                    for update in updates:
                        stored += int(
                            cast(Any, session.execute(text(_UPDATE), update)).rowcount or 0
                        )
            if progress is not None:
                progress(min(start + BATCH, total), total, "reading genres")
    with session_factory() as session:
        remaining = missing_count(session)
    elapsed = time.perf_counter() - started
    return {
        "selected": total,
        "stored": stored,
        "several_genres": several,
        "by_outcome": dict(sorted(outcomes.items())),
        "remaining": remaining,
        "stopped": stopped,
        "workers": lanes,
        "seconds": round(elapsed, 3),
        "seconds_per_file": round(elapsed / total, 4) if total else 0.0,
    }


__all__ = ["BATCH", "DEFAULT_WORKERS", "missing_count", "read_file_genres", "read_genres"]
