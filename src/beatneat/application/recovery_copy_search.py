"""Replacement copies of damaged sources outside the Library: managed recovery and recycle bins.

0.7.98 part B. ``needs_good_copy`` (0.7.97 part A, ``application/replacement_copies``) searches
the Library only, but the clean copy of a damaged source may be elsewhere. Example: a track with
a truncated final frame in every backup sat as a clean 320 kbps copy in
``M:\\@Recycle\\MP3 Cleaner Recovery\\<version>\\<operation>\\Artist - Title.mp3``: a
managed-recovery folder the NAS's recycle bin kept.

``replacement_copy_search`` decides where else to look: the managed recovery folder (the backup
folder) and the recycle bins of the shares that hold it and the Library roots (QNAP ``@Recycle``,
Synology ``#recycle``; ``library_recovery_and_recycle``, default), the recovery folder only
(``library_and_recovery``), or nowhere (``library_only``). Each folder is walked once (bounded by
:data:`MAX_FILES` and :data:`MAX_SECONDS`) into a name index kept for :data:`INDEX_SECONDS`; a
damaged source's title (and act, when a name says "Artist - Title") finds the candidates, whose
length is read from their headers and compared. Read-only: a candidate is reported with how to
bring it back, never copied or restored automatically.

0.8.37 (part LA): two more recycle bins, for computers and servers other than a QNAP or Synology
NAS. A Samba share's ``.recycle`` folder (the ``vfs_recycle`` module: the folder tree kept, one
folder per user, or the files side by side) and a drive's Windows Recycle Bin (``$RECYCLE.BIN``,
one folder per user, each deleted file renamed ``$R`` plus six characters and its extension) are
walked whole. A Windows Recycle Bin file is indexed under the name its ``$I`` record keeps
(``M:\\$RECYCLE.BIN\\S-1-5-21-...\\$RA1B2C3.mp3`` as "Artist - Title.mp3"), so the title
search finds it; the candidate names that original file name (``original_name``).
"""

from __future__ import annotations

import os
import re
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Any, Final

from beatneat.application.recovery_root_names import RecoveryRootName
from beatneat.application.volume_reachability import volume_roots
from beatneat.audio.media import inspect_media, is_supported_media_path
from beatneat.domain.artist_names import artist_spelling_key
from beatneat.domain.title_repeats import repeat_key

MAX_FILES: Final = 400_000
MAX_SECONDS: Final = 180.0
INDEX_SECONDS: Final = 1_800.0
MAX_CANDIDATES: Final = 6
# Recycle bins that keep the deleted file's folder tree below them: QNAP and Synology NAS.
_TREE_RECYCLE_NAMES: Final = ("@Recycle", "#recycle")
# 0.8.37 (part LA): recycle bins walked whole: Samba's ``vfs_recycle`` folder (a tree, a folder
# per user, or flat) and a drive's Windows Recycle Bin (a folder per user, renamed files).
_WHOLE_RECYCLE_NAMES: Final = (".recycle", "$RECYCLE.BIN")
_RECYCLE_NAMES: Final = (*_TREE_RECYCLE_NAMES, *_WHOLE_RECYCLE_NAMES)
_RECYCLE_KEYS: Final = frozenset(name.casefold() for name in _RECYCLE_NAMES)
# A Windows Recycle Bin record ($I...) is small: its header and the original path (at most
# 32,767 UTF-16 characters, in practice a few hundred bytes).
_WINDOWS_RECORD_MAX_BYTES: Final = 70_000
_LEADING_TRACK: Final = re.compile(r"^\s*\d{1,3}(?:[-.]\d{1,3})?[\s._-]+")


@dataclass(slots=True)
class FolderIndex:
    """The audio files below one folder by their title key."""

    folder: str
    location: str
    built_at: float
    files: int = 0
    truncated: bool = False
    by_title: dict[str, list[tuple[str, str]]] = field(default_factory=dict)


_CACHE: dict[str, FolderIndex] = {}
_LOCK = threading.Lock()


def clear_cache() -> None:
    with _LOCK:
        _CACHE.clear()


def _name_parts(path: str) -> tuple[str, str]:
    """(title key, act key) of a file name: "Artist - Title" or a track-numbered "Title"."""

    stem = PureWindowsPath(path).stem
    stem = _LEADING_TRACK.sub("", stem)
    if " - " in stem:
        act, title = stem.split(" - ", 1)
        return repeat_key(title), artist_spelling_key(act)
    return repeat_key(stem), ""


def recycle_bin_folders(paths: Iterable[Path]) -> list[Path]:
    """The recycle-bin folders that may hold earlier copies of ``paths``' files, for each folder
    above a path (a share may be mounted at any of them), when they exist:

    * ``<folder>\\@Recycle\\<next folder>`` (QNAP) and ``<folder>\\#recycle\\<next folder>``
      (Synology), which keep the deleted file's folders: ``M:\\@Recycle\\MP3 Cleaner Recovery``
      for the recovery folder ``M:\\MP3 Cleaner Recovery\\v0.7.98``;
    * 0.8.37 (part LA): ``<folder>\\.recycle`` (a Samba share) and ``<folder>\\$RECYCLE.BIN``
      (Windows, at a drive's root), whole.

    A folder inside a recycle bin adds none.
    """

    found: list[Path] = []
    seen: set[str] = set()

    def add(candidate: Path) -> None:
        key = os.path.normcase(str(candidate))
        if key in seen:
            return
        seen.add(key)
        if _is_dir(candidate):
            found.append(candidate)

    for path in paths:
        parts = Path(path).parts
        if any(part.casefold() in _RECYCLE_KEYS for part in parts):
            continue
        for depth in range(len(parts) - 1):
            ancestor = Path(*parts[: depth + 1])
            for name in _TREE_RECYCLE_NAMES:
                add(ancestor / name / parts[depth + 1])
            for name in _WHOLE_RECYCLE_NAMES:
                add(ancestor / name)
    return found


def _is_dir(candidate: Path) -> bool:
    """Whether a recycle-bin folder exists (one check per candidate; tests replace it)."""

    try:
        return candidate.is_dir()
    except OSError:
        return False


def windows_recycled_name(path: str | Path) -> str | None:
    """The original file name of a Windows Recycle Bin file (``$RA1B2C3.mp3``), from its ``$I``
    record beside it (``$IA1B2C3.mp3``); None for any other file or an unreadable record.

    The record is version 1 (Windows Vista to 8.1: a 24-byte header, then the original path in 520
    bytes of UTF-16) or version 2 (Windows 10 and later: the header, the path's length in
    characters, then the path).
    """

    name = Path(path).name
    if len(name) < 3 or name[:2].upper() != "$R":
        return None
    record = Path(path).with_name("$I" + name[2:])
    try:
        with open(record, "rb") as stream:
            data = stream.read(_WINDOWS_RECORD_MAX_BYTES)
    except OSError:
        return None
    if len(data) < 28:
        return None
    version = int.from_bytes(data[:8], "little")
    if version == 1:
        raw = data[24 : 24 + 520]
    elif version == 2:
        characters = int.from_bytes(data[24:28], "little")
        raw = data[28 : 28 + 2 * characters]
    else:
        return None
    try:
        original = raw.decode("utf-16-le").split("\0", 1)[0]
    except UnicodeDecodeError:
        return None
    return PureWindowsPath(original).name or None


def _build(folder: Path, location: str, clock: Callable[[], float]) -> FolderIndex:
    index = FolderIndex(folder=str(folder), location=location, built_at=clock())
    started = clock()
    stack = [folder]
    while stack:
        if index.files >= MAX_FILES or clock() - started > MAX_SECONDS:
            index.truncated = True
            break
        directory = stack.pop()
        try:
            with os.scandir(directory) as iterator:
                entries = list(iterator)
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    stack.append(Path(entry.path))
                elif (
                    entry.is_file(follow_symlinks=False)
                    and is_supported_media_path(entry.name)
                    and not entry.name.upper().startswith("$I")
                ):
                    index.files += 1
                    # 0.8.37 (part LA): a Windows Recycle Bin file by the name it had.
                    original = windows_recycled_name(entry.path)
                    title, act = _name_parts(original or entry.path)
                    if title:
                        index.by_title.setdefault(title, []).append((entry.path, act))
            except OSError:
                continue
    return index


def folder_index(
    folder: Path, location: str, *, clock: Callable[[], float] = time.monotonic
) -> FolderIndex:
    """The (cached) name index of one folder."""

    key = os.path.normcase(str(folder))
    with _LOCK:
        cached = _CACHE.get(key)
        if cached is not None and clock() - cached.built_at <= INDEX_SECONDS:
            return cached
    built = _build(folder, location, clock)
    with _LOCK:
        _CACHE[key] = built
    return built


def search_folders(settings: Any, library_roots: Sequence[Path]) -> list[tuple[Path, str]]:
    """The folders ``replacement_copy_search`` names: (folder, location)."""

    mode = getattr(settings, "replacement_copy_search", "library_recovery_and_recycle")
    if mode == "library_only":
        return []
    folders: list[tuple[Path, str]] = []
    backup = getattr(settings, "backup_directory", None)
    backup_path = Path(backup).expanduser() if backup else None
    managed = [backup_path] if backup_path is not None else []
    locations = volume_roots(path for path in library_roots if path.is_absolute())
    if backup_path is not None and backup_path.name.casefold() in {
        name.casefold() for name in RecoveryRootName
    }:
        locations.insert(0, backup_path.parent)
    for parent in locations:
        for name in RecoveryRootName:
            candidate = parent / name
            if not any(
                candidate.is_relative_to(root) or root.is_relative_to(candidate)
                for root in library_roots
            ):
                managed.append(candidate)
    seen: set[str] = set()
    for path in managed:
        key = os.path.normcase(str(path))
        if key not in seen:
            seen.add(key)
            if _is_dir(path):
                folders.append((path, "managed_recovery"))
    if mode == "library_recovery_and_recycle":
        folders.extend(
            (folder, "recycle_bin") for folder in recycle_bin_folders([*managed, *library_roots])
        )
    return folders


def recovery_candidates(
    *,
    title: str | None,
    artist: str | None,
    duration_seconds: float | None,
    damaged_path: str,
    folders: Sequence[tuple[Path, str]],
    tolerance_seconds: float = 3.0,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The copies of one damaged source in ``folders`` (by its title and act, its length within
    the tolerance), best first, and each folder's search facts."""

    title_key = repeat_key(title or "")
    if not title_key:
        title_key = _name_parts(damaged_path)[0]
    act_key = artist_spelling_key(artist or "")
    found: list[dict[str, Any]] = []
    searched: list[dict[str, Any]] = []
    damaged_key = os.path.normcase(damaged_path)
    for folder, location in folders:
        index = folder_index(folder, location, clock=clock)
        searched.append(
            {
                "folder": index.folder,
                "location": location,
                "files": index.files,
                "truncated": index.truncated,
            }
        )
        for path, act in index.by_title.get(title_key, []):
            if os.path.normcase(path) == damaged_key:
                continue
            if act and act_key and act != act_key:
                continue
            try:
                size = os.stat(path).st_size
            except OSError:
                continue
            if size == 0:
                continue
            inspected = inspect_media(path)
            length = inspected.technical.duration_seconds
            if (
                duration_seconds is not None
                and length is not None
                and abs(length - duration_seconds) > tolerance_seconds
            ):
                continue
            bitrate = inspected.technical.bitrate
            original_name = windows_recycled_name(path)
            found.append(
                {
                    "path": path,
                    **({"original_name": original_name} if original_name else {}),
                    "proof": "same_name_and_length" if length is not None else "same_name",
                    "location": location,
                    "duration_seconds": length,
                    "bitrate_kbps": None if not bitrate else round(bitrate / 1000),
                    "lossless": Path(path).suffix.casefold() in {".flac", ".ape"},
                    "size_bytes": size,
                    "integrity": "not_checked",
                    "bring_back": (
                        "Copy this file beside the damaged file under a new name, or "
                        "preview restoring it if it is in the recovery folder. Scan and "
                        "audit it, then preview the replacement in Duplicates."
                    ),
                }
            )
    found.sort(
        key=lambda item: (
            0 if item["lossless"] else 1,
            -float(item["bitrate_kbps"] or 0),
            str(item["path"]),
        )
    )
    return found[:MAX_CANDIDATES], searched


__all__ = [
    "INDEX_SECONDS",
    "MAX_CANDIDATES",
    "MAX_FILES",
    "MAX_SECONDS",
    "FolderIndex",
    "clear_cache",
    "folder_index",
    "recovery_candidates",
    "recycle_bin_folders",
    "search_folders",
    "windows_recycled_name",
]
