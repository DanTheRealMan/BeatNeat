"""Read-only Inbox discovery. One folder of songs settles together."""

from __future__ import annotations

import ctypes
import stat
import sys
from collections import defaultdict
from collections.abc import Collection, Iterator, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Literal

from beatneat.application.companion_files import is_album_companion
from beatneat.application.intake_inbox import discover_intake_files
from beatneat.audio.media import is_library_directory_name, is_library_media_path
from beatneat.config import UserSettings
from beatneat.db.inventory_scope import normalize_path
from beatneat.domain.inbox import ArrivedSong, InboxChoices
from beatneat.filesystem.file_identity import path_facts

_MINUTE = 60_000_000_000
_DAY = 24 * 60 * _MINUTE
_SYSTEM_FILES = {"thumbs.db", "desktop.ini"}
_DOWNLOADS = {".part", ".partial", ".crdownload", ".download", ".tmp", ".!ut"}
_ARCHIVES = {".zip", ".7z", ".rar", ".tar", ".gz", ".bz2", ".xz"}
_VIDEOS = {".mp4", ".avi", ".mpg", ".mpeg", ".mov", ".wmv", ".m4v"}


@dataclass(frozen=True, slots=True)
class ArrivedAlbum:
    folder: Path
    songs: tuple[ArrivedSong, ...]
    last_change_ns: int

    def wait_for_rest(self, total: int, choices: InboxChoices, now: datetime) -> bool:
        return total > len(self.songs) and (
            int(now.timestamp() * 1e9) < self.last_change_ns + choices.album_wait_minutes * _MINUTE
        )


@dataclass(frozen=True, slots=True)
class Left:
    path: Path
    kind: Literal["archive", "video", "other"]


def _free(path: Path) -> bool:
    """An exclusive read probe, without creating, truncating or writing the file."""
    if sys.platform != "win32":
        import fcntl

        with path.open("rb") as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return False
            return True
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    pointer, word = ctypes.c_void_p, ctypes.c_uint32
    create.argtypes = [ctypes.c_wchar_p, word, word, pointer, word, word, pointer]
    create.restype = pointer
    handle = create(str(path), 0x80000000, 0, None, 3, 0x00200000, None)
    if handle == pointer(-1).value:
        return False
    kernel.CloseHandle.argtypes = [pointer]
    return bool(kernel.CloseHandle(handle))


def _folders(
    root: Path, closed: Collection[str] = frozenset()
) -> Iterator[tuple[Path, list[Path]]]:
    todo = [root]
    while todo:
        directory = todo.pop()
        if directory.is_symlink() or directory.is_junction():
            raise OSError
        files = []
        for entry in sorted(directory.iterdir()):
            info = entry.lstat()
            if (
                stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            ):
                continue
            if stat.S_ISDIR(info.st_mode):
                if is_library_directory_name(entry.name) and normalize_path(entry) not in closed:
                    todo.append(entry)
            elif stat.S_ISREG(info.st_mode):
                files.append(entry)
        yield directory, files


def _others(files: Sequence[Path]) -> Iterator[Left]:
    for path in files:
        suffix = path.suffix.casefold()
        if suffix in _ARCHIVES:
            yield Left(path, "archive")
        elif suffix in _VIDEOS:
            yield Left(path, "video")
        elif not (
            path.name.startswith(".")
            or path.name.casefold() in _SYSTEM_FILES
            or is_library_media_path(path)
            or is_album_companion(path)
            or suffix in _DOWNLOADS | {".log", ".lrc", ".pdf", ".cue", ".srt"}
        ):
            yield Left(path, "other")


def left_in(folder: Path) -> tuple[Left, ...]:
    return tuple(left for _, files in _folders(folder) for left in _others(files))


@dataclass(frozen=True, slots=True)
class Arrivals:
    """Everything in one Inbox folder. ``waiting``: songs that can't start yet, each with its
    reason. ``left``: files that are no songs. BeatNeat names them and never touches them."""

    ready: tuple[ArrivedAlbum, ...]
    waiting: tuple[ArrivedSong, ...]
    left: tuple[ArrivedSong, ...]


def _hold(path: Path, song: bool) -> tuple[str, int]:
    """Why this file can't be used yet ("" when it can), and when it last changed."""

    try:
        facts = path_facts(path)
    except OSError:
        return "in_use", sys.maxsize  # nobody knows when it changed, so not long ago
    if not facts or not facts.regular or facts.delete_pending:
        return "arriving", sys.maxsize
    latest = max(facts.modified_ns, facts.changed_unix_ns)
    if path.suffix.casefold() in _DOWNLOADS:
        return "unfinished", latest
    if not facts.size:
        return "empty" if song else "unfinished", latest
    return ("" if _free(path) else "in_use"), latest


def arrivals(
    folder: Path,
    choices: InboxChoices,
    now: datetime,
    *,
    inner: Collection[Path] = (),
    seen: Mapping[Path, ArrivedSong] | None = None,
) -> Arrivals:
    """Look at the folder with intake's media policy and this folder's own wait.

    ``inner``: Inbox folders inside this one; their songs are theirs. ``seen``: what was saved of
    the songs that were still arriving at the last check.

    An empty file, an unfinished download or a file that another program has open holds its album,
    for one day. Then the rest goes on without it. A time in the future says nothing about when a
    file last changed. Then the file counts as finished once it looks the same at two checks.
    """

    clock = int(now.timestamp() * 1e9)
    settle = choices.settle_minutes * _MINUTE
    soon = clock + settle  # the clocks of two computers are never quite the same
    settings = UserSettings(intake_folders=[str(folder)])
    groups: dict[Path, dict[Path, ArrivedSong]] = defaultdict(dict)
    if folder.is_symlink() or folder.is_junction():
        raise OSError
    closed = {normalize_path(path) for path in inner}
    for item in discover_intake_files(settings, now_ns=sys.maxsize):
        if item.path.suffix.casefold() not in _VIDEOS:
            groups[item.path.parent][item.path] = ArrivedSong(
                item.path, folder, item.size_bytes, item.modified_time_ns
            )

    def settled(latest: int, song: ArrivedSong | None) -> bool:
        if latest <= soon:
            return latest <= clock - settle
        before = None if seen is None or song is None else seen.get(song.path)
        if song is None:
            return True
        return (
            before is not None
            and before.changed_at is not None
            and (before.size_bytes, before.modified_time_ns)
            == (song.size_bytes, song.modified_time_ns)
            and abs(clock - int(before.changed_at.timestamp() * 1e9)) >= settle
        )

    ready: list[ArrivedAlbum] = []
    waiting: list[ArrivedSong] = []
    left: list[ArrivedSong] = []
    for directory, files in _folders(folder, closed):
        left.extend(_left(folder, files))
        songs = groups.get(directory, {})
        if not songs:
            continue
        stamp = directory.stat().st_mtime_ns
        latest = stamp if stamp <= soon else 0
        held: dict[Path, str] = {}
        for path in files:
            why, changed = _hold(path, path in songs)
            if why in ("empty", "unfinished", "in_use") and changed + _DAY <= clock:
                # Whoever began this doesn't go on. The other songs don't wait any longer.
                held[path] = f"alone:{why}"
                continue
            if not why and not settled(changed, songs.get(path)):
                why = "arriving"
            if why:
                held[path] = why
            if changed <= soon:
                latest = max(latest, changed)
        # Songs beside each other in the Inbox folder itself are no album. Each waits for itself,
        # or one that arrives every few minutes would keep all of them waiting for ever.
        blocked = directory != folder and (
            any(not why.startswith("alone:") for why in held.values())
            or latest > clock - settle
            or directory.stat().st_mtime_ns != stamp
        )
        good = []
        for path in sorted(songs):
            song = songs[path]
            why = held.get(path, "").removeprefix("alone:")
            if not why and not blocked and _same(path, song):
                good.append(song)
            else:
                waiting.append(replace(song, state="arriving", reason=why or "arriving"))
        if good:
            ready.append(ArrivedAlbum(directory, tuple(good), latest))
    return Arrivals(tuple(sorted(ready, key=lambda row: row.folder)), tuple(waiting), tuple(left))


def _same(path: Path, song: ArrivedSong) -> bool:
    try:
        info = path.stat()
    except OSError:
        return False
    return (info.st_size, info.st_mtime_ns) == (song.size_bytes, song.modified_time_ns)


def _left(folder: Path, files: Sequence[Path]) -> Iterator[ArrivedSong]:
    for item in _others(files):
        with suppress(OSError):
            info = item.path.stat()
            yield ArrivedSong(
                item.path, folder, info.st_size, info.st_mtime_ns, state="left", reason=item.kind
            )


def albums(folder: Path, choices: InboxChoices, now: datetime) -> tuple[ArrivedAlbum, ...]:
    """Only what can start now."""

    return arrivals(folder, choices, now).ready
