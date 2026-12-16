"""The Duplicates comparison remembered for the process, never stale (0.8.15).

``library.duplicates.audit`` (Compare copies) reads the whole library (about 190,000 rows on a
production-size library), groups the look-alikes, indexes whole albums and folders, and then
compares one page of groups with the files their proofs need. Part D (0.8.12) made a page take
36-48 s warm; most of it was the same work again. :class:`AuditMemory` keeps two things:

* **The library read** (``load_rows``, ``candidate_clusters``, ``AlbumIndex.from_rows``,
  ``FolderIndex.from_rows``), keyed by the database's change generations (``inventory``,
  ``identification``: every insert, update or delete of the inventory, the saved folders, the
  path history, identification candidates, review decisions and provider results moves one,
  migration 0084) and the settings it was grouped with. Built from immutable rows, shared
  read-only by later comparisons.
* **Each page's result**, keyed by everything it read: the change generations (with
  ``audio_quality``), the write journal's generation (``credits_audit.journal_generation``),
  every setting, the page (offset, limit, statuses, paths), and **the identity of every file the
  comparison read** (size, modification time, file id and volume, taken before the read; None for
  a file that could not be read). A remembered page is returned only while every one of those
  files still has that identity (one ``lstat`` each, in parallel) and nothing else changed;
  otherwise it is compared again. A page whose files changed while it was compared is not kept.

Generations are read before the data, so a commit during a comparison costs a later re-read,
never a stale result. **One database at a time** (its engine, held weakly): another database's
comparison forgets everything first (part D's rule). Nothing is kept for a database without
the generations (older than 0084), inside a rehearsal, or for a report of the whole library.
Results are handed out as deep copies, so a caller's changes never reach the memory.
"""

from __future__ import annotations

import copy
import threading
import weakref
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Final

from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.duplicate_copies import FileIdentity, file_identity
from beatneat.db.data_generations import Generations, read_generations
from beatneat.db.rehearsal import active_rehearsal

# The library read depends on the inventory and identification tables; a page also on the
# audio-quality profiles (and the write journal, read separately).
LOAD_GENERATIONS: Final = ("inventory", "identification")
PAGE_GENERATIONS: Final = ("inventory", "identification", "audio_quality")
PAGES_KEPT: Final = 12
# Parallel lstat calls when a remembered page's files are checked (network shares answer
# several at once).
IDENTITY_LANES: Final = 8


@dataclass(frozen=True, slots=True)
class LibraryLoad:
    """One library read: rows, look-alike clusters and the album and folder indexes."""

    rows: Sequence[Any]
    clusters: Sequence[Any]
    index: Any | None
    folders: Any
    # 0.8.61: what the read left out because the files hold a video track (the comparison's
    # ``video_tracks`` document: the setting, the count and the first files).
    videos: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class _Page:
    result: Mapping[str, Any]
    files: Mapping[str, FileIdentity | None]


def _engine_of(factory: object) -> object | None:
    keywords = getattr(factory, "kw", None)
    return keywords.get("bind") if isinstance(keywords, Mapping) else None


def identities_now(paths: Sequence[str]) -> dict[str, FileIdentity | None]:
    """Each path's identity now (``lstat``), several at once."""

    if len(paths) <= 16:
        return {path: file_identity(path) for path in paths}
    with ThreadPoolExecutor(max_workers=IDENTITY_LANES, thread_name_prefix="dupe-ids") as pool:
        return dict(zip(paths, pool.map(file_identity, paths), strict=True))


class AuditMemory:
    """See the module."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._engine: weakref.ref[Any] | None = None
        self._load: tuple[tuple[object, ...], LibraryLoad] | None = None
        self._pages: OrderedDict[tuple[object, ...], _Page] = OrderedDict()
        self.loads = 0
        self.load_hits = 0
        self.page_hits = 0
        self.page_misses = 0

    def _bind(self, engine: object) -> None:
        if self._engine is None or self._engine() is not engine:
            self._load = None
            self._pages.clear()
            self._engine = weakref.ref(engine)

    def generations(
        self, factory: sessionmaker[Session], names: Sequence[str]
    ) -> tuple[object, Generations] | None:
        """(engine, generations) to key a remembered read by, or None: remember nothing."""

        engine = _engine_of(factory)
        if engine is None or active_rehearsal() is not None:
            return None
        found = read_generations(factory, names)
        return None if found is None else (engine, found)

    # -- the library read ---------------------------------------------------------------------

    def library(
        self,
        factory: sessionmaker[Session],
        settings_key: tuple[object, ...],
        read: Callable[[], LibraryLoad],
    ) -> tuple[LibraryLoad, bool]:
        """The library read for these settings: (read, whether it was remembered)."""

        token = self.generations(factory, LOAD_GENERATIONS)
        if token is None:
            return read(), False
        engine, generations = token
        key = (generations, settings_key)
        with self._lock:
            self._bind(engine)
            if self._load is not None and self._load[0] == key:
                self.load_hits += 1
                return self._load[1], True
        load = read()
        with self._lock:
            self.loads += 1
            if self._engine is not None and self._engine() is engine:
                self._load = (key, load)
        return load, False

    # -- pages --------------------------------------------------------------------------------

    def page(
        self, factory: sessionmaker[Session], page_key: tuple[object, ...]
    ) -> tuple[tuple[object, ...] | None, dict[str, Any] | None]:
        """(the full key to remember a result under, or None; the remembered result, checked
        against its files' identities now, or None)."""

        token = self.generations(factory, PAGE_GENERATIONS)
        if token is None:
            return None, None
        engine, generations = token
        key = (generations, *page_key)
        with self._lock:
            self._bind(engine)
            found = self._pages.get(key)
            if found is not None:
                self._pages.move_to_end(key)
        if found is None:
            with self._lock:
                self.page_misses += 1
            return key, None
        paths = list(found.files)
        if identities_now(paths) != dict(found.files):
            with self._lock:
                self._pages.pop(key, None)
                self.page_misses += 1
            return key, None
        with self._lock:
            self.page_hits += 1
        return key, copy.deepcopy(dict(found.result))

    def remember_page(
        self,
        factory: sessionmaker[Session],
        key: tuple[object, ...] | None,
        result: Mapping[str, Any],
        files: Mapping[str, FileIdentity | None],
    ) -> bool:
        """Keep ``result`` when the files it read still have the identity they had before (a
        file changed during the comparison: not kept). Returns whether it was kept."""

        if key is None:
            return False
        engine = _engine_of(factory)
        if dict(files) and identities_now(list(files)) != dict(files):
            return False
        with self._lock:
            if engine is None or self._engine is None or self._engine() is not engine:
                return False
            self._pages[key] = _Page(copy.deepcopy(dict(result)), dict(files))
            self._pages.move_to_end(key)
            while len(self._pages) > PAGES_KEPT:
                self._pages.popitem(last=False)
        return True

    def forget_pages(self) -> None:
        """Forget the remembered pages (the library read stays)."""

        with self._lock:
            self._pages.clear()

    def clear(self) -> None:
        with self._lock:
            self._engine = None
            self._load = None
            self._pages.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._pages) + int(self._load is not None)


# The process's remembered comparisons (library.duplicates.audit, the desktop's Compare copies).
AUDIT_MEMORY: Final = AuditMemory()


def forget_audit_pages() -> None:
    """Forget the remembered pages only (tests that change code between two comparisons)."""

    AUDIT_MEMORY.forget_pages()


def clear_audit_memory() -> None:
    """Forget every remembered comparison (tests, measurements: as after a restart)."""

    AUDIT_MEMORY.clear()


__all__ = [
    "AUDIT_MEMORY",
    "LOAD_GENERATIONS",
    "PAGE_GENERATIONS",
    "AuditMemory",
    "LibraryLoad",
    "clear_audit_memory",
    "forget_audit_pages",
    "identities_now",
]
