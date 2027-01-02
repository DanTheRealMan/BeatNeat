"""What is in a music folder now, for a folder that may have moved.

A library scan leaves out what it can't read and says nothing about it. Here every folder that
could not be listed and every link is named, because nothing is known of the songs behind them:

* a folder that can't be read may hold any of the songs, so nothing is taken over until it can;
* a link (a symbolic link or a folder joined from another place) may lead back to the old folder,
  so it isn't opened and its songs are not taken over.

Hidden folders and BeatNeat's own unfinished copies are left out by the rules of the scan.
Only folder listings are read, no file is opened.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Literal, NamedTuple

from beatneat.application.check_steps import CheckStopped
from beatneat.application.volume_reachability import volume_answers, volume_root
from beatneat.audio.media import is_library_directory_name, is_library_media_path
from beatneat.db.inventory_scope import normalize_path

LISTING_LANES: Final = 8
# So many are named; all are counted.
MAX_NAMED: Final = 1_000
# Where Linux and macOS mount drives: a folder there disappears or is empty when its drive is
# disconnected, although the disk below it answers.
_MOUNT_FOLDERS: Final = ("/media", "/mnt", "/run/media", "/net", "/Volumes")

type OldPlace = Literal["gone", "empty", "same_folder", "still_there", "unsure", "out_of_reach"]


class FoundSong(NamedTuple):
    """One song file as its folder lists it."""

    path: str
    size: int
    modified_ns: int


@dataclass(slots=True)
class FolderListing:
    songs: dict[str, FoundSong] = field(default_factory=dict)
    # Two files whose names differ only in what the Library ignores (letter case on Windows).
    twins: set[str] = field(default_factory=set)
    unreadable: list[str] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    entries: int = 0


class _Folder(NamedTuple):
    songs: list[FoundSong]
    folders: list[str]
    links: list[str]
    unreadable: list[str]
    entries: int


def _read(folder: str, include_hidden: bool) -> _Folder:
    found = _Folder([], [], [], [], 0)
    count = 0
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                count += 1
                song = is_library_media_path(entry.name)
                if entry.is_symlink() or entry.is_junction():
                    if song or entry.is_dir():
                        found.links.append(entry.path)
                elif entry.is_dir(follow_symlinks=False):
                    if is_library_directory_name(entry.name, include_hidden=include_hidden):
                        found.folders.append(entry.path)
                elif song and entry.is_file(follow_symlinks=False):
                    try:
                        facts = entry.stat(follow_symlinks=False)
                    except OSError:
                        found.unreadable.append(entry.path)
                        continue
                    found.songs.append(FoundSong(entry.path, facts.st_size, facts.st_mtime_ns))
    except OSError:
        found.unreadable.append(folder)
    return found._replace(entries=count)


def list_folder(
    root: Path | str,
    *,
    include_hidden: bool = False,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int], None] | None = None,
    lanes: int = LISTING_LANES,
    one_is_enough: bool = False,
) -> FolderListing:
    """Every song file of ``root`` and all folders below it, by its Library key.
    ``one_is_enough``: stop as soon as there is a song."""

    listing = FolderListing()
    with ThreadPoolExecutor(lanes, thread_name_prefix="beatneat-folder-list") as pool:
        running: set[Future[_Folder]] = {pool.submit(_read, str(root), include_hidden)}
        waiting: list[str] = []
        try:
            while running:
                if is_cancelled is not None and is_cancelled():
                    raise CheckStopped
                done, running = wait(running, timeout=0.2, return_when=FIRST_COMPLETED)
                for future in done:
                    folder = future.result()
                    waiting.extend(folder.folders)
                    listing.links.extend(folder.links)
                    listing.unreadable.extend(folder.unreadable)
                    listing.entries += folder.entries
                    for song in folder.songs:
                        key = normalize_path(song.path)
                        if key in listing.songs:
                            listing.twins.add(key)
                        else:
                            listing.songs[key] = song
                if one_is_enough and listing.songs:
                    break
                while waiting and len(running) < 4 * lanes:
                    running.add(pool.submit(_read, waiting.pop(), include_hidden))
                if done and progress is not None:
                    progress(len(listing.songs))
        finally:
            for future in running:
                future.cancel()
    listing.links.sort()
    listing.unreadable.sort()
    return listing


def _same_folder(old: Path, new: Path) -> bool:
    """The one folder under two names (a drive letter and its network path)."""

    try:
        one, other = old.stat(), new.stat()
    except OSError:
        return False
    # Some network storage gives every folder the number 0, which says nothing.
    return bool(one.st_ino) and (one.st_dev, one.st_ino) == (other.st_dev, other.st_ino)


def _mount_folder(path: Path) -> bool:
    text = path.as_posix()
    return os.name != "nt" and any(text.startswith(place + "/") for place in _MOUNT_FOLDERS)


def look_at_old_place(
    old: Path,
    new: Path,
    songs: frozenset[str],
    *,
    include_hidden: bool = False,
    is_cancelled: Callable[[], bool] | None = None,
    answers: Callable[[Path], bool] = volume_answers,
    counting: bool = True,
) -> tuple[OldPlace, int]:
    """Whether the old folder is really gone, and how many of its ``songs`` are still there.

    Only ``gone`` and ``empty`` say so by themselves. ``unsure`` and ``out_of_reach`` look the
    same as a drive that is only disconnected, so the person has to say that it is gone for good.
    ``counting`` off: only the first answer, which the first song gives.
    """

    volume = volume_root(old)
    # A drive can keep its own list to itself and still show this folder. Both are asked with a
    # time limit: Windows takes 21 seconds to give up on a server that is gone.
    if not answers(volume) and not answers(old):
        return "out_of_reach", 0
    if _same_folder(old, new):
        return "same_folder", 0
    whole_drive = normalize_path(volume) == normalize_path(old)
    if not os.path.lexists(old):
        # The drive or share answers and does not have it. One folder up must be there too: a
        # drive that is mounted inside a folder takes everything above it along.
        known = os.path.isdir(old.parent) and not _mount_folder(old)
        return ("gone" if known and not whole_drive else "unsure"), 0
    listing = list_folder(
        old,
        include_hidden=include_hidden,
        is_cancelled=is_cancelled,
        one_is_enough=not counting,
    )
    left = len(songs & listing.songs.keys())
    if listing.songs:
        return "still_there", left
    if listing.unreadable or listing.links:
        return "out_of_reach", 0
    # A whole drive without the songs is another drive under the old letter, and a mount folder
    # without its drive is empty.
    sure = not whole_drive and not _mount_folder(old) and (os.name == "nt" or listing.entries > 0)
    return ("empty" if sure else "unsure"), 0


__all__ = [
    "LISTING_LANES",
    "MAX_NAMED",
    "FolderListing",
    "FoundSong",
    "OldPlace",
    "list_folder",
    "look_at_old_place",
]
