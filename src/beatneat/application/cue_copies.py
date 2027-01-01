"""What a cue sheet becomes when the songs it names are written to new files (0.9.11).

A sheet goes along when every song it names does, into one folder: a new sheet beside the new
files, with their names and nothing else changed. Loudness lines go when the sound changed, since
they were measured on the old one. The old sheet stays as it is. Where a sheet can't go along,
each song it names gets a reason in plain words.

This module only plans. The writer puts the new sheet down with the last of its songs and removes
it with that song's Undo.
"""

from __future__ import annotations

import ntpath
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from beatneat.application.companion_files import CompanionFileError, folder_paths, path_present
from beatneat.application.cue_sheets import _FILE, _decoded, _file_names, _song, sheet_bytes
from beatneat.application.metadata_mutation import MetadataMutationError

_KINDS: Final = {".mp3": "MP3", ".aif": "AIFF", ".aiff": "AIFF"}
_LOUDNESS: Final = re.compile(r"REM\s+(?:REPLAYGAIN|R128)_\S+", re.IGNORECASE)
_UNREADABLE: Final = "{sheet} can't be read, so it stays behind."
_NOT_ALL: Final = "{sheet} also names songs that don't go along, so it stays behind."
_TWO_FOLDERS: Final = "The songs of {sheet} go to different folders, so it stays behind."
_THERE: Final = "A file named {name} is already in the new folder, so {sheet} stays behind."
_TWO_SONGS: Final = "{sheet} names a song that is there in two formats, so it stays behind."


@dataclass(frozen=True, slots=True)
class CueCopy:
    sheet: Path
    target: Path
    data: bytes
    # The originals it names, in the order of the sheet. The new sheet is due when all are written.
    songs: tuple[Path, ...]


@dataclass(frozen=True, slots=True)
class CuePlan:
    copies: tuple[CueCopy, ...] = ()
    # For each original whose sheet stays behind: the reason.
    stays: Mapping[Path, str] = field(default_factory=dict)

    def copy_for(self, source: Path) -> CueCopy | None:
        return next((copy for copy in self.copies if source in copy.songs), None)


def cue_for_copies(targets: Mapping[Path, Path], *, changed: Collection[Path] = ()) -> CuePlan:
    """The new cue sheets for ``targets`` (original: new file). ``changed`` are the originals
    whose new file sounds different."""

    copies: list[CueCopy] = []
    stays: dict[Path, str] = {}
    folders: dict[Path, dict[Path, Path]] = {}
    for source, target in targets.items():
        if source.parent != target.parent or _song(source.name) != _song(target.name):
            folders.setdefault(source.parent, {})[source] = target
    taken: set[str] = set()
    for folder, going in folders.items():
        try:
            siblings = folder_paths(folder)
        except CompanionFileError:
            continue  # nothing can be written from a folder that can't be read
        for sheet in siblings:
            if sheet.suffix.casefold() != ".cue":
                continue
            found = _one(sheet, siblings, going, frozenset(changed), taken)
            if isinstance(found, CueCopy):
                taken.add(str(found.target).casefold())
                copies.append(found)
            else:
                songs, reason = found
                for song in songs:
                    stays.setdefault(song, reason)
    return CuePlan(tuple(copies), stays)


def _one(
    sheet: Path,
    siblings: Collection[Path],
    going: Mapping[Path, Path],
    changed: frozenset[Path],
    taken: Collection[str],
) -> CueCopy | tuple[tuple[Path, ...], str]:
    def reason(text: str, **more: str) -> str:
        return text.format(sheet=sheet.name, **more)

    try:
        data = sheet_bytes(sheet)
        names = _file_names(data)
    except (MetadataMutationError, OSError, ValueError):
        return tuple(going), reason(_UNREADABLE)
    songs: dict[str, Path] = {}
    missing = False
    for name in names:
        here = [path for path in siblings if path.name.casefold() == name]
        here = here or [path for path in siblings if path != sheet and _same_song(path, name)]
        if len(here) > 1:
            return tuple(it for it in here if it in going), reason(_TWO_SONGS)
        if here and here[0] in going:
            songs[name] = here[0]
        else:
            missing = True
    named = tuple(songs.values())
    if not named:
        return (), ""
    if missing:
        return named, reason(_NOT_ALL)
    parents = {going[song].parent for song in named}
    if len(parents) > 1:
        return named, reason(_TWO_FOLDERS)
    new_names = {name: going[song].name for name, song in songs.items()}
    text, order = _renamed(data, new_names, any(song in changed for song in named))
    stem = sheet.stem
    if len(set(named)) == 1 and _song(named[0].name) == sheet.stem.casefold():
        stem = going[named[0]].stem
    target = parents.pop() / f"{stem}{sheet.suffix}"
    if str(target).casefold() in taken or path_present(target):
        return named, reason(_THERE, name=target.name)
    return CueCopy(sheet, target, text, tuple(dict.fromkeys(songs[name] for name in order)))


def _same_song(path: Path, name: str) -> bool:
    return _song(path.name) == _song(name) and _song(path.name) != path.name.casefold()


def _renamed(data: bytes, names: Mapping[str, str], new_sound: bool) -> tuple[bytes, list[str]]:
    """The sheet with the new file names, and the old ones in their order."""

    text, encoding = _decoded(data)
    lines, order = [], []
    for raw in text.splitlines(keepends=True):
        line = raw.strip()
        if new_sound and _LOUDNESS.match(line):
            continue
        if match := _FILE.fullmatch(line):
            old = ntpath.basename(match[1] or match[2]).casefold()
            new = names[old]
            order.append(old)
            kind = _KINDS.get(Path(new).suffix.casefold(), "WAVE")
            start = raw[: len(raw) - len(raw.lstrip())]
            end = raw[len(raw.rstrip()) :]
            raw = f'{start}FILE "{new}" {kind}{end}'
        lines.append(raw)
    changed = "".join(lines)
    try:
        return changed.encode(encoding), order
    except UnicodeEncodeError:
        # An old code page that lacks a letter of the new name.
        return changed.encode("utf-8-sig"), order


__all__ = ["CueCopy", "CuePlan", "cue_for_copies"]
