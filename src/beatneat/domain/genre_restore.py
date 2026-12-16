"""Choosing a file's real genre from its sources (0.8.21; ruling dm).

``library.genres.repair`` restores the real genre of a file whose genre is junk or missing, from
its sources in order (``genre_restore_sources``, default MusicBrainz, then the
earliest pre-write backup, then a mirror copy). Each source's value is normalised the same way:

* an ID3v1 numeric genre ("(17)") becomes its name ("Rock");
* a junk genre (``junk_genres``) or a junk component of a joined value is dropped;
* "Unknown", empty and similar values name no genre; "Other" is used only when no source has
  anything else;
* the spelling rule (``genre_spelling``) gives the canonical spelling.

The first source with a value wins. A file no source can fill is left alone ("No source").
"""

from __future__ import annotations

import ntpath
import posixpath
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import PureWindowsPath
from typing import Any, Final, Literal

from beatneat.domain.genre_policy import (
    GenrePolicy,
    placeholder_genre,
)

type GenreSource = Literal["musicbrainz", "backups", "mirrors"]
GENRE_SOURCES: Final[tuple[GenreSource, ...]] = ("musicbrainz", "backups", "mirrors")
type RepairReason = Literal[
    "junk", "missing", "spelling", "merge", "list", "descriptor", "holiday", "refused", "lost"
]
REPAIR_REASONS: Final[tuple[RepairReason, ...]] = (
    "junk",
    "missing",
    "spelling",
    "merge",
    "list",
    "descriptor",
    "holiday",
    "refused",
    # 0.8.37 part QX: genres an older non-ID3 write lost (application/genre_loss).
    "lost",
)
# The source a spelling row's value comes from (the library's most common spelling).
SPELLING_SOURCE: Final = "spelling"
# The user-facing names (the UI never shows the keys alone).
SOURCE_LABELS: Final[dict[str, str]] = {
    "musicbrainz": "MusicBrainz",
    "backups": "Earliest backup",
    "mirrors": "Mirror copy",
    SPELLING_SOURCE: "Most common spelling",
    "merge": "Genre merges",
    "value": "The file's own value",
    "album_title": "Album or title",
    "none": "No source",
}
REASON_LABELS: Final[dict[str, str]] = {
    "junk": "Junk genre",
    "missing": "No genre",
    "spelling": "Minority spelling",
    "merge": "Merged name",
    "list": "Several genres in one value",
    "descriptor": "Descriptor without a style",
    "holiday": "Holiday",
    "refused": "Refused: the rules would change its letters",
    "lost": "Genres an older write lost",
}


@dataclass(frozen=True, slots=True)
class MirrorRoot:
    """One ``genre_restore_mirror_roots`` line: a Library root and the folder mirroring it."""

    library_root: str
    mirror_root: str

    @property
    def text(self) -> str:
        return f"{self.library_root}={self.mirror_root}"


def _windows_style(value: str) -> bool:
    return bool(PureWindowsPath(value).drive)


def _absolute(value: str) -> bool:
    """A drive or share path (Windows), or an absolute POSIX path (the Linux CI's folders)."""

    if _windows_style(value):
        return PureWindowsPath(value).is_absolute()
    return posixpath.isabs(value)


def parse_mirror_root(line: str) -> MirrorRoot:
    """``"M:\\Music=D:\\Backup\\Music"`` -> a ``MirrorRoot``; refuses anything else."""

    text = line.strip()
    library, separator, mirror = text.partition("=")
    library = library.strip()
    mirror = mirror.strip()
    library = library.rstrip("\\/") or library
    mirror = mirror.rstrip("\\/") or mirror
    if not separator or not library or not mirror:
        raise ValueError(
            "A mirror line is '<library root>=<mirror folder>', for example "
            "'M:\\Music=D:\\Backup\\Music'."
        )
    if not _absolute(library) or not _absolute(mirror):
        raise ValueError("Both folders of a mirror line are absolute (a drive or a share).")
    module = ntpath if _windows_style(library) else posixpath
    if module.normcase(library) == module.normcase(mirror):
        raise ValueError("A mirror folder is not its own Library root.")
    return MirrorRoot(library, mirror)


def mirror_paths(path: str, roots: Iterable[MirrorRoot]) -> list[tuple[MirrorRoot, str]]:
    """Where each mirror would hold ``path`` (the same path relative to its Library root)."""

    found: list[tuple[MirrorRoot, str]] = []
    for root in roots:
        module = ntpath if _windows_style(root.library_root) else posixpath
        folded = module.normcase(path)
        prefix = module.normcase(root.library_root).rstrip(module.sep) + module.sep
        if folded.startswith(prefix):
            relative = path[len(prefix) :]
            target = ntpath if _windows_style(root.mirror_root) else posixpath
            parts = relative.replace(chr(92), "/").split("/")
            found.append((root, target.join(root.mirror_root, *parts)))
    return found


@dataclass(frozen=True, slots=True)
class SourceValue:
    """One source's genre for a file, with its evidence (``detail``: what it was read from)."""

    source: GenreSource
    raw: str | None
    detail: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class GenreChoice:
    """The chosen genre (``None``: no source), where it came from and what every source said.

    ``parts`` are every genre the chosen source's value names after normalisation (a list value
    names several; one genre is written and the rest are "more genres possible")."""

    value: str | None
    source: str
    detail: Mapping[str, Any]
    considered: tuple[dict[str, Any], ...]
    parts: tuple[str, ...] = ()


# Picks the most applicable of several genres (the plan's evidence); the default keeps the
# library's most common spelling order only when nothing better is known.
type PartChooser = Callable[[tuple[str, ...]], str]


def canonical_parts(raw: str | None, policy: GenrePolicy) -> tuple[str, ...]:
    """The genres a value names, normalised (``GenrePolicy.parts``)."""

    return policy.parts(raw)


def normalised_value(
    raw: str | None, policy: GenrePolicy, choose: PartChooser | None = None
) -> str | None:
    """A source's genre as the repair would write it: one genre (``None``: no usable value).
    A value naming several genres gives the most applicable (``choose``)."""

    parts = canonical_parts(raw, policy)
    if not parts:
        return None
    if len(parts) == 1 or choose is None:
        return parts[0]
    return choose(parts)


def choose_genre(
    values: Iterable[SourceValue], policy: GenrePolicy, choose: PartChooser | None = None
) -> GenreChoice:
    """The first source (in the order given) with a usable value; "Other" (when it is not junk)
    only as a last resort."""

    items = list(values)
    parts = [canonical_parts(item.raw, policy) for item in items]
    chosen = [
        None if not names else names[0] if len(names) == 1 or choose is None else choose(names)
        for names in parts
    ]
    considered = tuple(
        {
            **dict(item.detail),
            "source": item.source,
            "raw": item.raw,
            "value": value,
            **({"parts": list(names)} if len(names) > 1 else {}),
        }
        for item, value, names in zip(items, chosen, parts, strict=True)
    )
    other: tuple[SourceValue, str, tuple[str, ...]] | None = None
    for item, value, names in zip(items, chosen, parts, strict=True):
        if value is None:
            continue
        if placeholder_genre(value) == "other":
            if other is None:
                other = (item, value, names)
            continue
        return GenreChoice(value, item.source, dict(item.detail), considered, names)
    if other is not None:
        return GenreChoice(other[1], other[0].source, dict(other[0].detail), considered, other[2])
    return GenreChoice(None, "none", {}, considered)


def ordered_sources(names: Iterable[str]) -> tuple[GenreSource, ...]:
    """``genre_restore_sources`` as a tuple of known sources, each once, in order."""

    seen: list[GenreSource] = []
    for name in names:
        for source in GENRE_SOURCES:
            if name == source and source not in seen:
                seen.append(source)
    return tuple(seen)


__all__ = [
    "GENRE_SOURCES",
    "REASON_LABELS",
    "REPAIR_REASONS",
    "SOURCE_LABELS",
    "SPELLING_SOURCE",
    "GenreChoice",
    "GenreSource",
    "MirrorRoot",
    "PartChooser",
    "RepairReason",
    "SourceValue",
    "canonical_parts",
    "choose_genre",
    "mirror_paths",
    "normalised_value",
    "ordered_sources",
    "parse_mirror_root",
]
