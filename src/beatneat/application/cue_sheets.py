"""Read names only from adjacent cue sheets. Never open a path supplied by a FILE line."""

from __future__ import annotations

import codecs
import ntpath
import os
import re
import stat
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from beatneat.application.companion_files import CompanionFileError, folder_paths
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
)
from beatneat.audio.cd_edition_toc import _open_snapshot
from beatneat.audio.formats import SUPPORTED_MEDIA_SUFFIXES
from beatneat.audio.unsupported_audio import UNSUPPORTED_AUDIO

_MAX_BYTES = 1024 * 1024
_FILE = re.compile(r'FILE\s+(?:"([^"]+)"|([^\s"]+))\s+[a-z][a-z0-9_-]*', re.IGNORECASE)
_OTHER = frozenset(
    [
        "CATALOG",
        "CDTEXTFILE",
        "FLAGS",
        "INDEX",
        "ISRC",
        "PERFORMER",
        "POSTGAP",
        "PREGAP",
        "REM",
        "SONGWRITER",
        "TITLE",
        "TRACK",
    ]
)


def _song(name: str) -> str:
    """A file name without its audio extension: a sheet made for ``Song.wav`` still means the
    song after it became ``Song.mp3``, and players look for it that way."""

    folded = name.casefold()
    stem, dot, suffix = folded.rpartition(".")
    known = f".{suffix}" in SUPPORTED_MEDIA_SUFFIXES or f".{suffix}" in UNSUPPORTED_AUDIO
    return stem if dot and known else folded


def _decoded(data: bytes) -> tuple[str, str]:
    """A sheet's text and the encoding that writes it back."""

    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16"), "utf-16"
    if data.startswith(codecs.BOM_UTF8):
        return data.decode("utf-8-sig"), "utf-8-sig"
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return data.decode("cp1252"), "cp1252"


def _file_names(data: bytes) -> frozenset[str]:
    text, _encoding = _decoded(data)
    if "\x00" in text:
        raise ValueError("Unexpected null in cue sheet.")
    names = set()
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if match := _FILE.fullmatch(line):
            name = ntpath.basename(match[1] or match[2])
            if (
                not name
                or name.endswith((" ", "."))
                or any(ord(char) < 32 or char in ":<>|?*" for char in name)
            ):
                raise ValueError("Missing or unclear file name.")
            names.add(name.casefold())
        elif line.split(maxsplit=1)[0].upper() not in _OTHER:
            raise ValueError("Unrecognized cue sheet line.")
    if not names:
        raise ValueError("No FILE lines.")
    return frozenset(names)


type _Stamp = tuple[int, int, int, int, int]


def _stamp(info: os.stat_result) -> _Stamp:
    if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_BYTES:
        raise ValueError("Not a small regular file.")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _read_bytes(path: Path, stamp: _Stamp) -> bytes:
    with _open_snapshot(path) as (stream, before):
        if _stamp(before) != stamp:
            raise ValueError("The cue sheet changed before opening.")
        data = stream.read(_MAX_BYTES)
    if len(data) != stamp[2]:
        raise ValueError("The cue sheet changed while reading.")
    return data


def _read_sheet(path: Path, stamp: _Stamp) -> frozenset[str]:
    return _file_names(_read_bytes(path, stamp))


def sheet_bytes(path: Path) -> bytes:
    """A cue sheet's content, read like the names above. ``ValueError`` or ``OSError``: no."""

    _assert_no_reparse_components(path)
    return _read_bytes(path, _stamp(path.lstat()))


@dataclass(frozen=True, slots=True)
class _Sheet:
    stamp: _Stamp | None
    names: frozenset[str] | None


@dataclass(frozen=True, slots=True)
class CueMatch:
    """Why a song's cue sheets matter: one names it, or one (or the folder) is unreadable."""

    kind: Literal["names", "unreadable", "folder"]
    sheet: str = ""


class CueSheetPlan:
    """Share reads within one plan. Recheck names and attributes before any proposed move."""

    def __init__(self) -> None:
        self._folders: dict[Path, dict[str, _Sheet]] = {}
        self.holds: dict[Path, str] = {}

    def hold(self, source: Path, *, recheck: bool = False) -> str | None:
        # A sheet can add a restriction during research. Its disappearance must
        # never release a path the person saw as held in the confirmed preview.
        if reason := self.reason(source, recheck=recheck):
            self.holds[source] = reason
        return self.holds.get(source)

    def reason(
        self,
        source: Path,
        *,
        siblings: Sequence[Path] | None = None,
        recheck: bool = False,
    ) -> str | None:
        found = self.match(source, siblings=siblings, recheck=recheck)
        if found is None:
            return None
        if found.kind == "folder":
            return "The folder could not be checked for cue sheets. Keep the song here."
        if found.kind == "unreadable":
            return (
                f"{found.sheet} could not be checked. Moving or renaming this song "
                "could break the cue sheet."
            )
        return (
            f"{found.sheet} names this file. Moving or renaming the song would break the cue sheet."
        )

    def match(
        self,
        source: Path,
        *,
        siblings: Sequence[Path] | None = None,
        recheck: bool = False,
    ) -> CueMatch | None:
        """The first cue sheet beside ``source`` that names it or cannot be read."""

        folder = source.parent
        previous = self._folders.get(folder)
        if previous is None or recheck:
            if siblings is None:
                try:
                    siblings = folder_paths(folder)
                except CompanionFileError:
                    return CueMatch("folder")
            current: dict[str, _Sheet] = {}
            for path in siblings:
                if path.suffix.casefold() != ".cue":
                    continue
                try:
                    _assert_no_reparse_components(path)
                    stamp = _stamp(path.lstat())
                except (MetadataMutationError, OSError, ValueError):
                    current[path.name] = _Sheet(None, None)
                    continue
                cached = previous.get(path.name) if previous is not None else None
                if cached is not None and cached.stamp == stamp:
                    current[path.name] = cached
                    continue
                try:
                    current[path.name] = _Sheet(stamp, _read_sheet(path, stamp))
                except (OSError, ValueError):
                    current[path.name] = _Sheet(stamp, None)
            self._folders[folder] = current
        for sheet, entry in self._folders[folder].items():
            if entry.names is None:
                return CueMatch("unreadable", sheet)
            if _song(source.name) in {_song(name) for name in entry.names}:
                return CueMatch("names", sheet)
        return None


_PLAN: ContextVar[CueSheetPlan | None] = ContextVar("full_auto_cue_plan", default=None)


def cue_plan() -> CueSheetPlan:
    return _PLAN.get() or CueSheetPlan()


@contextmanager
def cue_scope() -> Iterator[None]:
    """Share snapshots through nested conversion and tag previews in one invocation only."""
    token = _PLAN.set(cue_plan())
    try:
        yield
    finally:
        _PLAN.reset(token)
