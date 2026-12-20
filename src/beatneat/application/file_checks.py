"""What the Duplicates comparison measured from a file, remembered by file identity (0.8.15).

Comparing copies reads files when a proof needs them: the whole-file and audio-payload SHA-256,
an ``fpcalc`` fingerprint of a copy without a stored one, the bounded structural integrity check
of a kept copy never audited. Part D (0.8.12) remembered some of it in memory for one process;
:class:`FileCheckMemory` keeps it in ``file_check_memory`` (migration 0084), so a later
comparison, another page that shares a copy, or the next start of the app reads none of those
files again:

* **Keyed by file identity:** the normalized path, the size and the modification time the result
  was measured from, and the reader's ``CHECK_VERSIONS``. A result is reused only while the file
  still has that identity (one ``lstat``, a fraction of a read over the network); a changed file
  is always measured again, and its row replaced.
* **Stored only by a process that may write the database** (``may_store``; the desktop holding
  the writer lease outside Safe Mode, a server whose writes are accepted), only when the file had
  the same identity before and after it was measured, and never as a failure (an unreadable file,
  a missing ``fpcalc``). A refused store is ignored: the comparison's own result never depends on
  it. A read-only window or Safe Mode reuses rows already stored and stores nothing.
* **Removal preview and execute never use it** (their file reader has none): they check what they
  rely on when they plan.
* **A paused comparison keeps its own** (0.8.61, ``automation/duplicate_compare_checkpoint``):
  every check measured is also handed to ``sink`` (in a read-only window too), and the checks a
  checkpoint kept are recalled from ``overlay`` first, by the same identity rule, so Continue
  reads none of those files again.

Only the database is written (derived rows, rebuilt by measuring again); no media file is read
beyond what the comparison would read anyway, and none is changed.

0.8.37 (part SC): each stored check was its own transaction, and its commit (about 16 ms: the
write-ahead log is flushed to disk) was most of a look-alike group's comparison time (5.1 of
11.2 s for a page of 200 groups). The checks to store are now kept and stored together
(:data:`STORE_BATCH` at a time, and the rest by :meth:`FileCheckMemory.flush`, which the
comparison calls when it ends); a check kept and not yet stored is recalled from what was kept,
exactly as from its stored row.
"""

from __future__ import annotations

import json
import os
import stat
import threading
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.repositories import normalize_path

type CheckKind = Literal["file_sha256", "audio_payload", "fingerprint", "integrity", "video_track"]
# The reader's version of each kind: a row of another version is measured again. 0.8.61:
# ``video_track`` (migration 0135), whether the file holds a video track
# (``application/video_tracks``).
CHECK_VERSIONS: Final[Mapping[str, int]] = {
    "file_sha256": 1,
    "audio_payload": 1,
    "fingerprint": 1,
    "integrity": 1,
    "video_track": 1,
}
# 0.8.61: a WAV's audio digest leaves out its RIFF INFO list (audio/wav_media), so a WAV's
# audio-payload result read before then is measured again; every other file's stays current.
_WAV_AUDIO_PAYLOAD_VERSION: Final = 2
_WAV_SUFFIXES: Final = frozenset({".wav", ".wave"})
MAX_RESULT_LENGTH: Final = 262_144
# 0.8.37 (part SC): the checks kept before they are stored in one transaction.
STORE_BATCH: Final = 64

_SELECT: Final = (
    "SELECT size_bytes, modified_time_ns, check_version, result FROM file_check_memory "
    "WHERE normalized_path = :path AND check_kind = :kind"
)
_UPSERT: Final = (
    "INSERT INTO file_check_memory (normalized_path, check_kind, size_bytes, modified_time_ns, "
    "check_version, result, checked_at) VALUES (:path, :kind, :size, :mtime, :version, :result, "
    ":at) ON CONFLICT(normalized_path, check_kind) DO UPDATE SET size_bytes = excluded.size_bytes, "
    "modified_time_ns = excluded.modified_time_ns, check_version = excluded.check_version, "
    "result = excluded.result, checked_at = excluded.checked_at"
)

type Identity = tuple[int, int]


def identity_of(path: str) -> Identity | None:
    """A regular file's size and modification time (one ``lstat``), or None."""

    try:
        found = os.lstat(path)
    except (OSError, ValueError):
        return None
    if not stat.S_ISREG(found.st_mode):
        return None
    return int(found.st_size), int(found.st_mtime_ns)


def check_version(kind: str, path: str) -> int:
    """The reader's version of ``kind`` for this file (see :data:`CHECK_VERSIONS`)."""

    if kind == "audio_payload" and Path(path).suffix.casefold() in _WAV_SUFFIXES:
        return _WAV_AUDIO_PAYLOAD_VERSION
    return CHECK_VERSIONS[kind]


def _stamp() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


class FileCheckMemory:
    """Remembered file checks over one database (see the module)."""

    def __init__(self, session_factory: sessionmaker[Session], *, may_store: bool) -> None:
        self._session_factory = session_factory
        self.may_store = may_store
        self.recalled = 0
        self.stored = 0
        # 0.8.37 (part SC): the checks kept to store, by (normalized path, kind), in order.
        self._pending: dict[tuple[str, str], dict[str, Any]] = {}
        self._lock = threading.Lock()
        # 0.8.61: a paused comparison's checks (recalled first) and where each new one goes.
        self.overlay: dict[tuple[str, str], dict[str, Any]] = {}
        self.sink: Callable[[Mapping[str, Any]], None] | None = None

    def recall(self, path: str, kind: CheckKind) -> tuple[dict[str, Any] | None, Identity | None]:
        """(the remembered result or None, the file's identity now). The identity is what a
        later :meth:`remember` compares with, so measure only after this call."""

        identity = identity_of(path)
        if identity is None:
            return None, None
        key = normalize_path(Path(path))
        with self._lock:
            kept = self._pending.get((key, kind)) or self.overlay.get((key, kind))
        if kept is not None:
            row: Any = (kept["size"], kept["mtime"], kept["version"], kept["result"])
        else:
            try:
                with self._session_factory() as session:
                    row = session.execute(text(_SELECT), {"path": key, "kind": kind}).first()
            except Exception:  # an older database or a busy one: measured as without memory
                return None, identity
        if row is None or (int(row[0]), int(row[1])) != identity:
            return None, identity
        if int(row[2]) != check_version(kind, path):
            return None, identity
        try:
            document = json.loads(str(row[3]))
        except ValueError:
            return None, identity
        if not isinstance(document, dict):
            return None, identity
        self.recalled += 1
        return document, identity

    def remember(
        self, path: str, kind: CheckKind, result: Mapping[str, Any], before: Identity | None
    ) -> bool:
        """Store ``result`` when allowed and the file still has the identity it had before it was
        measured (``before``, from :meth:`recall`). Never raises; returns whether it was kept to
        store (0.8.37, part SC: stored with the next :data:`STORE_BATCH` or :meth:`flush`)."""

        sink = self.sink
        if (not self.may_store and sink is None) or before is None or identity_of(path) != before:
            return False
        encoded = json.dumps(dict(result), sort_keys=True, separators=(",", ":"))
        if len(encoded) > MAX_RESULT_LENGTH:
            return False
        key = normalize_path(Path(path))
        row = {
            "path": key,
            "kind": kind,
            "size": before[0],
            "mtime": before[1],
            "version": check_version(kind, path),
            "result": encoded,
            "at": _stamp(),
        }
        if sink is not None:
            with self._lock:
                self.overlay[(key, kind)] = row
            sink(row)
        if not self.may_store:
            return False
        with self._lock:
            # A later check of the same file and kind replaces the kept one, as its store would.
            self._pending.pop((key, kind), None)
            self._pending[(key, kind)] = row
            full = len(self._pending) >= STORE_BATCH
        if full:
            self.flush()
        return True

    def flush(self) -> int:
        """Store the checks kept, in one transaction (0.8.37, part SC); returns how many were
        stored. Never raises: a refused store (a read-only window, a lease held elsewhere, a busy
        database) forgets them, as a refused single store did."""

        with self._lock:
            rows = list(self._pending.values())
            if not rows:
                return 0
            try:
                with self._session_factory.begin() as session:
                    for row in rows:
                        session.execute(text(_UPSERT), row)
            except Exception:  # the comparison's own result never depends on a store
                self._pending.clear()
                return 0
            self._pending.clear()
            self.stored += len(rows)
            return len(rows)


def prune_file_checks(session: Session) -> int:
    """Forget the checks of paths the inventory no longer holds as an available file (a
    removed, renamed or retired file's); returns how many rows went."""

    result = session.execute(
        text(
            "DELETE FROM file_check_memory WHERE normalized_path NOT IN ("
            "SELECT normalized_path FROM inventory_records WHERE status != 'unavailable')"
        )
    )
    return int(getattr(result, "rowcount", 0) or 0)


__all__ = [
    "CHECK_VERSIONS",
    "CheckKind",
    "FileCheckMemory",
    "Identity",
    "check_version",
    "identity_of",
    "prune_file_checks",
]
