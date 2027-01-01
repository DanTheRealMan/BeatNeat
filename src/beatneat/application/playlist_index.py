"""The playlist index: which library playlists name which tracks (0.8.61).

A rename or move Apply carries the entries of every local playlist (M3U, M3U8) that names the
file. Finding those playlists listed every folder of every library root, one at a time, with
four requests a folder, and read every playlist: 25,263 folders of a network share
took 339 s (11.1 ms a folder, measured read-only on 2026-11-27), on every rename Apply.

The index keeps, for every library folder, its subfolders, its playlists and its **stamp** (file
ID, write time and change time, ``filesystem/folder_listing``); and for every playlist, its stamp
and the keys of the tracks it names, read exactly as the carry reads them
(``domain/playlist_files.playlist_entry_keys``). A search then:

1. **Checks every folder** (:meth:`PlaylistIndex.search`), ``lanes`` at once (Network share:
   files read at once). Each folder is asked for its own stamp, one request. A folder whose stamp
   is the one the index has, settled, holds the subfolders and playlists the index lists (adding,
   removing or renaming an entry changes a folder's write and change times; a copy tool that puts
   the write time back still changes the change time), so it is not listed. Any other folder is
   listed. Each playlist is asked for its stamp too, and a new or changed one is read. A folder's
   entry in its parent's listing is not trusted as its stamp by an Apply's checks: on NTFS it
   kept the old times a minute after a file was added to the folder (measured 2026-11-27).
2. **Looks up the changed tracks**: the playlists whose entries name a changed file (any
   spelling the carry matches, and a mapped drive and its network path as one), plus every
   playlist the carry would report without matching (one it cannot read, a ``file:`` entry for
   the file, a network entry with the file's name).
3. **Yields only those**, in the order and with the folder problems of the full walk
   (``playlist_file_updates._playlist_paths``), so the carry reads their current bytes and
   decides every edit as before. The index only narrows which files are read: it never decides
   a carry.

A playlist added since the last search is in a folder whose stamp changed, so that folder is
listed and the playlist found. A folder or playlist whose stamp is younger than
:data:`SETTLE_SECONDS` when it is read is listed or read again next time (two changes within a
timestamp's resolution share a stamp; the window also covers a share whose clock runs behind).

**The full listing.** When the index is empty, or its last full listing is older than List every
folder again after (``playlist_index_full_listing_days``), the search lists every folder and
reads every playlist; it takes the stamps from the listings (an older bound on NTFS), so the next
search asks each folder again. A completed scan does a due full listing itself
(``ScanService``), so the next Apply does not. With Use the playlist index off, every search
lists every folder and reads every playlist, and nothing is kept.

**Storage.** The index is a cache beside the database (``<database>.playlist-index.sqlite3``):
every process can keep it, including a read-only window, and it is checked against the folders
at every search, so a stale file only costs listings. A database restore never brings an old
index back, and a broken file is replaced. An in-memory database keeps the index in memory.

**Pause and Cancel.** ``paused()`` stops the search between two answers and keeps what it has
checked (:class:`PlaylistSearchPaused`; a paused full listing continues where it stopped);
``cancelled()`` stops it and keeps nothing (``PlaylistReviewStopped``).

**Whole checks and the moving songs' folders (0.8.64).** A search that checks every folder is a
*whole check*; the index remembers when the last complete one began (``whole_check_ns``). With
Check for new playlists (``playlist_index_check_mode``) other than Before each Apply, an Apply's
search (``targeted``) checks only the folders on each moving song's path, its folder and every
folder above it up to its library root, exactly as above (a stamp request each, a listing when
it changed), and uses the index for the rest, while the last whole check is younger than
:data:`WHOLE_CHECK_FRESH_SECONDS`; otherwise it runs the whole check first. While an Apply waits
on a whole check that has a previous one to fall back on, ``skip()`` ends it (what it checked is
kept) and the search checks the moving songs' folders instead (``SearchFacts.skipped``). The
background checks (``application/playlist_check.py``) call :meth:`PlaylistIndex.refresh` with
``background=True``: they step aside (as a pause) while an Apply in this process waits for the
index, or one in another process asks them to.

**Which stamps a check trusts (0.8.64).** A background whole check (scheduled, after a scan, or
asked for in Settings or by ``library.playlists.check.start``) takes each folder's stamp from its
parent's listing: it lists every folder the index knows subfolders in, and asks only a root and
the playlists of a folder it did not list. On the same share that is 6,821 listings instead
of 25,264 stamp requests, 4.4 s against 17-18 s (measured read-only, 2026-12-03). A parent's
listing can lag a very recent change of a subfolder (about 2 s over an SMB share on NTFS, a
minute or more on local NTFS): such a change is found by a later whole check (at the latest the
weekly full listing, which lists every folder itself), a stamp younger than
:data:`SETTLE_SECONDS` is checked again anyway, and a move is caught up from History. An
Apply's checks never trust a listing: the moving songs' own folders, and a whole check an Apply
waits on (Before each Apply, or a last check older than 24 hours), ask each folder for its own
stamp.

**One whole check at a time.** Every process of one database shares the cache file, so a whole
check claims it in the file's ``meta`` table (an owner and a lease of :data:`_CLAIM_SECONDS`,
renewed while it runs; a process that ends lets it lapse). A background check that finds another
claim does not run (:class:`PlaylistCheckBusy`); an Apply asks the holder to step aside and waits,
then uses that check when it is recent enough.

**Playlists to catch up (0.8.64).** A rename or move with the old place in an indexed playlist
is carried at its Apply (that playlist then names the new place); only a playlist the index did
not know yet, outside the moving songs' folders, can be left naming the old place. So:

* **The record of moves.** Every save of the index after a check (complete, paused, skipped, or
  an Apply's check of the moving songs' folders) asks the library's History of moved files
  (``inventory_path_history``, through ``moves_since``) for the moves since it last asked, at
  the save, and adds them to its record of moves (``catch_up_moves``: old place, current place
  and the History row it was looked up through). It reads every page History gives at that save
  (review fix: the playlists the save adds are compared with all of them). A new index, or one
  whose cache file was lost, looks up the moves of the last two weeks again
  (``playlist_catch_up.RECOVER_DAYS``); a cache of another format starts again with nothing it
  found before.
* **The finding.** Every entry the save adds to a playlist (a playlist new to the index, or a
  line it did not have) is compared with the whole record; one that names an old place lists
  its playlist (``catch_up``), for ``application/playlist_catch_up.py`` to preview and carry on
  request. A listed playlist keeps every old place it still names; one it no longer names leaves
  it. Entries saved when History could not be read wait for the next save that reads it
  (``catch_up_unmatched``).
* **How long a move is kept (review fix).** A playlist can reach the index late: a parent's
  listing lagged, a folder was made or renamed after its parent was listed, a folder could not
  be read, a check was paused. A move therefore stays in the record until two whole checks that
  saw every folder have finished since it was looked up (a fresh full listing, or a check that
  asked each folder for its stamp, with no folder it could not look in): the first saw every
  playlist that existed when it began, the second every one made while the first ran
  (``catch_up_floor`` is where the last such check began). At most :data:`_MAX_CATCH_UP_MOVES`
  are kept, the newest. Known limit: past that many moves in a short time (a very large move),
  the oldest go, and a playlist the index had not found yet that names one of their old places
  is not listed. Check for new playlists now after a large move finds new playlists while the
  moves are kept.
* **Left on purpose.** Leave unchanged, and a catch-up's Undo, keep the old places those
  playlists name with the move each was left for (``catch_up_left_moves``: the History row that
  move was looked up through): they are not listed for that move again while it is kept. A
  later move from the same place lists them again (review fix).

**BeatNeat's own changes (0.9.10).** A playlist that BeatNeat wrote names other files than the index
knows, and it can be in a folder that the check for the next moving songs doesn't ask. What
publishes a playlist therefore notes it (:func:`playlist_written`), in the cache file, for every
process. The next check of any kind reads it again, wherever it is.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import queue
import threading
import time
import weakref
import zlib
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from beatneat.audio.media import is_library_directory_name
from beatneat.domain.playlist_files import (
    IMPORT_SUFFIXES,
    OTHER_PLAYLISTS,
    PLAYLIST_SUFFIXES,
    PlaylistEntryKeys,
    playlist_change_keys,
    playlist_entry_keys,
)
from beatneat.domain.scope import ScanRoot
from beatneat.filesystem.folder_listing import ListedEntry, list_folder, stat_entry
from beatneat.filesystem.path_identity import drive_spelling

if TYPE_CHECKING:
    from beatneat.application.kodi_playlists import KodiPlaylistSource
    from beatneat.application.playlist_file_updates import PlaylistProblem
    from beatneat.db.engine import SessionFactory

_LOGGER = logging.getLogger(__name__)

# A stamp younger than this when it is read is not trusted next time (seconds). Two changes of a
# folder within one tick of its file system's clock share a write time; five minutes also covers
# a share whose clock runs a little behind this computer's.
SETTLE_SECONDS: Final = 300
DEFAULT_FULL_LISTING_DAYS: Final = 7
# 0.8.64: an Apply outside Before each Apply uses the index for the rest of the library while
# the last whole check is younger than this; an older one (or none) makes it check everything.
WHOLE_CHECK_FRESH_SECONDS: Final = 24 * 3600
# 0.8.64: a whole check's claim of the cache file lasts this long unless renewed (seconds).
_CLAIM_SECONDS: Final = 60
_CLAIM_RENEW_SECONDS: Final = 10
_CLAIM_WAIT_SECONDS: Final = 0.25
# The most moved files the record of moves keeps (the newest; see the module).
_MAX_CATCH_UP_MOVES: Final = 50_000
# 0.8.64 (review fix): the most pages of History's moves one save reads (the rest are compared
# at the next save).
_MAX_HISTORY_PAGES: Final = 8
# The rules the entry keys follow: a different value makes every playlist read again.
_RULES_VERSION: Final = 1
_FORMAT_VERSION: Final = 2
_PLAYLIST_ENDINGS: Final = tuple(PLAYLIST_SUFFIXES | IMPORT_SUFFIXES | OTHER_PLAYLISTS)
_POLL_SECONDS: Final = 0.1
_PROGRESS_SECONDS: Final = 0.1
_NS: Final = 1_000_000_000
# Taking a playlist's lines apart is Python's own work, without the disk: eight lanes at it together
# end no sooner, and the window's thread waited 0.3 to 0.5 s among them for its turn.
_ONE_TAKES_LINES_APART = threading.Lock()
# What a paused search says (the desktop tells a pause from a failure by it).
PAUSED_MESSAGE: Final = "The playlist search was paused."

type Stamp = tuple[int, int, int, int]
type Lister = Callable[[str], list[ListedEntry]]
type Stat = Callable[[str], ListedEntry]
type Reader = Callable[[str], PlaylistEntryKeys | None]
type SearchProgress = Callable[[int, int | None], None]


class PlaylistSearchPaused(Exception):
    """Pause stopped the playlist search; what it had checked is kept (see the module). The
    caller's ``PlaylistReviewStopped`` handlers do not catch it: a pause is not a cancel."""


class PlaylistCheckBusy(Exception):
    """0.8.64: another BeatNeat process checks the whole library now (a background check does
    not run beside it)."""


class _WholeCheckSkipped(Exception):
    """0.8.64: Skip ended the whole check an Apply waited on (what it checked is kept)."""


type MovesSince = Callable[[int | None], tuple[int | None, dict[str, str]]]


@dataclass(frozen=True, slots=True)
class FolderRecord:
    """One library folder as the index knows it."""

    path: str
    stamp: Stamp | None
    settled: bool
    subfolders: tuple[str, ...]
    playlists: tuple[str, ...]
    parent: str | None = None
    checked_ns: int = 0

    @property
    def quiet(self) -> bool:
        """No subfolders and no playlists: while its stamp holds, it needs no listing."""

        return not self.subfolders and not self.playlists


@dataclass(frozen=True, slots=True)
class PlaylistRecord:
    """One playlist file as the index knows it (``keys`` None: it could not be read)."""

    path: str
    stamp: Stamp
    settled: bool
    keys: PlaylistEntryKeys | None
    checked_ns: int = 0


@dataclass(frozen=True, slots=True)
class KnownPlaylists:
    """0.9.8: what the index's last check found about some changed files, read without listing a
    folder or reading a playlist (:meth:`PlaylistIndex.known_playlists`). ``checked_ns``: when
    that check began (None: no check has looked at every folder yet); ``naming``: the paths of
    the playlists that name a changed file; ``unreadable``: of those it could not read;
    ``unclear`` (0.9.9): of those that may name one in a form no change can follow; ``busy``:
    a search held the index, so nothing was read."""

    checked_ns: int | None
    naming: tuple[str, ...] = ()
    unreadable: tuple[str, ...] = ()
    busy: bool = False
    unclear: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CatchUpRecord:
    """0.8.64: a playlist a whole check read new or changed that still names moved files' old
    places (``old_paths``, as History recorded them)."""

    path: str
    old_paths: tuple[str, ...]
    found_ns: int


@dataclass(frozen=True, slots=True)
class SearchFacts:
    """What the last search did, for its report and the measurements."""

    folders_checked: int = 0
    folders_listed: int = 0
    folders_known: int = 0
    playlists_read: int = 0
    playlists_known: int = 0
    full_listing: bool = False
    used_index: bool = True
    seconds: float = 0.0
    # 0.8.64: the search checked only the moving songs' folders; Skip ended a whole check first;
    # when the whole check the search relied on began (None: never).
    targeted: bool = False
    skipped: bool = False
    whole_check_ns: int | None = None


@dataclass(slots=True)
class _State:
    folders: dict[str, FolderRecord] = field(default_factory=dict)
    playlists: dict[str, PlaylistRecord] = field(default_factory=dict)
    full_listing_ns: int | None = None
    # A full listing that was paused: when it began (its folders checked since then are not
    # listed again when it continues).
    full_pass_ns: int | None = None
    # 0.8.64: when the last complete whole check began (None: never, or an older index file).
    whole_check_ns: int | None = None
    # 0.8.64: the last History row of a moved file the index looked for, and the playlists that
    # still name a moved file's old place.
    catch_up_sequence: int | None = None
    catch_up: dict[str, CatchUpRecord] = field(default_factory=dict)
    # 0.8.64 (review fix): the record of moves (old place: current place and the History row it
    # was looked up through), kept until two checks that saw every folder have finished since;
    # where the last such check began (its History row); the old places a playlist was left
    # naming on purpose (Leave unchanged, Undo), each with the History row of the move it was
    # left for; and the entries of playlists saved while History could not be read (or not
    # every page of it), compared at the next save that reads it. See the module.
    catch_up_moves: dict[str, tuple[str, int]] = field(default_factory=dict)
    catch_up_floor: int | None = None
    catch_up_left: dict[str, frozenset[tuple[str, int]]] = field(default_factory=dict)
    catch_up_unmatched: dict[str, frozenset[str]] = field(default_factory=dict)


def folder_key(path: str) -> str:
    """A folder's or file's key: a network path under a mapped drive as the drive's, then the
    case and separators normalized (a mapped drive and its network path are one folder)."""

    return os.path.normcase(os.path.normpath(drive_spelling(path)))


def folder_progress(done: int, total: int | None, *, pending: bool) -> tuple[int, int | None]:
    """Folder enumeration may end before the last playlist was checked."""
    return done, None if pending and total is not None and done >= total else total


def progress_words(done: int, total: int | None) -> str:
    """A search's progress in plain words: "1,234 of 25,263 folders checked · 5 %"
    ("Counting… 1,234 folders so far" while the first search counts them)."""

    if total is None:
        return f"Counting… {max(0, done):,} folder{'' if done == 1 else 's'} so far"
    percent = 100 if total <= 0 or done >= total else max(0, min(99, round(100 * done / total)))
    return f"{max(0, done):,} of {max(0, total):,} folders checked · {percent} %"


def _lookup_key(path_key: str) -> str:
    """The carry's path key with a mapped drive's network spelling as the drive's: the index
    finds a playlist under either spelling, and the carry then decides as always."""

    if not path_key.startswith(("\\\\", "//")):
        return path_key
    return os.path.normcase(drive_spelling(path_key))


def _newest_ns(stamp: Stamp | None) -> int:
    return 0 if stamp is None else max(stamp[2], stamp[3])


def _settled(stamp: Stamp | None, now_ns: int) -> bool:
    return stamp is None or _newest_ns(stamp) < now_ns - SETTLE_SECONDS * _NS


def _is_playlist(entry: ListedEntry) -> bool:
    name = entry.name
    return (
        entry.is_file
        and not entry.is_link
        and name.casefold().endswith(_PLAYLIST_ENDINGS)
        and Path(name).suffix.casefold() in _PLAYLIST_ENDINGS
    )


def _is_subfolder(entry: ListedEntry) -> bool:
    return (
        entry.is_dir
        and not entry.is_link
        and is_library_directory_name(entry.name, include_hidden=True)
    )


def read_playlist_keys(path: str) -> PlaylistEntryKeys | None:
    """A playlist's entry keys from its current bytes (None: not a supported playlist; keys
    that are not readable: it could not be read within the per-file limit)."""

    from beatneat.application.companion_files import CompanionFileError
    from beatneat.application.metadata_mutation import MetadataMutationError
    from beatneat.application.playlist_file_updates import MAX_PLAYLIST_BYTES
    from beatneat.application.plex_nfo_planning import read_sidecar_file

    try:
        _snapshot, data = read_sidecar_file(Path(path), maximum_bytes=MAX_PLAYLIST_BYTES)
    except (CompanionFileError, MetadataMutationError, OSError):
        return PlaylistEntryKeys(readable=False)
    with _ONE_TAKES_LINES_APART:
        return playlist_entry_keys(Path(path), data)


# -- the lanes -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Task:
    """One lane's work: a root's checks, a folder's stamp (and listing when it changed), or a
    playlist's stamp (and entries when it changed)."""

    kind: str  # "root", "folder" or "playlist"
    key: str
    path: str
    known: Stamp | None = None
    trusted: bool = False
    listed: Stamp | None = None
    full: bool = False
    # 0.8.64: the index knows subfolders in it (a check by listings lists it for their stamps).
    parent: bool = False


@dataclass(frozen=True, slots=True)
class _FolderAnswer:
    stamp: Stamp | None
    is_folder: bool = True
    entries: list[ListedEntry] | None = None


@dataclass(frozen=True, slots=True)
class _PlaylistAnswer:
    stamp: Stamp | None
    keys: PlaylistEntryKeys | None = None
    unchanged: bool = False


class _Lanes:
    """``count`` daemon threads that ask the share; the caller's thread keeps the index. A
    search that stops leaves a lane stuck in a network call behind: it holds no lock and its
    answer is dropped."""

    def __init__(self, count: int, work: Callable[[_Task], object]) -> None:
        self._tasks: queue.SimpleQueue[_Task | None] = queue.SimpleQueue()
        self.results: queue.SimpleQueue[tuple[_Task, object]] = queue.SimpleQueue()
        self._work = work
        self._stopped = threading.Event()
        self._threads = [
            threading.Thread(target=self._run, name=f"playlist-index-{index}", daemon=True)
            for index in range(max(1, count))
        ]
        for thread in self._threads:
            thread.start()

    def submit(self, task: _Task) -> None:
        self._tasks.put(task)

    def _run(self) -> None:
        while True:
            task = self._tasks.get()
            if task is None or self._stopped.is_set():
                return
            try:
                from beatneat.application.parallel_work import read_slot

                with read_slot():
                    if self._stopped.is_set():
                        return
                    outcome: object = self._work(task)
            except Exception as exc:
                outcome = exc
            if self._stopped.is_set():
                return
            self.results.put((task, outcome))

    def close(self) -> None:
        self._stopped.set()
        for _ in self._threads:
            self._tasks.put(None)


# -- one search's check of the folders ------------------------------------------------------------


class _Check:
    """One search's check of every folder under the roots (see the module, step 1).

    Each folder is asked for its own stamp (``stat``). A folder the index knows with that stamp,
    settled, has the subfolders and playlists the index lists: its subfolders and playlists are
    checked in turn and it is not listed. Any other folder is listed. A playlist the index knows
    with the stamp it has now keeps its keys; any other is read. A full listing lists every
    folder and reads every playlist, and takes their stamps from the listings (an older bound,
    see ``filesystem/folder_listing``): the next search asks each one again.

    0.8.64: a check by listings (``listing_stamps``, the background whole checks) takes each
    folder's and playlist's stamp from its parent's listing instead of asking it, and lists every
    folder the index knows subfolders in (one listing gives all their stamps); a root, and a
    playlist in a folder it did not list, is still asked. See the module."""

    def __init__(
        self,
        previous: _State,
        roots: list[ScanRoot],
        *,
        full: bool,
        full_since: int | None,
        read_playlists: bool,
        lanes: int,
        lister: Lister,
        stat: Stat,
        reader: Reader,
        cancelled: Callable[[], bool] | None,
        paused: Callable[[], bool] | None,
        progress: SearchProgress | None,
        estimate: int | None,
        clock_ns: Callable[[], int],
        targets: frozenset[str] | None = None,
        skip: Callable[[], bool] | None = None,
        heartbeat: Callable[[], None] | None = None,
        listing_stamps: bool = False,
        written: Mapping[str, str],
    ) -> None:
        self.previous = previous
        # 0.9.10: the playlists BeatNeat wrote since a check read them (key, mark).
        self.written = written
        self.listing_stamps = listing_stamps
        # 0.8.64: the only folders below the roots this check enters (None: every folder).
        self.targets = targets
        self.skip = skip
        self.heartbeat = heartbeat
        # The playlists read new or changed (their entries readable).
        self.read_keys: set[str] = set()
        self.roots = roots
        self.full = full
        self.full_since = full_since
        self.read_playlists = read_playlists
        self.lanes_count = lanes
        self.lister = lister
        self.stat = stat
        self.reader = reader
        self.cancelled = cancelled
        self.paused = paused
        self.progress = progress
        self.clock_ns = clock_ns
        # The folders checked (listed or found unchanged), their parents, and the playlists.
        self.folders: dict[str, FolderRecord] = {}
        self.playlists: dict[str, PlaylistRecord] = {}
        self.failed: dict[str, BaseException] = {}
        self.root_problems: dict[str, BaseException] = {}
        self.not_folders: set[str] = set()
        self._parents: dict[str, str] = {}
        self._listed_children: dict[str, dict[str, Stamp]] = {}
        self._scheduled: dict[str, bool] = {}
        self._recursive: dict[str, bool] = {}
        self._expanded: set[str] = set()
        self._outstanding = 0
        self.folders_checked = 0
        self.folders_listed = 0
        self.playlists_read = 0
        self._planned = estimate if estimate is not None else self._planned_folders()
        self._reported_at = 0.0
        self._lanes: _Lanes | None = None

    def _planned_folders(self) -> int | None:
        return len(self.previous.folders) or None

    def run(self) -> None:
        self._lanes = _Lanes(self.lanes_count, self._work)
        try:
            seen: set[str] = set()
            for root in self.roots:
                path = os.fspath(root.path.absolute())
                key = folder_key(path)
                if key in seen:
                    continue
                seen.add(key)
                self._submit(_Task("root", key, path))
            folders = tuple(seen)
            for key in self.written if self.targets is not None else ():
                if key in self.previous.playlists and _under_any(key, folders):
                    self._reach_playlist(self.previous.playlists[key].path, listed=None)
            self._report(force=True)
            while self._outstanding:
                self._check_stop()
                if self.heartbeat is not None:
                    self.heartbeat()
                try:
                    task, outcome = self._lanes.results.get(timeout=_POLL_SECONDS)
                except queue.Empty:
                    continue
                self._outstanding -= 1
                self._handle(task, outcome)
                self._report()
            self._report(force=True)
        finally:
            self._lanes.close()

    def _submit(self, task: _Task) -> None:
        if self._lanes is None:
            raise RuntimeError("The playlist search has no lanes.")
        self._outstanding += 1
        self._lanes.submit(task)

    def _check_stop(self) -> None:
        from beatneat.application.playlist_file_updates import PlaylistReviewStopped

        if self.cancelled is not None and self.cancelled():
            raise PlaylistReviewStopped("The playlist search was cancelled.")
        if self.paused is not None and self.paused():
            raise PlaylistSearchPaused(PAUSED_MESSAGE)
        if self.skip is not None and self.skip():
            raise _WholeCheckSkipped()

    # -- the lanes' work ---------------------------------------------------------------------------
    def _work(self, task: _Task) -> object:
        if task.kind == "root":
            return _verify_root(Path(task.path))
        if task.kind == "folder":
            return self._check_folder(task)
        return self._check_playlist(task)

    def _check_folder(self, task: _Task) -> _FolderAnswer:
        if task.full and task.listed is not None:
            return _FolderAnswer(task.listed, True, self.lister(task.path))
        if self.listing_stamps and task.listed is not None:
            # 0.8.64: its stamp as its parent's listing gave it (no request of its own).
            stamp = task.listed
        else:
            own = self.stat(task.path)
            if not own.is_dir or own.is_link:
                return _FolderAnswer(own.stamp, is_folder=False)
            stamp = own.stamp
        unchanged = not task.full and task.trusted and task.known == stamp
        if unchanged and not (self.listing_stamps and task.parent):
            return _FolderAnswer(stamp)
        return _FolderAnswer(stamp, True, self.lister(task.path))

    def _check_playlist(self, task: _Task) -> _PlaylistAnswer:
        if task.full and task.listed is not None:
            stamp = task.listed
        elif self.listing_stamps and task.listed is not None:
            stamp = task.listed
            if task.trusted and task.known == stamp:
                return _PlaylistAnswer(stamp, unchanged=True)
        else:
            own = self.stat(task.path)
            stamp = own.stamp
            if not task.full and task.trusted and task.known == stamp:
                return _PlaylistAnswer(stamp, unchanged=True)
        # Keep other formats visible without feeding them into M3U repair or rewrite plans.
        if not self.read_playlists or Path(task.path).suffix.casefold() not in PLAYLIST_SUFFIXES:
            return _PlaylistAnswer(stamp)
        report_file = getattr(self.progress, "checking_file", None)
        if report_file is not None:
            report_file(Path(task.path).name)
        return _PlaylistAnswer(stamp, self.reader(task.path))

    # -- the answers -------------------------------------------------------------------------------
    def _handle(self, task: _Task, outcome: object) -> None:
        if task.kind == "root":
            self._handle_root(task, outcome)
        elif task.kind == "folder":
            self._handle_folder(task, outcome)
        else:
            self._handle_playlist(task, outcome)

    def _handle_root(self, task: _Task, outcome: object) -> None:
        if isinstance(outcome, BaseException):
            self.root_problems.setdefault(task.key, outcome)
            return
        if outcome is False:
            self.not_folders.add(task.key)
            return
        recursive = any(
            root.recursive
            for root in self.roots
            if folder_key(os.fspath(root.path.absolute())) == task.key
        )
        self._reach(task.key, task.path, recursive=recursive, listed=None)

    def _full_for(self, checked_ns: int | None) -> bool:
        """Whether this full listing lists an entry: always, unless the listing continues a
        paused one that already checked it."""

        return self.full and not (
            checked_ns is not None and self.full_since is not None and checked_ns >= self.full_since
        )

    def _reach(self, key: str, path: str, *, recursive: bool, listed: Stamp | None) -> None:
        """A folder the check must cover (a root, or a subfolder of a checked folder)."""

        if key in self.folders:
            if recursive and not self._recursive.get(key):
                self._recursive[key] = True
                self._expand(key)
            return
        if key in self._scheduled:
            self._scheduled[key] = self._scheduled[key] or recursive
            return
        self._scheduled[key] = recursive
        known = self.previous.folders.get(key)
        self._submit(
            _Task(
                "folder",
                key,
                path,
                known=None if known is None else known.stamp,
                trusted=known is not None and known.settled,
                listed=listed,
                full=self._full_for(None if known is None else known.checked_ns),
                parent=known is not None and bool(known.subfolders),
            )
        )

    def _handle_folder(self, task: _Task, outcome: object) -> None:
        recursive = self._scheduled.pop(task.key, False)
        self.folders_checked += 1
        if isinstance(outcome, BaseException):
            self.failed[task.key] = outcome
            return
        if not isinstance(outcome, _FolderAnswer):
            return
        if not outcome.is_folder:
            # Replaced by a link or a file since its parent was checked: it holds nothing the
            # walk would enter.
            return
        now = self.clock_ns()
        parent = self._parents.get(task.key)
        if outcome.entries is None:
            known = self.previous.folders[task.key]
            record = replace(known, path=task.path, parent=parent or known.parent, checked_ns=now)
            self.folders[task.key] = record
            self._recursive[task.key] = recursive
            for name in record.playlists:
                self._reach_playlist(os.path.join(task.path, name), listed=None)
            if recursive:
                self._expand(task.key)
            return
        self.folders_listed += 1
        subfolders = sorted(
            (entry for entry in outcome.entries if _is_subfolder(entry)), key=lambda e: e.name
        )
        playlists = sorted(
            (entry for entry in outcome.entries if _is_playlist(entry)), key=lambda e: e.name
        )
        self.folders[task.key] = FolderRecord(
            path=task.path,
            stamp=outcome.stamp,
            settled=_settled(outcome.stamp, now),
            subfolders=tuple(entry.name for entry in subfolders),
            playlists=tuple(entry.name for entry in playlists),
            parent=parent,
            checked_ns=now,
        )
        self._recursive[task.key] = recursive
        self._listed_children[task.key] = {entry.name: entry.stamp for entry in subfolders}
        for entry in playlists:
            self._reach_playlist(os.path.join(task.path, entry.name), listed=entry.stamp)
        if recursive:
            self._expand(task.key)

    def _expand(self, key: str) -> None:
        if key in self._expanded:
            return
        self._expanded.add(key)
        record = self.folders[key]
        listed = self._listed_children.pop(key, {})
        for name in record.subfolders:
            path = os.path.join(record.path, name)
            child = folder_key(path)
            if self.targets is not None and child not in self.targets:
                continue
            self._parents[child] = key
            self._reach(child, path, recursive=True, listed=listed.get(name))

    def _reach_playlist(self, path: str, *, listed: Stamp | None) -> None:
        key = folder_key(path)
        if key in self.playlists:
            return
        known = self.previous.playlists.get(key)
        if key in self.written:
            known = listed = None
        self.playlists[key] = PlaylistRecord(path, (0, 0, 0, 0), False, None)
        self._submit(
            _Task(
                "playlist",
                key,
                path,
                known=None if known is None else known.stamp,
                trusted=known is not None and known.settled and known.keys is not None,
                listed=listed,
                full=self._full_for(None if known is None else known.checked_ns),
            )
        )

    def _handle_playlist(self, task: _Task, outcome: object) -> None:
        if isinstance(outcome, FileNotFoundError):
            # Removed since its folder was checked: the folder's next stamp tells.
            self.playlists.pop(task.key, None)
            return
        if isinstance(outcome, BaseException) or not isinstance(outcome, _PlaylistAnswer):
            self.playlists[task.key] = PlaylistRecord(
                task.path, (0, 0, 0, 0), False, PlaylistEntryKeys(readable=False)
            )
            return
        stamp = outcome.stamp or (0, 0, 0, 0)
        now = self.clock_ns()
        if outcome.unchanged:
            known = self.previous.playlists[task.key]
            self.playlists[task.key] = replace(known, path=task.path, checked_ns=now)
            return
        if self.read_playlists:
            self.playlists_read += 1
            if outcome.keys is not None and outcome.keys.readable:
                self.read_keys.add(task.key)
        self.playlists[task.key] = PlaylistRecord(
            task.path, stamp, _settled(stamp, now), outcome.keys, now
        )

    def _report(self, *, force: bool = False) -> None:
        if self.progress is None:
            return
        now = time.monotonic()
        if not force and now - self._reported_at < _PROGRESS_SECONDS:
            return
        self._reported_at = now
        known = self.folders_checked + len(self._scheduled)
        total = None if self._planned is None else max(self._planned, known)
        if not self._outstanding:
            total = self.folders_checked
        self.progress(
            *folder_progress(self.folders_checked, total, pending=bool(self._outstanding))
        )

    # -- the result ----------------------------------------------------------------------------
    def merged(self, *, complete: bool) -> _State:
        """The index after this check: complete, every folder it reached (a folder it could not
        check keeps what was known below it); paused, the previous index with what it checked."""

        folders = {} if complete else dict(self.previous.folders)
        playlists = {} if complete else dict(self.previous.playlists)
        if complete:
            kept_below = tuple(self.failed) + tuple(self.root_problems)
            if kept_below:
                folders.update(
                    (key, record)
                    for key, record in self.previous.folders.items()
                    if _under_any(key, kept_below)
                )
                playlists.update(
                    (key, record)
                    for key, record in self.previous.playlists.items()
                    if _under_any(key, kept_below)
                )
        folders.update(
            (key, record if record.parent else replace(record, parent=self._parents.get(key)))
            for key, record in self.folders.items()
        )
        playlists.update(
            (key, record)
            for key, record in self.playlists.items()
            if record.stamp != (0, 0, 0, 0)
            or (record.keys is not None and not record.keys.readable)
        )
        pass_ns = None if complete else self.full_since if self.full else self.previous.full_pass_ns
        previous = self.previous
        return _State(
            folders,
            playlists,
            previous.full_listing_ns,
            pass_ns,
            previous.whole_check_ns,
            previous.catch_up_sequence,
            dict(previous.catch_up),
            catch_up_moves=dict(previous.catch_up_moves),
            catch_up_floor=previous.catch_up_floor,
            catch_up_left=dict(previous.catch_up_left),
            catch_up_unmatched=dict(previous.catch_up_unmatched),
        )

    def saw_every_folder(self, *, began_ns: int) -> bool:
        """0.8.64 (review fix): whether this completed whole check saw every folder as it was
        when it began: a fresh full listing, or a check that asked each folder for its own
        stamp, with no folder or root it could not look in. A parent's listing can lag a
        subfolder's change (see the module), so a check by listings is not one."""

        if self.failed or self.root_problems:
            return False
        fresh_full = self.full and self.full_since == began_ns
        return fresh_full or not self.listing_stamps

    def parent_of(self, key: str, state: _State) -> str | None:
        record = state.folders.get(key)
        if record is not None and record.parent is not None:
            return record.parent
        return self._parents.get(key)


def _under_any(key: str, folders: tuple[str, ...]) -> bool:
    return any(key == folder or key.startswith(folder.rstrip("\\/") + os.sep) for folder in folders)


def _verify_root(root: Path) -> bool:
    """A root's own checks, as the walk does them: True to check it, False when it is not a
    folder; raises what the walk reports."""

    import stat as stat_module

    from beatneat.application.metadata_mutation import _assert_no_reparse_components

    _assert_no_reparse_components(root)
    try:
        info = os.lstat(root)
    except FileNotFoundError:
        return True  # the check meets it and reports it as the walk does
    return stat_module.S_ISDIR(info.st_mode)


# -- the index -----------------------------------------------------------------------------------


class PlaylistIndex:
    """The index of one database's library playlists (see the module)."""

    def __init__(
        self,
        store: _Store | None = None,
        *,
        lister: Lister = list_folder,
        stat: Stat = stat_entry,
        reader: Reader = read_playlist_keys,
        clock_ns: Callable[[], int] = time.time_ns,
        estimate_folders: Callable[[], int | None] | None = None,
        moves_since: MovesSince | None = None,
    ) -> None:
        self._store = store
        # 0.8.64: the library's moved files since a History row (``application/playlist_catch_up``).
        self._moves_since = moves_since
        # 0.8.64: Applies of this process waiting for (or holding) the index; a background
        # check steps aside for them. The owner names this process's claim in the cache file.
        self._waiting = 0
        self._waiting_lock = threading.Lock()
        self._owner = f"{os.getpid()}:{id(self):x}"
        self._claimed_ns = 0
        self._yield_polled = 0.0
        self._yield_seen = False
        self.last_apply_search: SearchFacts | None = None
        self._lister = lister
        self._stat = stat
        self._reader = reader
        self._clock_ns = clock_ns
        self._estimate_folders = estimate_folders
        self._lock = threading.Lock()
        self._state = _State()
        # 0.8.64 (review fix): what the cache file holds (the last state loaded or saved): the
        # next save writes every change since it, so a save that failed is not forgotten.
        self._persisted = _State()
        self._loaded_generation: int | None = None
        self._reverse: _Reverse | None = None
        self.last_search = SearchFacts()

    def close(self) -> None:
        """Close the cache file's connection (it reopens on the next search)."""

        with self._lock:
            if self._store is not None:
                self._store.close()

    @property
    def folder_count(self) -> int:
        return len(self._state.folders)

    @property
    def playlist_count(self) -> int:
        return len(self._state.playlists)

    @property
    def full_listing_ns(self) -> int | None:
        return self._state.full_listing_ns

    def whole_check_ns(self) -> int | None:
        """0.8.64: when the last complete whole check began (None: never). Read without waiting
        for a search that runs: then the value this process last loaded."""

        return self._summary()[0]

    def checking(self) -> bool:
        """0.8.64: a search of this process holds the index now."""

        return self._lock.locked()

    def _summary(self) -> tuple[int | None, dict[str, CatchUpRecord]]:
        """The last whole check and the playlists to catch up, read for the window's status and
        notice (on the GUI thread): never waits for a search that holds the index, and reads
        only those two from the cache file, not every folder."""

        if not self._lock.acquire(blocking=False):
            return self._state.whole_check_ns, dict(self._state.catch_up)
        try:
            if self._store is not None:
                generation = self._store.generation()
                if generation is not None and generation != self._loaded_generation:
                    summary = self._store.summary()
                    if summary is not None:
                        return summary
            return self._state.whole_check_ns, dict(self._state.catch_up)
        finally:
            self._lock.release()

    def known_playlists(
        self, changes: Mapping[Path, Path | None], *, wait_seconds: float = 0.0
    ) -> KnownPlaylists:
        """0.9.8: the playlists the last check found naming a changed file, without listing a
        folder or reading a playlist (Artist names' preview, which then reads only these).
        Never waits for a search that holds the index (``busy``), except up to ``wait_seconds``
        for a confirmed write (0.9.9; a background check steps aside for it)."""

        with self._applying(wait_seconds > 0):
            if not self._lock.acquire(timeout=max(0.0, wait_seconds)):
                return KnownPlaylists(None, busy=True)
        try:
            self._load()
            state = self._state
            checked = max(
                (ns for ns in (state.whole_check_ns, state.full_listing_ns) if ns is not None),
                default=None,
            )
            if checked is None:
                return KnownPlaylists(None)
            reverse = self._reverse_index()

            def paths(keys: set[str]) -> tuple[str, ...]:
                return tuple(
                    sorted(state.playlists[key].path for key in keys if key in state.playlists)
                )

            naming = reverse.candidates(changes, report=False) - reverse.unreadable
            unclear = reverse.candidates(changes, report=True) - reverse.unreadable - naming
            return KnownPlaylists(
                checked, paths(naming), paths(reverse.unreadable), unclear=paths(unclear)
            )
        finally:
            self._lock.release()

    def listed_playlists(self) -> tuple[int | None, tuple[tuple[str, bool], ...]]:
        """0.9.11: when the last check of every folder began (None: none has finished yet), and
        every playlist file known since then: its path, and whether it could be read. Looks at no
        folder. While a search holds the index, this is what this process last loaded."""

        locked = self._lock.acquire(blocking=False)
        try:
            if locked:
                self._load()
            state = self._state
            return max(
                (ns for ns in (state.whole_check_ns, state.full_listing_ns) if ns is not None),
                default=None,
            ), tuple(
                sorted(
                    (record.path, record.keys is not None and record.keys.readable)
                    for record in state.playlists.values()
                )
            )
        finally:
            if locked:
                self._lock.release()

    def catch_up(self) -> tuple[tuple[str, CatchUpRecord], ...]:
        """0.8.64: the playlists that still name a moved file's old place (key, record)."""

        return tuple(sorted(self._summary()[1].items()))

    def forget_catch_up(self, keys: Iterable[str], *, left: bool = False) -> None:
        """0.8.64: the playlists carried or left as they are leave the record. ``left``: they
        were left unchanged on purpose, so the old places they name never list them again for
        those moves (review fix: a later move from the same place does)."""

        gone = set(keys)
        with self._lock:
            self._load()
            state = self._state
            kept = {key: item for key, item in state.catch_up.items() if key not in gone}
            if len(kept) == len(state.catch_up):
                return
            leaving = dict(state.catch_up_left)
            if left:
                for key, item in state.catch_up.items():
                    if key in gone:
                        _leave(leaving, key, item.old_paths, state.catch_up_moves)
            self._commit(replace(state, catch_up=kept, catch_up_left=leaving), full_listing_at=None)

    def leave_old_places(self, playlists: Iterable[tuple[str, Iterable[str]]]) -> None:
        """0.8.64 (review fix): playlists put back as they were before a catch-up (its Undo)
        name those old places on purpose: they are not listed for those moves again.
        ``playlists``: (path, old places)."""

        with self._lock:
            self._load()
            state = self._state
            leaving = dict(state.catch_up_left)
            for path, old_places in playlists:
                _leave(leaving, folder_key(path), old_places, state.catch_up_moves)
            if leaving != state.catch_up_left:
                self._commit(replace(state, catch_up_left=leaving), full_listing_at=None)

    def compare_again(self, playlists: Iterable[Path]) -> None:
        """0.9.10: a change of BeatNeat had to leave these playlists as they are, although it moved
        songs in them. The next check compares all their entries with the record of moves, also
        the ones it knows already."""

        with self._lock:
            self._load()
            state = self._state
            waiting = dict(state.catch_up_unmatched)
            for path in playlists:
                key = folder_key(os.fspath(path))
                if entries := _current_lookups(state, key):
                    waiting[key] = entries
            if waiting != state.catch_up_unmatched:
                self._commit(replace(state, catch_up_unmatched=waiting), full_listing_at=None)

    def should_yield(self) -> bool:
        """0.8.64: a background whole check steps aside: an Apply of this process waits for the
        index, or one of another process asked (read at most once a second)."""

        if self._waiting:
            return True
        if self._store is None:
            return False
        now = time.monotonic()
        if now - self._yield_polled >= 1.0:
            self._yield_polled = now
            try:
                self._yield_seen = self._store.yield_requested_after(self._claimed_ns)
            except Exception:
                self._yield_seen = False
        return self._yield_seen

    def status(self) -> dict[str, object]:
        """The index's size and its last full listing, for diagnostics and the report."""

        with self._lock:
            self._load()
            full = self._state.full_listing_ns
            return {
                "folders": len(self._state.folders),
                "playlists": len(self._state.playlists),
                "full_listing_at_ns": full,
                "whole_check_at_ns": self._state.whole_check_ns,
                "catch_up": len(self._state.catch_up),
                "moves_waiting": len(self._state.catch_up_moves),
                "last_search": {
                    "folders_checked": self.last_search.folders_checked,
                    "folders_listed": self.last_search.folders_listed,
                    "folders_known": self.last_search.folders_known,
                    "playlists_read": self.last_search.playlists_read,
                    "full_listing": self.last_search.full_listing,
                    "used_index": self.last_search.used_index,
                    "seconds": round(self.last_search.seconds, 3),
                },
            }

    def full_listing_due(self, full_listing_days: int = DEFAULT_FULL_LISTING_DAYS) -> bool:
        """Whether the next search lists every folder: the index is empty or its last full
        listing is older than ``full_listing_days``."""

        with self._lock:
            self._load()
            return self._full_due(self._state, full_listing_days)

    def _full_due(self, state: _State, full_listing_days: int) -> bool:
        return (
            state.full_listing_ns is None
            or self._clock_ns() - state.full_listing_ns > max(1, full_listing_days) * 86_400 * _NS
        )

    def refresh(
        self,
        roots: Iterable[ScanRoot],
        *,
        full_listing_days: int = DEFAULT_FULL_LISTING_DAYS,
        lanes: int = 8,
        cancelled: Callable[[], bool] | None = None,
        paused: Callable[[], bool] | None = None,
        progress: SearchProgress | None = None,
        background: bool = False,
    ) -> SearchFacts:
        """Check the whole index against the folders without a change to look up (after a scan,
        and 0.8.64's background checks: ``background`` steps aside for an Apply and does not run
        beside another process's whole check, :class:`PlaylistCheckBusy`)."""

        for _found in self.search(
            roots,
            {},
            problems=[],
            full_listing_days=full_listing_days,
            lanes=lanes,
            cancelled=cancelled,
            paused=paused,
            progress=progress,
            background=background,
        ):
            pass
        return self.last_search

    def search(
        self,
        roots: Iterable[ScanRoot],
        changes: Mapping[Path, Path | None],
        *,
        problems: list[PlaylistProblem] | None,
        use_index: bool = True,
        full_listing_days: int = DEFAULT_FULL_LISTING_DAYS,
        lanes: int = 8,
        cancelled: Callable[[], bool] | None = None,
        paused: Callable[[], bool] | None = None,
        progress: SearchProgress | None = None,
        targeted: bool = False,
        skip: Callable[[], bool] | None = None,
        on_whole_check: Callable[[int | None], None] | None = None,
        background: bool = False,
    ) -> Iterator[tuple[Path, Path]]:
        """The playlists that may name a changed file, as ``(library root, playlist)`` in the
        full walk's order; folder problems are recorded in ``problems`` at the walk's places.

        0.8.64: ``targeted`` checks only the moving songs' folders while the last whole check is
        recent (see the module); ``skip`` ends a whole check that has a previous one to fall back
        on; ``on_whole_check`` hears that a whole check starts (with the previous one's time)."""

        ordered = _ordered_roots(roots)
        applying = bool(changes) and not background
        options = _Options(
            use_index=use_index,
            full_listing_days=full_listing_days,
            lanes=lanes,
            cancelled=cancelled,
            paused=paused,
            progress=progress,
            skip=skip,
            on_whole_check=on_whole_check,
            background=background,
        )
        with self._applying(applying), self._lock:
            started = time.monotonic()
            state, check, facts = self._checked(ordered, changes, options, targeted=targeted)
            self.last_search = replace(facts, seconds=time.monotonic() - started)
            if applying:
                self.last_apply_search = self.last_search
            candidates: set[str] | None = (
                self._reverse_index().candidates(changes, report=problems is not None)
                if use_index
                else None
            )
        yield from _walk_order(ordered, state, check, candidates, problems)

    @contextlib.contextmanager
    def _applying(self, applying: bool) -> Iterator[None]:
        if not applying:
            yield
            return
        with self._waiting_lock:
            self._waiting += 1
        try:
            yield
        finally:
            with self._waiting_lock:
                self._waiting -= 1

    def _fresh(self, whole_check_ns: int | None) -> bool:
        return (
            whole_check_ns is not None
            and self._clock_ns() - whole_check_ns <= WHOLE_CHECK_FRESH_SECONDS * _NS
        )

    def _checked(
        self,
        ordered: list[ScanRoot],
        changes: Mapping[Path, Path | None],
        options: _Options,
        *,
        targeted: bool,
    ) -> tuple[_State, _Check, SearchFacts]:
        if options.use_index:
            self._load()
            previous = self._state
        else:
            previous = _State()
        moving = options.use_index and targeted and bool(changes)
        if moving and self._fresh(previous.whole_check_ns):
            return self._moving_check(previous, ordered, changes, options)
        claimed = False
        if options.use_index and self._store is not None:
            outcome = self._await_claim(options, accept_fresh=moving, can_skip=bool(changes))
            if outcome == "skip":
                return self._moving_check(self._state, ordered, changes, options, skipped=True)
            if outcome == "fresh":
                return self._moving_check(self._state, ordered, changes, options)
            claimed = outcome == "claimed"
            previous = self._state
        try:
            return self._whole_check(previous, ordered, changes, options, claimed=claimed)
        finally:
            if claimed:
                self._release_claim()

    def _await_claim(self, options: _Options, *, accept_fresh: bool, can_skip: bool) -> str:
        """Claim the whole check in the cache file: "claimed", or (an Apply waiting for another
        process's check) "skip" when Skip was pressed, "fresh" when that check finished recently
        enough for ``accept_fresh``. A background check raises :class:`PlaylistCheckBusy`."""

        store = self._store
        if store is None:
            return "unclaimed"
        asked = False
        while True:
            try:
                holder = store.claim(self._owner, self._clock_ns(), _CLAIM_SECONDS)
            except Exception as exc:  # a cache file that cannot be claimed is checked anyway
                _LOGGER.info("The playlist index could not be claimed: %s", exc)
                return "unclaimed"
            if holder is None:
                self._claimed_ns = self._clock_ns()
                self._yield_seen = False
                self._yield_polled = 0.0
                return "claimed"
            if options.background:
                raise PlaylistCheckBusy("Another BeatNeat window or server checks the library.")
            if not asked:
                with contextlib.suppress(Exception):
                    store.request_yield(self._clock_ns())
                asked = True
                # The Apply waits on another process's whole check: Skip is offered as well.
                if can_skip and options.on_whole_check is not None:
                    options.on_whole_check(self._state.whole_check_ns)
            _stop_point(options)
            known = self._state.whole_check_ns
            if can_skip and known is not None and options.skip is not None and options.skip():
                return "skip"
            time.sleep(_CLAIM_WAIT_SECONDS)
            self._load()
            if accept_fresh and self._fresh(self._state.whole_check_ns):
                return "fresh"

    def _release_claim(self) -> None:
        if self._store is None:
            return
        try:
            self._store.release(self._owner)
        except Exception as exc:
            _LOGGER.info("The playlist index claim could not be released: %s", exc)

    def _heartbeat(self) -> Callable[[], None]:
        store = self._store
        last = [time.monotonic()]

        def beat() -> None:
            now = time.monotonic()
            if store is None or now - last[0] < _CLAIM_RENEW_SECONDS:
                return
            last[0] = now
            try:
                store.claim(self._owner, self._clock_ns(), _CLAIM_SECONDS)
            except Exception as exc:
                _LOGGER.info("The playlist index claim could not be renewed: %s", exc)

        return beat

    def _new_check(
        self,
        previous: _State,
        ordered: list[ScanRoot],
        options: _Options,
        *,
        full: bool,
        full_since: int | None,
        estimate: int | None,
        targets: frozenset[str] | None = None,
        skip: Callable[[], bool] | None = None,
        heartbeat: Callable[[], None] | None = None,
    ) -> _Check:
        paused = options.paused
        if options.background:
            asked = paused

            def paused_or_yield() -> bool:
                return (asked is not None and asked()) or self.should_yield()

            paused = paused_or_yield
        return _Check(
            previous,
            ordered,
            full=full,
            full_since=full_since,
            read_playlists=options.use_index,
            lanes=options.lanes,
            lister=self._lister,
            stat=self._stat,
            reader=self._reader,
            cancelled=options.cancelled,
            paused=paused,
            progress=options.progress,
            estimate=estimate,
            clock_ns=self._clock_ns,
            targets=targets,
            skip=skip,
            heartbeat=heartbeat,
            # 0.8.64: the background whole checks take stamps from the parents' listings; an
            # Apply's checks (its moving songs' folders, a whole check it waits on) ask each one.
            listing_stamps=options.background,
            written={**(self._store.written() if self._store is not None else {}), **_WRITTEN},
        )

    def _whole_check(
        self,
        previous: _State,
        ordered: list[ScanRoot],
        changes: Mapping[Path, Path | None],
        options: _Options,
        *,
        claimed: bool,
    ) -> tuple[_State, _Check, SearchFacts]:
        use_index = options.use_index
        began = self._clock_ns()
        full = not use_index or self._full_due(previous, options.full_listing_days)
        full_since = (previous.full_pass_ns or began) if full else None
        estimate = None
        if not previous.folders and self._estimate_folders is not None:
            try:
                estimate = self._estimate_folders()
            except Exception:
                estimate = None
        if options.on_whole_check is not None and changes:
            options.on_whole_check(previous.whole_check_ns if use_index else None)
        # Skip falls back on a previous whole check; a background check never skips.
        can_skip = use_index and bool(changes) and previous.whole_check_ns is not None
        check = self._new_check(
            previous,
            ordered,
            options,
            full=full,
            full_since=full_since,
            estimate=estimate,
            skip=options.skip if can_skip else None,
            heartbeat=self._heartbeat() if claimed else None,
        )
        try:
            check.run()
        except PlaylistSearchPaused:
            if use_index:
                self._commit(self._caught_up(previous, check), full_listing_at=None)
            raise
        except _WholeCheckSkipped:
            self._commit(self._caught_up(previous, check), full_listing_at=None)
            return self._moving_check(self._state, ordered, changes, options, skipped=True)
        if use_index:
            state = self._caught_up(
                previous,
                check,
                complete=True,
                saw_every_folder=check.saw_every_folder(began_ns=began),
            )
            state.whole_check_ns = began
            # A folder that could not be listed is reported, and asked again at every
            # search; it does not make every later search a full listing.
            self._commit(state, full_listing_at=full_since if full else None, check=check)
        else:
            state = check.merged(complete=True)
        facts = SearchFacts(
            folders_checked=check.folders_checked,
            folders_listed=check.folders_listed,
            folders_known=len(state.folders),
            playlists_read=check.playlists_read,
            playlists_known=len(state.playlists),
            full_listing=full,
            used_index=use_index,
            whole_check_ns=began if use_index else None,
        )
        return state, check, facts

    def _moves(self, state: _State) -> tuple[int | None, dict[str, tuple[str, int]], bool] | None:
        """The moved files since the index last looked (History's rows after its last one):
        the row looked up to, {old place: (current place, the row its page was looked up to)}
        and whether every page was read (review fix: every page History gives at this save, up
        to :data:`_MAX_HISTORY_PAGES`). None: History could not be read."""

        if self._moves_since is None:
            return None
        sequence = state.catch_up_sequence
        moved: dict[str, tuple[str, int]] = {}
        for _page in range(_MAX_HISTORY_PAGES):
            try:
                reached, page = self._moves_since(sequence)
            except Exception as exc:  # the playlists' entries wait for the next save
                _LOGGER.info("The moved files could not be read for the playlist index: %s", exc)
                return (sequence, moved, False) if moved else None
            if reached is not None:
                for old, current in page.items():
                    moved[old] = (current, reached)
            if not page or reached is None or reached == sequence:
                return reached, moved, True
            sequence = reached
        return sequence, moved, False

    def _caught_up(
        self,
        previous: _State,
        check: _Check,
        *,
        complete: bool = False,
        saw_every_folder: bool = False,
    ) -> _State:
        """0.8.64 (review fix): the index after ``check`` with the playlists to catch up brought
        up to date: History is asked now (at the save, so a move recorded while the playlists
        were read is in it), and every entry this save adds is compared with the whole record
        of moves (see the module). A completed check that saw every folder ends the moves the
        check before such a check already saw."""

        state = check.merged(complete=complete)
        if self._moves_since is None:
            return state
        # 0.8.64 (review fix): entries kept from an earlier save count only while the playlist
        # still names them.
        fresh = {
            key: still
            for key, entries in state.catch_up_unmatched.items()
            if (still := entries & _current_lookups(state, key))
        }
        for key in check.read_keys:
            record = state.playlists.get(key)
            if record is None or record.keys is None or not record.keys.readable:
                continue
            before = previous.playlists.get(key)
            if before is not None and before.keys == record.keys:
                continue
            added = _entry_lookups(record.keys)
            if before is not None and before.keys is not None and before.keys.readable:
                added -= _entry_lookups(before.keys)
            if added:
                fresh[key] = fresh.get(key, frozenset()) | added
        fresh = {key: entries for key, entries in fresh.items() if key in state.playlists}
        looked = self._moves(state)
        if looked is None:
            state.catch_up_unmatched = fresh
            return state
        sequence, moved, read_all = looked
        moves = dict(state.catch_up_moves)
        moves.update(moved)
        # 0.8.64 (review fix): a playlist left naming an old place for one move is compared
        # again when a later move leaves that place, even if the playlist didn't change.
        for key, pairs in state.catch_up_left.items():
            entries = _current_lookups(state, key)
            for old, looked_through in pairs:
                move = moves.get(old)
                if move is not None and move[1] != looked_through:
                    again = _old_place_lookups(old) & entries
                    if again:
                        fresh[key] = fresh.get(key, frozenset()) | again
        state.catch_up_sequence = sequence
        # The entries this save could not compare with every page wait for the next save.
        state.catch_up_unmatched = {} if read_all else fresh
        state.catch_up = _catch_up_list(
            state, moves, fresh, changed=check.read_keys, now_ns=self._clock_ns()
        )
        if complete and saw_every_folder:
            floor = state.catch_up_floor
            if floor is not None:
                moves = {old: item for old, item in moves.items() if item[1] > floor}
            # Where this check began: the moves looked up by then, it saw.
            state.catch_up_floor = previous.catch_up_sequence
        if len(moves) > _MAX_CATCH_UP_MOVES:
            newest = sorted(moves.items(), key=lambda item: item[1][1])[-_MAX_CATCH_UP_MOVES:]
            moves = dict(newest)
        state.catch_up_moves = moves
        state.catch_up_left = {
            key: kept
            for key, pairs in state.catch_up_left.items()
            if (kept := frozenset(pair for pair in pairs if _kept_move(moves, pair)))
        }
        return state

    def _moving_check(
        self,
        previous: _State,
        ordered: list[ScanRoot],
        changes: Mapping[Path, Path | None],
        options: _Options,
        *,
        skipped: bool = False,
    ) -> tuple[_State, _Check, SearchFacts]:
        """0.8.64: check the folders on each moving song's path (a stamp request each, a listing
        when it changed, as a whole check does) and use the index for the rest."""

        targets = _moving_folders(ordered, changes)
        check = self._new_check(
            previous,
            ordered,
            replace(options, background=False),
            full=False,
            full_since=None,
            estimate=len(targets) or None,
            targets=targets,
        )
        try:
            check.run()
        except PlaylistSearchPaused:
            self._commit(self._caught_up(previous, check), full_listing_at=None)
            raise
        state = self._caught_up(previous, check)
        self._commit(state, full_listing_at=None, check=check)
        facts = SearchFacts(
            folders_checked=check.folders_checked,
            folders_listed=check.folders_listed,
            folders_known=len(state.folders),
            playlists_read=check.playlists_read,
            playlists_known=len(state.playlists),
            targeted=True,
            skipped=skipped,
            whole_check_ns=previous.whole_check_ns,
        )
        return state, check, facts

    # -- persistence -----------------------------------------------------------------------------
    def _load(self) -> None:
        if self._store is None:
            return
        generation = self._store.generation()
        if generation is not None and generation == self._loaded_generation:
            return
        loaded = self._store.load()
        if loaded is not None:
            self._state = loaded
            self._persisted = loaded
            self._reverse = None
        self._loaded_generation = generation

    def _commit(
        self, state: _State, *, full_listing_at: int | None, check: _Check | None = None
    ) -> None:
        if full_listing_at is not None:
            state.full_listing_ns = full_listing_at
        self._state = state
        self._reverse = None
        if self._store is None:
            _forget_written(check, None)
            return
        try:
            # 0.8.64 (review fix): the changes since the last save that worked (a failed save
            # rolled back everything it wrote).
            known = self._loaded_generation or 0
            saved = self._store.save(self._persisted, state)
            # 0.9.10: another process saved in between. Its answers are read at the next check.
            self._loaded_generation = saved if saved == known + 1 else None
        except Exception as exc:
            _LOGGER.warning("The playlist index could not be saved: %s", exc)
        else:
            self._persisted = state
            _forget_written(check, self._store)

    def _reverse_index(self) -> _Reverse:
        if self._reverse is None:
            self._reverse = _Reverse.build(self._state.playlists)
        return self._reverse


@dataclass(slots=True)
class _Reverse:
    paths: dict[str, set[str]]
    file_uris: dict[str, set[str]]
    unc_names: dict[str, set[str]]
    unreadable: set[str]

    @classmethod
    def build(cls, playlists: Mapping[str, PlaylistRecord]) -> _Reverse:
        paths: dict[str, set[str]] = {}
        file_uris: dict[str, set[str]] = {}
        unc_names: dict[str, set[str]] = {}
        unreadable: set[str] = set()
        for key, record in playlists.items():
            keys = record.keys
            if keys is None:
                continue
            if not keys.readable:
                unreadable.add(key)
                continue
            for entry in keys.paths:
                paths.setdefault(_lookup_key(entry), set()).add(key)
            for entry in keys.file_uris:
                file_uris.setdefault(_lookup_key(entry), set()).add(key)
            for name in keys.unc_names:
                unc_names.setdefault(name, set()).add(key)
        return cls(paths, file_uris, unc_names, unreadable)

    def candidates(self, changes: Mapping[Path, Path | None], *, report: bool) -> set[str]:
        keys, names = playlist_change_keys(changes)
        lookups = {_lookup_key(key) for key in keys}
        # A playlist that could not be read is always read again: the carry decides (and
        # reports) from its current bytes, as the full walk did.
        found: set[str] = set(self.unreadable)
        for key in lookups:
            found.update(self.paths.get(key, ()))
        if report:
            for key in lookups:
                found.update(self.file_uris.get(key, ()))
            for name in names:
                found.update(self.unc_names.get(name, ()))
        return found


@dataclass(frozen=True, slots=True)
class _Options:
    """One search's settings and controls."""

    use_index: bool
    full_listing_days: int
    lanes: int
    cancelled: Callable[[], bool] | None
    paused: Callable[[], bool] | None
    progress: SearchProgress | None
    skip: Callable[[], bool] | None
    on_whole_check: Callable[[int | None], None] | None
    background: bool


def _stop_point(options: _Options) -> None:
    """An Apply waiting for another process's whole check still hears Cancel and Pause."""

    from beatneat.application.playlist_file_updates import PlaylistReviewStopped

    if options.cancelled is not None and options.cancelled():
        raise PlaylistReviewStopped("The playlist search was cancelled.")
    if options.paused is not None and options.paused():
        raise PlaylistSearchPaused(PAUSED_MESSAGE)


def _moving_folders(
    ordered_roots: list[ScanRoot], changes: Mapping[Path, Path | None]
) -> frozenset[str]:
    """0.8.64: each moving song's folder and every folder above it up to its library root."""

    roots = [folder_key(os.fspath(root.path.absolute())) for root in ordered_roots]
    targets: set[str] = set()
    for source in changes:
        folder = folder_key(os.path.dirname(os.fspath(Path(source).absolute())))
        for root in roots:
            if folder != root and not folder.startswith(root.rstrip("\\/") + os.sep):
                continue
            current = folder
            while current not in targets:
                targets.add(current)
                parent = os.path.dirname(current)
                if current == root or parent == current:
                    break
                current = parent
    return frozenset(targets)


def _entry_lookups(keys: PlaylistEntryKeys) -> frozenset[str]:
    """0.8.64: a playlist's local and ``file:`` entries as the record of moves is looked up."""

    return frozenset(_lookup_key(entry) for entry in (*keys.paths, *keys.file_uris))


def _old_place_lookups(old: str) -> frozenset[str]:
    keys, _names = playlist_change_keys({Path(old): None})
    return frozenset(_lookup_key(key) for key in keys)


def _catch_up_list(
    state: _State,
    moves: Mapping[str, tuple[str, int]],
    fresh: Mapping[str, frozenset[str]],
    *,
    changed: set[str],
    now_ns: int,
) -> dict[str, CatchUpRecord]:
    """0.8.64: the playlists to catch up after a save.

    ``fresh``: the entries the save adds to each playlist (and those kept from a save that could
    not read History). Each one that names an old place in the record of moves lists its
    playlist, unless the playlist was left naming it on purpose. A listed playlist keeps every
    old place it still names (review fix: a later finding adds to it, never replaces it); one a
    changed playlist no longer names leaves it, and so does a playlist no longer in the index."""

    old_places: dict[str, str] = {}
    if fresh:
        for old in moves:
            for lookup in _old_place_lookups(old):
                old_places[lookup] = old
    listed: dict[str, CatchUpRecord] = {}
    for key, item in state.catch_up.items():
        record = state.playlists.get(key)
        if record is None:
            continue
        if key in changed and record.keys is not None and record.keys.readable:
            entries = _entry_lookups(record.keys)
            still = tuple(old for old in item.old_paths if _old_place_lookups(old) & entries)
            if not still:
                continue
            item = replace(item, old_paths=still)
        listed[key] = item
    for key, added in fresh.items():
        record = state.playlists[key]
        named = {old_places[lookup] for lookup in added if lookup in old_places}
        named -= {pair[0] for pair in state.catch_up_left.get(key, ()) if _kept_move(moves, pair)}
        if not named:
            continue
        known = listed.get(key)
        if known is None:
            listed[key] = CatchUpRecord(record.path, tuple(sorted(named)), now_ns)
        else:
            places = tuple(sorted(set(known.old_paths) | named))
            listed[key] = replace(known, path=record.path, old_paths=places)
    return listed


def _current_lookups(state: _State, key: str) -> frozenset[str]:
    """0.8.64: the entries ``key``'s playlist names now, as the record of moves is looked up
    (none when it isn't in the index or can't be read)."""

    record = state.playlists.get(key)
    if record is None or record.keys is None or not record.keys.readable:
        return frozenset()
    return _entry_lookups(record.keys)


def _kept_move(moves: Mapping[str, tuple[str, int]], pair: tuple[str, int]) -> bool:
    """0.8.64 (review fix): whether the move an old place was left for is still the one kept
    for that place (a later move from it is looked up through a later History row)."""

    move = moves.get(pair[0])
    return move is not None and move[1] == pair[1]


def _leave(
    leaving: dict[str, frozenset[tuple[str, int]]],
    key: str,
    old_places: Iterable[str],
    moves: Mapping[str, tuple[str, int]],
) -> None:
    """0.8.64 (review fix): ``key``'s playlist is left naming ``old_places`` on purpose, each for
    the move kept for it now (a place no move is kept for needs nothing)."""

    places = set(old_places)
    pairs = {pair for pair in leaving.get(key, ()) if pair[0] not in places}
    pairs.update((old, moves[old][1]) for old in places if old in moves)
    if pairs:
        leaving[key] = frozenset(pairs)
    else:
        leaving.pop(key, None)


def _ordered_roots(roots: Iterable[ScanRoot]) -> list[ScanRoot]:
    # At overlapping roots, the more specific root supplies the authority for matching entries
    # (the full walk's order).
    return sorted(roots, key=lambda item: (-len(item.path.parts), _normalized(item.path)))


def _normalized(path: Path | str) -> str:
    return os.path.normcase(os.path.normpath(path))


def _walk_order(
    ordered_roots: list[ScanRoot],
    state: _State,
    check: _Check,
    candidates: set[str] | None,
    problems: list[PlaylistProblem] | None,
) -> Iterator[tuple[Path, Path]]:
    """The full walk (``playlist_file_updates._playlist_paths``) replayed over the checked index:
    the same roots in the same order, the same folders in the same order and the same problems
    at the same places, yielding only the candidates (every playlist when ``candidates`` is
    None)."""

    from beatneat.application.playlist_file_updates import attach_reached_roots

    # 0.8.64 (review fix): each folder it could not look in gets the saved library folders
    # inside it the search went through (the evidence of what it reached).
    start = 0 if problems is None else len(problems)
    reached: list[tuple[str, bool]] = []
    try:
        yield from _replay(ordered_roots, state, check, candidates, problems, reached)
    finally:
        attach_reached_roots(problems, start, reached)


def _replay(
    ordered_roots: list[ScanRoot],
    state: _State,
    check: _Check,
    candidates: set[str] | None,
    problems: list[PlaylistProblem] | None,
    reached: list[tuple[str, bool]],
) -> Iterator[tuple[Path, Path]]:
    from beatneat.application.companion_files import CompanionFileError
    from beatneat.application.metadata_mutation import MetadataMutationError
    from beatneat.application.playlist_file_updates import (
        _record_folder_problem,
        folder_failure_reason,
        record_missing_root,
    )

    relevant = _relevant_folders(state, candidates, check)
    visited: dict[str, bool] = {}
    yielded: set[str] = set()
    for root in ordered_roots:
        library_root = root.path.absolute()
        if ".." in library_root.parts:
            raise CompanionFileError("A playlist library root is not canonical.")
        root_directory = os.fspath(library_root)
        root_key = folder_key(root_directory)
        problem = check.root_problems.get(root_key)
        if isinstance(problem, MetadataMutationError):
            if problems is not None:
                _record_folder_problem(
                    problems, library_root, "The saved library folder uses a link or reparse point."
                )
            continue
        if problem is not None:
            _record_folder_problem(
                problems, library_root, "Could not verify the library folder.", error=problem
            )
            continue
        if root_key in check.not_folders:
            continue
        pending = [root_directory]
        while pending:
            folder = pending.pop()
            key = folder_key(folder)
            if key in visited and (visited[key] or not root.recursive):
                continue
            visited[key] = root.recursive
            failure = check.failed.get(key)
            if failure is not None:
                if isinstance(failure, FileNotFoundError) and folder == root_directory:
                    if problems is not None:
                        # 0.8.64: none inside another saved folder; otherwise a notice.
                        record_missing_root(problems, root, ordered_roots, error=failure)
                else:
                    # 0.8.64: gone, not answering, or another error, as the full walk says it.
                    _record_folder_problem(
                        problems,
                        Path(folder),
                        folder_failure_reason(Path(folder), failure),
                        error=failure,
                    )
                continue
            record = state.folders.get(key)
            if record is None:
                continue
            if folder == root_directory:
                reached.append((root_directory, root.recursive))
            for name in record.playlists:
                path = Path(folder, name)
                path_key = folder_key(os.fspath(path))
                if path_key in yielded:
                    continue
                yielded.add(path_key)
                if candidates is None or path_key in candidates:
                    yield library_root, path
            if root.recursive:
                pending.extend(
                    child
                    for child in (
                        os.path.join(folder, name) for name in reversed(record.subfolders)
                    )
                    if relevant is None or folder_key(child) in relevant
                )


def _relevant_folders(state: _State, candidates: set[str] | None, check: _Check) -> set[str] | None:
    """The folders the replay must enter: those that hold a candidate or a folder it could not
    list, and every folder above them (None: every folder)."""

    if candidates is None:
        return None
    relevant: set[str] = set()
    tops: list[str] = []
    for key in candidates:
        record = state.playlists.get(key)
        if record is not None:
            tops.append(folder_key(os.path.dirname(record.path)))
    tops.extend(check.failed)
    for top in tops:
        current: str | None = top
        while current is not None and current not in relevant:
            relevant.add(current)
            current = check.parent_of(current, state)
    return relevant


# -- the cache file -------------------------------------------------------------------------------


class _Store:
    """The index's cache file beside the database (see the module). One connection, used under
    the index's lock."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._signature = json.dumps(
            {"rules": _RULES_VERSION, "os": os.name, "encoding": _locale_encoding()},
            sort_keys=True,
        )
        self._connection: Any = None

    def _connected(self) -> Any:
        if self._connection is None:
            from beatneat.db import sqlite_library

            connection = sqlite_library.connect(
                os.fspath(self.path), timeout=2.0, check_same_thread=False
            )
            try:
                connection.execute("PRAGMA journal_mode=WAL")
                connection.execute("PRAGMA synchronous=OFF")
                _rebuild_older_format(connection)
                connection.executescript(_SCHEMA)
            except BaseException:
                connection.close()
                raise
            self._connection = connection
        return self._connection

    def close(self) -> None:
        if self._connection is not None:
            connection, self._connection = self._connection, None
            connection.close()

    def generation(self) -> int | None:
        if not self.path.exists():
            self.close()
            return None
        try:
            row = (
                self._connected()
                .execute("SELECT value FROM meta WHERE name = 'generation'")
                .fetchone()
            )
            return int(row[0]) if row is not None else None
        except Exception:
            self.close()
            return None

    def load(self) -> _State | None:
        if not self.path.exists():
            return None
        try:
            connection = self._connected()
            meta = dict(connection.execute("SELECT name, value FROM meta").fetchall())
            if meta.get("format") != str(_FORMAT_VERSION):
                return None
            state = _State()
            full = meta.get("full_listing_ns")
            state.full_listing_ns = int(full) if full else None
            pass_ns = meta.get("full_pass_ns")
            state.full_pass_ns = int(pass_ns) if pass_ns else None
            whole = meta.get("whole_check_ns")
            state.whole_check_ns = int(whole) if whole else None
            sequence = meta.get("catch_up_sequence")
            state.catch_up_sequence = int(sequence) if sequence else None
            floor = meta.get("catch_up_floor")
            state.catch_up_floor = int(floor) if floor else None
            for key, path, old_paths, found in connection.execute(
                "SELECT key, path, old_paths, found_ns FROM catch_up"
            ):
                state.catch_up[key] = CatchUpRecord(path, tuple(json.loads(old_paths)), int(found))
            for old, current, looked in connection.execute(
                "SELECT old, current, sequence FROM catch_up_moves"
            ):
                state.catch_up_moves[old] = (current, int(looked))
            left: dict[str, set[tuple[str, int]]] = {}
            for key, old, looked in connection.execute(
                "SELECT key, old, sequence FROM catch_up_left_moves"
            ):
                left.setdefault(key, set()).add((old, int(looked)))
            state.catch_up_left = {key: frozenset(pairs) for key, pairs in left.items()}
            for key, entries in connection.execute("SELECT key, entries FROM catch_up_unmatched"):
                state.catch_up_unmatched[key] = frozenset(
                    json.loads(zlib.decompress(entries).decode("utf-8"))
                )
            for row in connection.execute(
                "SELECT key, path, parent, stamp, settled, subfolders, playlists, checked_ns "
                "FROM folders"
            ):
                key, path, parent, stamp, settled, subfolders, playlists, checked = row
                state.folders[key] = FolderRecord(
                    path=path,
                    stamp=_stamp_from_text(stamp),
                    settled=bool(settled),
                    subfolders=tuple(json.loads(subfolders)),
                    playlists=tuple(json.loads(playlists)),
                    parent=parent,
                    checked_ns=int(checked or 0),
                )
            if meta.get("signature") == self._signature:
                for key, path, stamp, settled, entries, checked in connection.execute(
                    "SELECT key, path, stamp, settled, entries, checked_ns FROM playlists"
                ):
                    state.playlists[key] = PlaylistRecord(
                        path=path,
                        stamp=_stamp_from_text(stamp) or (0, 0, 0, 0),
                        settled=bool(settled),
                        keys=_keys_from_blob(entries),
                        checked_ns=int(checked or 0),
                    )
            return state
        except Exception as exc:  # a broken cache is rebuilt by the next save
            _LOGGER.warning("The playlist index could not be read: %s", exc)
            self.close()
            return None

    def summary(self) -> tuple[int | None, dict[str, CatchUpRecord]] | None:
        """0.8.64: the last whole check and the playlists to catch up, without the folders."""

        if not self.path.exists():
            return None
        try:
            connection = self._connected()
            meta = dict(
                connection.execute(
                    "SELECT name, value FROM meta WHERE name IN ('format', 'whole_check_ns')"
                ).fetchall()
            )
            if meta.get("format") != str(_FORMAT_VERSION):
                return None
            whole = meta.get("whole_check_ns")
            records = {
                key: CatchUpRecord(path, tuple(json.loads(old_paths)), int(found))
                for key, path, old_paths, found in connection.execute(
                    "SELECT key, path, old_paths, found_ns FROM catch_up"
                )
            }
            return (int(whole) if whole else None), records
        except Exception as exc:  # read again at the next look
            _LOGGER.info("The playlist index's summary could not be read: %s", exc)
            self.close()
            return None

    def save(self, previous: _State, state: _State) -> int:
        try:
            connection = self._connected()
        except Exception:
            self.close()
            self._discard_broken()
            connection = self._connected()
        try:
            connection.execute("BEGIN IMMEDIATE")
            meta = dict(connection.execute("SELECT name, value FROM meta").fetchall())
            if meta.get("format") != str(_FORMAT_VERSION) or meta.get("signature") != (
                self._signature
            ):
                connection.execute("DELETE FROM folders")
                connection.execute("DELETE FROM playlists")
                # 0.8.64 (review fix): and what it found (a cache of another format starts
                # again with nothing it found before).
                connection.execute("DELETE FROM catch_up")
                connection.execute("DELETE FROM catch_up_moves")
                connection.execute("DELETE FROM catch_up_left_moves")
                connection.execute("DELETE FROM catch_up_unmatched")
                previous = _State()
            removed = [key for key in previous.folders if key not in state.folders]
            connection.executemany("DELETE FROM folders WHERE key = ?", ((k,) for k in removed))
            connection.executemany(
                "INSERT OR REPLACE INTO folders VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    (
                        key,
                        record.path,
                        record.parent,
                        _stamp_text(record.stamp),
                        int(record.settled),
                        json.dumps(record.subfolders),
                        json.dumps(record.playlists),
                        record.checked_ns,
                    )
                    for key, record in state.folders.items()
                    if _row_changed(previous.folders.get(key), record, state.full_pass_ns)
                ),
            )
            gone = [key for key in previous.playlists if key not in state.playlists]
            connection.executemany("DELETE FROM playlists WHERE key = ?", ((k,) for k in gone))
            connection.executemany(
                "INSERT OR REPLACE INTO playlists VALUES (?, ?, ?, ?, ?, ?)",
                (
                    (
                        key,
                        record.path,
                        _stamp_text(record.stamp),
                        int(record.settled),
                        _keys_blob(record.keys),
                        record.checked_ns,
                    )
                    for key, record in state.playlists.items()
                    if _row_changed(previous.playlists.get(key), record, state.full_pass_ns)
                ),
            )
            generation = int(meta.get("generation", "0")) + 1
            values = {
                "format": str(_FORMAT_VERSION),
                "signature": self._signature,
                "generation": str(generation),
                "full_listing_ns": ""
                if state.full_listing_ns is None
                else str(state.full_listing_ns),
                "full_pass_ns": "" if state.full_pass_ns is None else str(state.full_pass_ns),
                "whole_check_ns": "" if state.whole_check_ns is None else str(state.whole_check_ns),
                "catch_up_sequence": ""
                if state.catch_up_sequence is None
                else str(state.catch_up_sequence),
                "catch_up_floor": "" if state.catch_up_floor is None else str(state.catch_up_floor),
            }
            if state.catch_up != previous.catch_up:
                connection.execute("DELETE FROM catch_up")
                connection.executemany(
                    "INSERT INTO catch_up VALUES (?, ?, ?, ?)",
                    (
                        (key, item.path, json.dumps(list(item.old_paths)), item.found_ns)
                        for key, item in sorted(state.catch_up.items())
                    ),
                )
            _save_catch_up_evidence(connection, previous, state)
            # 0.8.64: only the values that changed (the generation always does).
            connection.executemany(
                "INSERT OR REPLACE INTO meta VALUES (?, ?)",
                sorted(item for item in values.items() if meta.get(item[0]) != item[1]),
            )
            connection.execute("COMMIT")
            return generation
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise

    # -- 0.9.10: BeatNeat's own changes (see the module) ---------------------------------------
    @property
    def _pending(self) -> Path:
        return self.path.with_suffix(".pending.sqlite3")

    def note_written(self, key: str, mark: str) -> None:
        """For the other processes. Through a connection of its own: a check can hold the other
        one for a long time."""

        from beatneat.db import sqlite_library

        if not self.path.exists():
            return
        # A long index update must not stall each song's write. Once needed, keep
        # using the small independent cache, even after the main lock clears.
        pending = self._pending
        for path in (pending,) if pending.exists() else (self.path, pending):
            try:
                with contextlib.closing(sqlite_library.connect(path, timeout=0.05)) as connection:
                    connection.execute(_WRITTEN_TABLE)
                    connection.execute("INSERT OR REPLACE INTO written VALUES (?, ?)", (key, mark))
                    connection.commit()
                return
            except Exception as exc:  # a cache failure cannot interrupt publication
                if path == pending:
                    _LOGGER.warning("A changed playlist could not be noted for the index: %s", exc)

    def written(self) -> dict[str, str]:
        from beatneat.db import sqlite_library

        if not self.path.exists():
            return {}
        found: dict[str, str] = {}
        try:
            found.update(self._connected().execute("SELECT key, mark FROM written"))
        except Exception as exc:
            _LOGGER.warning("The changed playlists could not be read: %s", exc)
        if self._pending.exists():
            try:
                with contextlib.closing(sqlite_library.connect(self._pending)) as pending:
                    found.update(pending.execute("SELECT key, mark FROM written"))
            except sqlite_library.error_types(OSError) as exc:
                _LOGGER.warning("Pending playlist changes could not be read: %s", exc)
        return found

    def forget_written(self, read: Mapping[str, str]) -> None:
        from beatneat.db import sqlite_library

        connection = self._connected()
        forget = "DELETE FROM written WHERE key = ? AND mark = ?"
        try:
            connection.executemany(forget, read.items())
            connection.commit()
            if self._pending.exists():
                with contextlib.closing(sqlite_library.connect(self._pending)) as pending:
                    pending.executemany(forget, read.items())
                    pending.commit()
        except Exception as exc:  # they are read once more
            if connection.in_transaction:
                connection.rollback()
            _LOGGER.info("The changed playlists stay noted: %s", exc)

    # -- 0.8.64: one whole check at a time (see the module) ------------------------------------
    def claim(self, owner: str, now_ns: int, seconds: int) -> str | None:
        """Claim (or renew) the whole check for ``owner``: None, or the owner of a live claim.
        Before the first search has made the file there is nothing to claim (and no file is
        made: a cancelled first search keeps nothing)."""

        if not self.path.exists():
            return None
        connection = self._connected()
        connection.execute("BEGIN IMMEDIATE")
        try:
            row = connection.execute("SELECT value FROM meta WHERE name = 'check_claim'").fetchone()
            holder = _claim_from_text(row[0] if row is not None else None)
            if holder is not None and holder[0] != owner and holder[1] > now_ns:
                connection.execute("COMMIT")
                return holder[0]
            value = json.dumps({"owner": owner, "until_ns": now_ns + seconds * _NS})
            connection.execute("INSERT OR REPLACE INTO meta VALUES ('check_claim', ?)", (value,))
            connection.execute("COMMIT")
            return None
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise

    def release(self, owner: str) -> None:
        if not self.path.exists():
            return
        connection = self._connected()
        connection.execute("BEGIN IMMEDIATE")
        try:
            row = connection.execute("SELECT value FROM meta WHERE name = 'check_claim'").fetchone()
            holder = _claim_from_text(row[0] if row is not None else None)
            if holder is not None and holder[0] == owner:
                connection.execute("DELETE FROM meta WHERE name = 'check_claim'")
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise

    def request_yield(self, now_ns: int) -> None:
        """An Apply asks the process that checks the whole library to step aside."""

        connection = self._connected()
        connection.execute(
            "INSERT OR REPLACE INTO meta VALUES ('check_yield_ns', ?)", (str(now_ns),)
        )
        connection.commit()

    def yield_requested_after(self, since_ns: int) -> bool:
        row = (
            self._connected()
            .execute("SELECT value FROM meta WHERE name = 'check_yield_ns'")
            .fetchone()
        )
        return row is not None and bool(row[0]) and int(row[0]) > since_ns

    def _discard_broken(self) -> None:
        # The index is a cache BeatNeat made: a file that is not a database is replaced.
        for suffix in ("", "-wal", "-shm"):
            candidate = self.path.with_name(self.path.name + suffix)
            if candidate.exists():
                candidate.unlink()


_WRITTEN_TABLE: Final = (
    "CREATE TABLE IF NOT EXISTS written (key TEXT PRIMARY KEY, mark TEXT NOT NULL) WITHOUT ROWID"
)
_SCHEMA: Final = f"""
{_WRITTEN_TABLE};
CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS folders (
    key TEXT PRIMARY KEY, path TEXT NOT NULL, parent TEXT, stamp TEXT,
    settled INTEGER NOT NULL, subfolders TEXT NOT NULL, playlists TEXT NOT NULL,
    checked_ns INTEGER NOT NULL DEFAULT 0
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS playlists (
    key TEXT PRIMARY KEY, path TEXT NOT NULL, stamp TEXT, settled INTEGER NOT NULL,
    entries BLOB, checked_ns INTEGER NOT NULL DEFAULT 0
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS catch_up (
    key TEXT PRIMARY KEY, path TEXT NOT NULL, old_paths TEXT NOT NULL, found_ns INTEGER NOT NULL
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS catch_up_moves (
    old TEXT PRIMARY KEY, current TEXT NOT NULL, sequence INTEGER NOT NULL
) WITHOUT ROWID;
DROP TABLE IF EXISTS catch_up_left;
CREATE TABLE IF NOT EXISTS catch_up_left_moves (
    key TEXT NOT NULL, old TEXT NOT NULL, sequence INTEGER NOT NULL, PRIMARY KEY (key, old)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS catch_up_unmatched (key TEXT PRIMARY KEY, entries BLOB NOT NULL)
    WITHOUT ROWID;
"""


def _save_catch_up_evidence(connection: Any, previous: _State, state: _State) -> None:
    """0.8.64 (review fix): the record of moves (only the rows that changed), the old places
    left on purpose and the entries waiting for History, inside the save's transaction."""

    gone = [old for old in previous.catch_up_moves if old not in state.catch_up_moves]
    connection.executemany("DELETE FROM catch_up_moves WHERE old = ?", ((old,) for old in gone))
    connection.executemany(
        "INSERT OR REPLACE INTO catch_up_moves VALUES (?, ?, ?)",
        (
            (old, current, looked)
            for old, (current, looked) in state.catch_up_moves.items()
            if previous.catch_up_moves.get(old) != (current, looked)
        ),
    )
    if state.catch_up_left != previous.catch_up_left:
        connection.execute("DELETE FROM catch_up_left_moves")
        connection.executemany(
            "INSERT INTO catch_up_left_moves VALUES (?, ?, ?)",
            (
                (key, old, looked)
                for key, pairs in sorted(state.catch_up_left.items())
                for old, looked in sorted(pairs)
            ),
        )
    if state.catch_up_unmatched != previous.catch_up_unmatched:
        connection.execute("DELETE FROM catch_up_unmatched")
        connection.executemany(
            "INSERT INTO catch_up_unmatched VALUES (?, ?)",
            (
                (key, zlib.compress(json.dumps(sorted(entries)).encode("utf-8")))
                for key, entries in sorted(state.catch_up_unmatched.items())
            ),
        )


def _claim_from_text(value: str | None) -> tuple[str, int] | None:
    if not value:
        return None
    try:
        document = json.loads(value)
        return str(document["owner"]), int(document["until_ns"])
    except (ValueError, KeyError, TypeError):
        return None


def _row_changed(
    known: FolderRecord | PlaylistRecord | None,
    record: FolderRecord | PlaylistRecord,
    full_pass_ns: int | None,
) -> bool:
    """0.8.64: whether ``record``'s row must be written: it is new, or what it says changed.

    The time a row was last checked (``checked_ns``) changes at every search, and writing it
    rewrote every row (25,264 folders and a 7 MB journal a search on production). Its only
    reader is a paused full listing that continues (``_Check._full_for``): it skips what it
    checked since it began (``full_pass_ns``). So the time is written only when that answer
    changes; a full listing that is not paused never reads it, and every older time is before
    the start of the next one."""

    if known is None or replace(known, checked_ns=record.checked_ns) != record:
        return True
    if full_pass_ns is None:
        return False
    return (known.checked_ns >= full_pass_ns) != (record.checked_ns >= full_pass_ns)


def _rebuild_older_format(connection: Any) -> None:
    """An index file of another format is a cache of another version: start it again."""

    tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master")}
    if "meta" not in tables:
        return
    row = connection.execute("SELECT value FROM meta WHERE name = 'format'").fetchone()
    if row is not None and row[0] == str(_FORMAT_VERSION):
        return
    # 0.8.64 (review fix): with what it found (the playlists to catch up and their evidence).
    connection.executescript(
        "DROP TABLE IF EXISTS folders; DROP TABLE IF EXISTS playlists; DROP TABLE IF EXISTS meta; "
        "DROP TABLE IF EXISTS catch_up; DROP TABLE IF EXISTS catch_up_moves; "
        "DROP TABLE IF EXISTS catch_up_left; DROP TABLE IF EXISTS catch_up_left_moves; "
        "DROP TABLE IF EXISTS catch_up_unmatched;"
    )


def _stamp_text(stamp: Stamp | None) -> str | None:
    return None if stamp is None else ",".join(str(value) for value in stamp)


def _stamp_from_text(text: str | None) -> Stamp | None:
    if not text:
        return None
    values = [int(value) for value in text.split(",")]
    if len(values) != 4:
        return None
    return values[0], values[1], values[2], values[3]


def _keys_blob(keys: PlaylistEntryKeys | None) -> bytes | None:
    if keys is None:
        return None
    document = {
        "readable": keys.readable,
        "paths": sorted(keys.paths),
        "file_uris": sorted(keys.file_uris),
        "unc_names": sorted(keys.unc_names),
    }
    return zlib.compress(json.dumps(document).encode("utf-8"))


def _keys_from_blob(blob: bytes | None) -> PlaylistEntryKeys | None:
    if blob is None:
        return None
    document = json.loads(zlib.decompress(blob).decode("utf-8"))
    return PlaylistEntryKeys(
        readable=bool(document["readable"]),
        paths=frozenset(document["paths"]),
        file_uris=frozenset(document["file_uris"]),
        unc_names=frozenset(document["unc_names"]),
    )


def _locale_encoding() -> str:
    import locale

    return locale.getencoding() if os.name == "nt" else "ascii"


# -- one index per database -----------------------------------------------------------------------

_INDEXES: dict[str, PlaylistIndex] = {}
# An in-memory database's index lives as long as its session factory.
_MEMORY_INDEXES: weakref.WeakKeyDictionary[object, PlaylistIndex] = weakref.WeakKeyDictionary()
_INDEXES_LOCK = threading.Lock()
# 0.9.10: the playlists this process wrote since a check read them (key, mark).
_WRITTEN: dict[str, str] = {}


def index_path_for(database: Path) -> Path:
    """The index's cache file beside ``database``."""

    return database.with_name(f"{database.stem}.playlist-index.sqlite3")


def playlist_index_for(session_factory: SessionFactory) -> PlaylistIndex:
    """This process's index of the database ``session_factory`` opens."""

    from beatneat.db.engine import database_path_of

    database = database_path_of(session_factory)
    with _INDEXES_LOCK:
        if database is None:
            index = _MEMORY_INDEXES.get(session_factory)
            if index is None:
                index = PlaylistIndex(
                    None,
                    estimate_folders=_estimate_for(weakref.ref(session_factory)),
                    moves_since=_moves_for(weakref.ref(session_factory)),
                )
                _MEMORY_INDEXES[session_factory] = index
            return index
        key = os.fspath(database)
        index = _INDEXES.get(key)
        if index is None:
            index = PlaylistIndex(
                _Store(index_path_for(database)),
                estimate_folders=_estimate_for(weakref.ref(session_factory)),
                moves_since=_moves_for(weakref.ref(session_factory)),
            )
            _INDEXES[key] = index
        return index


def playlist_written(path: Path) -> None:
    """0.9.10: BeatNeat published this playlist: the next check reads it again. It is noted for
    each database of this process, also when its index was not opened yet."""

    from beatneat.db.engine import session_factories

    key, mark = folder_key(os.fspath(path)), os.urandom(8).hex()
    _WRITTEN[key] = mark
    for factory in session_factories():
        playlist_index_for(factory)
    with _INDEXES_LOCK:
        stores = [index._store for index in _INDEXES.values() if index._store is not None]
    for store in stores:
        store.note_written(key, mark)


def _forget_written(check: _Check | None, store: _Store | None) -> None:
    """What a saved check read again is known. One written since then has another mark."""

    if check is None:
        return
    read = {
        key: mark
        for key, mark in check.written.items()
        if key in check.playlists and check.playlists[key].stamp != (0, 0, 0, 0)
    }
    for key, mark in read.items():
        if _WRITTEN.get(key) == mark:
            _WRITTEN.pop(key, None)
    if store is not None and read:
        store.forget_written(read)


def _estimate_for(
    factory: weakref.ReferenceType[SessionFactory],
) -> Callable[[], int | None]:
    def estimate() -> int | None:
        session_factory = factory()
        return None if session_factory is None else _inventory_folder_count(session_factory)

    return estimate


def _moves_for(factory: weakref.ReferenceType[SessionFactory]) -> MovesSince:
    def moves(sequence: int | None) -> tuple[int | None, dict[str, str]]:
        from beatneat.application.playlist_catch_up import moved_files_since

        session_factory = factory()
        if session_factory is None:
            return sequence, {}
        return moved_files_since(session_factory, sequence, limit=_MAX_CATCH_UP_MOVES)

    return moves


def forget_playlist_indexes() -> None:
    """Drop every index this process holds (tests; the cache files stay)."""

    with _INDEXES_LOCK:
        for index in _INDEXES.values():
            index.close()
        _INDEXES.clear()
        _MEMORY_INDEXES.clear()
        _WRITTEN.clear()


def _inventory_folder_count(session_factory: SessionFactory) -> int | None:
    """How many folders hold the Library's tracks, with the folders above them: the first
    search's estimate of how many folders it will list."""

    from sqlalchemy import select

    from beatneat.db.inventory_scope import library_files
    from beatneat.db.models import InventoryRecordModel

    folders: set[str] = set()
    with session_factory() as session:
        rows = session.scalars(select(InventoryRecordModel.path).where(*library_files(session)))
        for path in rows:
            folder = os.path.dirname(str(path))
            while folder and folder not in folders:
                folders.add(folder)
                parent = os.path.dirname(folder)
                if parent == folder:
                    break
                folder = parent
    return len(folders) or None


@dataclass(frozen=True, slots=True)
class PlaylistSearch:
    """How one review searches for playlists: the index and the settings it follows.

    0.8.64: ``kodi`` holds the enabled Kodi devices' playlist folders
    (``application/kodi_playlists``). They are outside the library and outside the index: each
    review lists the folders it needs directly."""

    index: PlaylistIndex
    use_index: bool = True
    full_listing_days: int = DEFAULT_FULL_LISTING_DAYS
    lanes: int = 8
    paused: Callable[[], bool] | None = None
    progress: SearchProgress | None = None
    kodi: tuple[KodiPlaylistSource, ...] = ()
    # 0.8.64: Check for new playlists (``playlist_index_check_mode``); Skip of a whole check an
    # Apply waits on, and who hears that one starts.
    check_mode: str = "each_apply"
    skip: Callable[[], bool] | None = None
    on_whole_check: Callable[[int | None], None] | None = None

    @property
    def targeted(self) -> bool:
        """An Apply checks only the moving songs' folders while the last whole check is recent."""

        return self.use_index and self.check_mode != "each_apply"

    def with_controls(
        self,
        *,
        paused: Callable[[], bool] | None = None,
        progress: SearchProgress | None = None,
        skip: Callable[[], bool] | None = None,
        on_whole_check: Callable[[int | None], None] | None = None,
    ) -> PlaylistSearch:
        return replace(
            self,
            paused=paused or self.paused,
            progress=progress or self.progress,
            skip=skip or self.skip,
            on_whole_check=on_whole_check or self.on_whole_check,
        )


def playlist_search_for(
    session_factory: SessionFactory, settings: object | None = None
) -> PlaylistSearch:
    """The search the saved settings choose (``settings`` when the caller has them loaded)."""

    from beatneat.application.kodi_playlists import kodi_playlist_sources
    from beatneat.application.parallel_work import read_lanes

    if settings is None:
        from beatneat.db.settings_repository import UserSettingsRepository

        with session_factory() as session:
            settings = UserSettingsRepository(session).load()
    return PlaylistSearch(
        index=playlist_index_for(session_factory),
        use_index=bool(getattr(settings, "playlist_index_enabled", True)),
        full_listing_days=int(
            getattr(settings, "playlist_index_full_listing_days", DEFAULT_FULL_LISTING_DAYS)
        ),
        lanes=read_lanes(settings),
        check_mode=str(getattr(settings, "playlist_index_check_mode", "background")),
        kodi=kodi_playlist_sources(settings),
    )


__all__ = [
    "DEFAULT_FULL_LISTING_DAYS",
    "PAUSED_MESSAGE",
    "SETTLE_SECONDS",
    "WHOLE_CHECK_FRESH_SECONDS",
    "CatchUpRecord",
    "FolderRecord",
    "KnownPlaylists",
    "PlaylistCheckBusy",
    "PlaylistIndex",
    "PlaylistRecord",
    "PlaylistSearch",
    "PlaylistSearchPaused",
    "SearchFacts",
    "folder_key",
    "forget_playlist_indexes",
    "index_path_for",
    "playlist_index_for",
    "playlist_search_for",
    "progress_words",
    "read_playlist_keys",
]
