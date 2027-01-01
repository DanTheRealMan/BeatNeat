"""Bounded, read-only supported-media discovery."""

from __future__ import annotations

import heapq
import os
import threading
from collections.abc import Callable, Iterable, Iterator
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol

from beatneat.audio.media import (
    is_hidden_or_staging_name,
    is_library_directory_name,
    is_library_media_path,
)
from beatneat.audio.unsupported_audio import unsupported_audio_format
from beatneat.domain.scope import OperationScope, ScanRoot
from beatneat.domain.work_folders import work_folder_id


@dataclass(frozen=True, slots=True)
class _CanonicalRoot:
    path: Path
    key: str
    recursive: bool


class CancellationToken(Protocol):
    """Minimal cooperative cancellation boundary for filesystem traversal."""

    def is_cancelled(self) -> bool:
        """Return whether traversal should stop at its next safe boundary."""
        ...


def discover_mp3_files(
    scope: OperationScope,
    *,
    cancellation_token: CancellationToken | None = None,
    on_unsupported: Callable[[Path], None] | None = None,
) -> Iterator[Path]:
    """Backward-compatible alias yielding supported audio files without following links.

    The implementation uses an explicit directory stack so very deep or very large directory
    trees do not consume Python call-stack space or require an in-memory file list. Missing and
    inaccessible directories are skipped; a persistence stage records those conditions.

    0.7.29: a file or folder whose name starts with "." (hidden on the NAS and to Plex) and the
    staging copies BeatNeat writes beside media are never yielded or entered
    (``is_hidden_or_staging_name``); a selected root itself may still be any folder.

    0.7.98 part B: ``on_unsupported`` is called with each audio file of a format
    BeatNeat does not read (``audio/unsupported_audio``: Shorten, WAV, DSD, disc images ...)
    that is not hidden or a staging copy, so a scan can list it instead of skipping it silently.
    """

    for path, _listed in discover_media_entries(
        scope, cancellation_token=cancellation_token, on_unsupported=on_unsupported
    ):
        yield path


discover_media_files = discover_mp3_files

# 0.8.36 (part RC): what a folder listing says of an entry the walk acts on.
_MEDIA: Final = 0
_UNSUPPORTED: Final = 1
_FOLDER: Final = 2
# Folder listings read ahead of the walk at most, and their entries at most (they wait in memory
# until the walk takes them); a folder with more entries than LISTING_ENTRIES_AHEAD is listed by
# the walk itself, streamed, as every folder was before.
LISTING_AHEAD: Final = 256
LISTING_ENTRIES_AHEAD: Final = 4096
LISTING_ENTRIES_WAITING: Final = 65_536
# On Windows a folder listing carries each file's size and modification time (the data
# FindNextFileW returns); elsewhere a listing has only names and kinds.
LISTING_HAS_STATS: Final = os.name == "nt"

# A hidden work folder is only reported, never entered. Retain its directory entry's
# string instead of constructing and immediately dismantling a Path for each one.
type _Entry = tuple[int, Path, os.stat_result | None] | str
type _Listing = list[_Entry]
# A read-ahead's answer that the walk lists the folder itself (too large, or not started).
_STREAM: Final = "stream"


def _open_folder(
    directory: Path,
    *,
    recursive: bool,
    unsupported: bool,
    cancellation_token: CancellationToken | None,
    include_hidden_folders: bool = False,
    follow_junctions: bool = True,
) -> Iterator[_Entry] | None:
    """One folder's entries the walk acts on, streamed in the listing's order (None: the folder
    cannot be listed): media files (with the listing's stat on Windows), unsupported audio files
    (``unsupported``) and the folders to enter (``recursive``), classified exactly as the walk
    always classified them. A cancel is noticed between any two entries (a huge folder of other
    files stops at once)."""

    try:
        entries = os.scandir(directory)
    except OSError:
        return None
    return _classified(
        entries,
        recursive=recursive,
        unsupported=unsupported,
        cancellation_token=cancellation_token,
        include_hidden_folders=include_hidden_folders,
        follow_junctions=follow_junctions,
    )


def _classified(
    entries: Any,
    *,
    recursive: bool,
    unsupported: bool,
    cancellation_token: CancellationToken | None,
    include_hidden_folders: bool,
    follow_junctions: bool,
) -> Iterator[_Entry]:
    with entries:
        for entry in entries:
            if _is_cancelled(cancellation_token):
                return
            if entry.is_file(follow_symlinks=False) and is_library_media_path(entry.name):
                listed: os.stat_result | None = None
                if LISTING_HAS_STATS:
                    # A minimal entry (a test's) may have no stat: the file is then asked.
                    with suppress(OSError, AttributeError):
                        listed = entry.stat(follow_symlinks=False)
                yield _MEDIA, Path(entry.path), listed
            elif (
                unsupported
                and _unsupported_audio(entry.name)
                and entry.is_file(follow_symlinks=False)
            ):
                yield _UNSUPPORTED, Path(entry.path), None
            elif (
                recursive
                and entry.is_dir(follow_symlinks=False)
                and (follow_junctions or not entry.is_junction())
                and is_library_directory_name(entry.name, include_hidden=include_hidden_folders)
            ):
                yield _FOLDER, Path(entry.path), None
            elif (
                recursive
                and work_folder_id(entry.name) is not None
                and entry.is_dir(follow_symlinks=False)
                and not entry.is_junction()
            ):
                yield entry.path


def scanned_entries(
    directory: Path, *, include_hidden_folders: bool = False
) -> Iterator[tuple[Path, bool]]:
    """What a library scan takes from one folder: its media files (False) and the folders it
    enters (True). Linked files, linked folders and a folder named like a song are neither.

    OSError: the folder can't be listed. For checks that must agree with the scan (0.9.10)."""

    for entry in _classified(
        os.scandir(directory),
        recursive=True,
        unsupported=False,
        cancellation_token=None,
        include_hidden_folders=include_hidden_folders,
        follow_junctions=True,
    ):
        if not isinstance(entry, str):
            kind, path, _listed = entry
            yield path, kind == _FOLDER


class _ListingAhead:
    """Folder listings read ahead of a walk by ``lanes`` threads (0.8.36, part RC).

    Listing a folder of a network share is a round trip, a library of 300,000 files has tens of
    thousands of folders, and the walk needs each folder only after the one before it. These
    threads list the folders the walk will ask for soonest: every known folder has its place in
    the walk (its position in the tree, the subfolders of a folder in the reverse of their
    listing order, as the walk's stack takes them), and the threads take the earliest place
    first. At most :data:`LISTING_AHEAD` listings and :data:`LISTING_ENTRIES_WAITING` entries
    wait; a folder of more than :data:`LISTING_ENTRIES_AHEAD` entries, or one no thread started,
    the walk lists itself, streamed. The walk's order, and so every result, stays the serial
    walk's."""

    def __init__(
        self,
        root: Path,
        *,
        lanes: int,
        unsupported: bool,
        cancellation_token: CancellationToken | None,
        include_hidden_folders: bool,
        follow_junctions: bool,
    ) -> None:
        self._unsupported = unsupported
        self._include_hidden_folders = include_hidden_folders
        self._follow_junctions = follow_junctions
        self._cancellation_token = cancellation_token
        self._condition = threading.Condition()
        self._places: dict[Path, tuple[int, ...]] = {root: ()}
        self._waiting: list[tuple[tuple[int, ...], Path]] = [((), root)]
        self._claimed: set[Path] = set()
        self._listing: set[Path] = set()
        self._ready: dict[Path, _Listing | str | None] = {}
        self._ready_entries = 0
        self._stopped = False
        self._threads = [
            threading.Thread(target=self._run, name=f"scan-listing-{index}", daemon=True)
            for index in range(max(1, lanes))
        ]
        for thread in self._threads:
            thread.start()

    def _full(self) -> bool:
        return (
            len(self._ready) + len(self._listing) >= LISTING_AHEAD
            or self._ready_entries >= LISTING_ENTRIES_WAITING
        )

    def _closed(self) -> bool:
        return self._stopped

    def _read(self, directory: Path) -> _Listing | str | None:
        """A thread's listing of ``directory``: its entries, None, or :data:`_STREAM` (too
        large: the walk streams it)."""

        entries = _open_folder(
            directory,
            recursive=True,
            unsupported=self._unsupported,
            cancellation_token=self._cancellation_token,
            include_hidden_folders=self._include_hidden_folders,
            follow_junctions=self._follow_junctions,
        )
        if entries is None:
            return None
        listing: _Listing = []
        try:
            for entry in entries:
                if len(listing) >= LISTING_ENTRIES_AHEAD or self._closed():
                    return _STREAM
                listing.append(entry)
        except OSError:
            return _STREAM  # the walk lists it again and meets the error where it always did
        finally:
            close = getattr(entries, "close", None)
            if callable(close):
                close()
        return listing

    def place(self, directory: Path, folders: list[Path]) -> None:
        """Give ``directory``'s subfolders (in listing order) their places in the walk."""

        with self._condition:
            self._place(directory, folders)
            self._condition.notify_all()

    def _place(self, directory: Path, folders: list[Path]) -> None:
        place = self._places.pop(directory, None)
        if place is None:
            return
        for rank, path in enumerate(reversed(folders)):
            child = (*place, rank)
            self._places[path] = child
            heapq.heappush(self._waiting, (child, path))

    def _run(self) -> None:
        while True:
            with self._condition:
                while not self._stopped and (not self._waiting or self._full()):
                    self._condition.wait()
                if self._stopped:
                    return
                _place, directory = heapq.heappop(self._waiting)
                if directory in self._claimed:
                    self._claimed.discard(directory)
                    continue
                self._listing.add(directory)
            from beatneat.application.parallel_work import read_slot

            with read_slot():
                listing = self._read(directory)
            with self._condition:
                self._listing.discard(directory)
                if self._closed():
                    return
                self._ready[directory] = listing
                if isinstance(listing, list):
                    self._ready_entries += len(listing)
                    self._place(
                        directory,
                        [
                            item[1]
                            for item in listing
                            if not isinstance(item, str) and item[0] == _FOLDER
                        ],
                    )
                self._condition.notify_all()

    def take(self, directory: Path) -> _Listing | str | None:
        """``directory``'s listing if a thread read it (waited for while being read), None when
        it cannot be listed, else :data:`_STREAM`: the walk lists it and then ``place``s its
        subfolders."""

        with self._condition:
            while directory in self._listing:
                self._condition.wait()
            if directory in self._ready:
                listing = self._ready.pop(directory)
                if isinstance(listing, list):
                    self._ready_entries -= len(listing)
                self._condition.notify_all()
                return listing
            self._claimed.add(directory)
            return _STREAM

    def close(self) -> None:
        with self._condition:
            self._stopped = True
            self._waiting.clear()
            self._ready.clear()
            self._condition.notify_all()
        for thread in self._threads:
            thread.join(timeout=5.0)


def discover_media_entries(
    scope: OperationScope,
    *,
    cancellation_token: CancellationToken | None = None,
    on_unsupported: Callable[[Path], None] | None = None,
    listing_lanes: int = 1,
    include_hidden_folders: bool = False,
    follow_junctions: bool = True,
    on_work_folder: Callable[[Path], None] | None = None,
    on_work_folder_name: Callable[[str], None] | None = None,
) -> Iterator[tuple[Path, os.stat_result | None]]:
    """``discover_mp3_files`` with what each folder listing said of the file (0.8.36, part RC).

    Yields each file with its listing's stat: its size and modification time from the folder
    listing itself on Windows (:data:`LISTING_HAS_STATS`), None elsewhere and for a selected
    file. A scan then tells an unchanged file without asking the share about each file again.
    ``listing_lanes`` above 1 reads folder listings ahead in that many threads
    (``_ListingAhead``); the files, their order and every ``on_unsupported`` call are the serial
    walk's, and a folder is still streamed (a million entries in bounded memory).
    ``on_work_folder`` (0.9.12): called with each hidden folder in which BeatNeat works beside
    songs. The walk never enters one. A scan collecting names can use ``on_work_folder_name``
    to avoid a round trip through Path.
    """

    selected_file_keys: set[str] = set()
    for selected in scope.selected_files:
        if _is_cancelled(cancellation_token):
            return
        if selected.is_file() and is_library_media_path(selected):
            file_key = _path_key(selected)
            if file_key not in selected_file_keys:
                selected_file_keys.add(file_key)
                yield selected, None
        elif on_unsupported is not None and _unsupported_audio(selected.name):
            with suppress(OSError):
                if selected.is_file():
                    on_unsupported(selected)

    unsupported = on_unsupported is not None
    for root in _canonical_roots(scope.roots):
        if _is_cancelled(cancellation_token):
            return
        ahead = (
            _ListingAhead(
                root.path,
                lanes=listing_lanes,
                unsupported=unsupported,
                cancellation_token=cancellation_token,
                include_hidden_folders=include_hidden_folders,
                follow_junctions=follow_junctions,
            )
            if listing_lanes > 1 and root.recursive
            else None
        )
        try:
            directories = [root.path]
            while directories:
                if _is_cancelled(cancellation_token):
                    return
                directory = directories.pop()
                read: _Listing | str | None = _STREAM if ahead is None else ahead.take(directory)
                entries: Iterable[_Entry] | None
                if read == _STREAM:
                    entries = _open_folder(
                        directory,
                        recursive=root.recursive,
                        unsupported=unsupported,
                        cancellation_token=cancellation_token,
                        include_hidden_folders=include_hidden_folders,
                        follow_junctions=follow_junctions,
                    )
                else:
                    entries = read if isinstance(read, list) else None
                if entries is None:
                    continue
                folders: list[Path] = []
                for entry in entries:
                    if _is_cancelled(cancellation_token):
                        return
                    if isinstance(entry, str):
                        if on_work_folder_name is not None:
                            on_work_folder_name(entry)
                        if on_work_folder is not None:
                            on_work_folder(Path(entry))
                        continue
                    kind, path, listed = entry
                    if kind == _MEDIA:
                        # 0.8.36: a file's key is needed only to leave out a selected file.
                        if not selected_file_keys or _path_key(path) not in selected_file_keys:
                            yield path, listed
                    elif kind == _UNSUPPORTED:
                        if on_unsupported is not None:
                            on_unsupported(path)
                    else:
                        directories.append(path)
                        if read == _STREAM and ahead is not None:
                            folders.append(path)
                if read == _STREAM and ahead is not None:
                    ahead.place(directory, folders)
        finally:
            if ahead is not None:
                ahead.close()


def _unsupported_audio(name: str) -> bool:
    """0.7.98 part B: an audio file of a format BeatNeat does not read."""

    return unsupported_audio_format(name) is not None and not is_hidden_or_staging_name(name)


def _is_cancelled(cancellation_token: CancellationToken | None) -> bool:
    return cancellation_token is not None and cancellation_token.is_cancelled()


def _canonical_roots(roots: tuple[ScanRoot, ...]) -> tuple[_CanonicalRoot, ...]:
    merged: dict[str, _CanonicalRoot] = {}
    for root in roots:
        key = _path_key(root.path)
        existing = merged.get(key)
        if existing is None:
            merged[key] = _CanonicalRoot(path=root.path, key=key, recursive=root.recursive)
        else:
            merged[key] = _CanonicalRoot(
                path=existing.path,
                key=key,
                recursive=existing.recursive or root.recursive,
            )

    candidates = tuple(merged.values())
    return tuple(
        candidate
        for candidate in candidates
        if not any(
            other.recursive and _is_descendant(candidate.key, other.key)
            for other in candidates
            if other.key != candidate.key
        )
    )


def _path_key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def _is_descendant(child_key: str, parent_key: str) -> bool:
    try:
        return os.path.commonpath((child_key, parent_key)) == parent_key
    except ValueError:
        return False
