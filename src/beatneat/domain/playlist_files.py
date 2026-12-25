"""Rewrite only exact local path entries in supported text playlists.

0.8.64: a playlist whose entries name files in another program's path form (Kodi's, by its
folder mappings) is read and rewritten through an :class:`EntryForm`: it turns an entry into
this computer's path, spells a new path in the entry's own form and says when an entry it
cannot read may name a changed file. Everything else, every other byte included, is the same.
"""

from __future__ import annotations

import locale
import os
import re
from codecs import BOM_UTF8, BOM_UTF16_BE, BOM_UTF16_LE
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Protocol
from unicodedata import category
from urllib.parse import unquote, urlsplit

PLAYLIST_SUFFIXES = frozenset({".m3u", ".m3u8"})
_RECORD = re.compile(r"([^\r\n]*)(\r\n|\r|\n|$)")
_SCHEME = re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]*:")
_TRACK_DIRECTIVES = ("#EXTINF:", "#EXTVLCOPT:", "#EXTGRP:")


class PlaylistFormatError(ValueError):
    """A playlist cannot be read or edited safely for the reviewed path change."""


@dataclass(frozen=True, slots=True)
class PlaylistEntryChange:
    """One occurrence identified by its original one-based line number."""

    line: int
    before: str
    after: str | None


@dataclass(frozen=True, slots=True)
class PlaylistRewrite:
    data: bytes
    entries: tuple[PlaylistEntryChange, ...]


class EntryForm(Protocol):
    """0.8.64: how a playlist names files when that is not this computer's path form."""

    def local_path(self, line: str) -> Path | None:
        """The file an entry names, as this computer reaches it (None: no file it can name)."""
        ...

    def spell(self, line: str, source: Path, target: Path) -> str:
        """``target`` in the form ``line`` names ``source``; :class:`PlaylistFormatError` when
        it has none."""
        ...

    def unsupported(self, line: str, keys: Collection[str], names: Collection[str]) -> str | None:
        """Why an entry :meth:`local_path` cannot read may still name a changed file (its path
        key in ``keys`` or its file name, folded, in ``names``); None when it cannot."""
        ...

    def refusal(self, line: str) -> str | None:
        """Why a playlist that holds this entry is never edited at all (None: it may be)."""
        ...


def playlist_entry_source_key(
    playlist: Path, entry: PlaylistEntryChange, form: EntryForm | None = None
) -> str | None:
    before = _entry_path(playlist, entry.before, form)
    return None if before is None else _path_key(before)


def playlist_path_key(path: Path) -> str:
    """0.9.8: how an entry's file and a changed file are compared (the key of
    :func:`playlist_entry_source_key`)."""
    return _path_key(path)


def playlist_entry_matches_change(
    playlist: Path,
    entry: PlaylistEntryChange,
    source: Path,
    target: Path | None,
    form: EntryForm | None = None,
) -> bool:
    """Validate a serialized edit's local paths against its parent track change."""
    if playlist_entry_source_key(playlist, entry, form) != _path_key(source):
        return False
    if entry.after is None or target is None:
        return entry.after is None and target is None
    after = _entry_path(playlist, entry.after, form)
    return after is not None and _path_key(after) == _path_key(target)


class PlaylistChanges(Mapping[Path, Path | None]):
    """0.9.9: changed files (each with its new path; None: removed), with what comparing a
    playlist's entries with them needs. Prepared once, however many playlists are read."""

    def __init__(self, changes: Mapping[Path, Path | None]) -> None:
        self._changes = dict(changes)
        self.replacements = {_path_key(path): target for path, target in self._changes.items()}
        self.sources = {_path_key(path): path for path in self._changes}
        self.names = {path.name.casefold() for path in self._changes}
        self.drive_names = {
            path.name.casefold() for path in self._changes if path.drive.endswith(":")
        }
        self._key_names = {key.rpartition(os.sep)[2] for key in self.replacements}

    @classmethod
    def of(cls, changes: Mapping[Path, Path | None]) -> PlaylistChanges:
        return changes if isinstance(changes, cls) else cls(changes)

    def __getitem__(self, path: Path) -> Path | None:
        return self._changes[path]

    def __iter__(self) -> Iterator[Path]:
        return iter(self._changes)

    def __len__(self) -> int:
        return len(self._changes)

    def may_name_one(self, line: str) -> bool:
        """Whether an entry in this computer's path form can name a changed file, by its file
        name alone. True for every entry that needs a closer look: a ``file:`` address, a
        network path, and one that ends in a folder or in a name with a colon."""

        if line.startswith(("\\\\", "//")) or line[:5].casefold() == "file:":
            return True
        name = line[max(line.rfind("/"), line.rfind("\\")) + 1 :]
        return name in {"", ".", ".."} or ":" in name or os.path.normcase(name) in self._key_names


def _entry_path(playlist: Path, line: str, form: EntryForm | None) -> Path | None:
    return _local_path(playlist.parent, line) if form is None else form.local_path(line)


def rewrite_playlist(
    playlist: Path,
    data: bytes,
    changes: Mapping[Path, Path | None],
    *,
    report_unsupported: bool = False,
    form: EntryForm | None = None,
    encoding: str | None = None,
) -> PlaylistRewrite | None:
    """Return exact replacement bytes, reporting unsupported entries during preview.

    0.8.64: with ``form``, entries are read and spelled in that form (Kodi's path form).
    0.9.9: ``encoding``: the one this playlist was read in before (:func:`unmarked_encoding`)."""
    if not changes or playlist.suffix.casefold() not in PLAYLIST_SUFFIXES:
        return None
    decoded = _decode(playlist, data, encoding)
    if decoded is None:
        if report_unsupported:
            reason = (
                "M3U8 playlists need valid UTF-8 text."
                if playlist.suffix.casefold() == ".m3u8"
                else "The playlist needs a supported text encoding."
            )
            raise PlaylistFormatError(reason)
        return None
    bom, encoding, text = decoded
    if "\x00" in text:
        if report_unsupported:
            reason = "The playlist contains null bytes."
            if not bom:
                reason += " UTF-16 playlists need a byte-order mark."
            raise PlaylistFormatError(reason)
        return None
    records = [(line, ending) for line, ending in _RECORD.findall(text) if line or ending]
    hls = any(line.upper().startswith("#EXT-X-") for line, _ in records)
    if hls and not report_unsupported:
        return None

    prepared = PlaylistChanges.of(changes)
    replacements, sources = prepared.replacements, prepared.sources
    drive_filenames: set[str] = set()
    if report_unsupported and form is not None:
        # Any changed file's name: an entry in another form can name a file on any drive.
        drive_filenames = prepared.names
    elif report_unsupported and os.name == "nt":
        drive_filenames = prepared.drive_names
    rewritten = [line + ending for line, ending in records]
    entries: list[PlaylistEntryChange] = []
    track_directives: list[int] = []
    for index, (line, ending) in enumerate(records):
        if not line or line.startswith("#"):
            if line.upper().startswith(_TRACK_DIRECTIVES):
                track_directives.append(index)
            continue
        if form is None and not prepared.may_name_one(line):
            track_directives.clear()
            continue
        path = _entry_path(playlist, line, form)
        key = None if path is None else _path_key(path)
        if key is not None and key in replacements:
            if hls:
                raise PlaylistFormatError("HLS playlist entries need manual review.")
            target = replacements[key]
            if target is None:
                for directive_index in track_directives:
                    rewritten[directive_index] = ""
                rewritten[index] = ""
                entries.append(PlaylistEntryChange(index + 1, line, None))
            else:
                replacement = (
                    _spell_destination(line, target, parent=playlist.parent)
                    if form is None
                    else form.spell(line, sources[key], target)
                )
                if replacement != line:
                    rewritten[index] = replacement + ending
                    entries.append(PlaylistEntryChange(index + 1, line, replacement))
        elif report_unsupported:
            unsupported = (
                _unsupported_path(playlist.parent, line, replacements, drive_filenames)
                if form is None
                else form.unsupported(line, replacements, drive_filenames)
            )
            if unsupported is not None:
                raise PlaylistFormatError(unsupported)
        track_directives.clear()

    if not entries:
        return None
    if form is not None:
        for line, _ending in records:
            refusal = None if not line or line.startswith("#") else form.refusal(line)
            if refusal is not None:
                if report_unsupported:
                    raise PlaylistFormatError(refusal)
                return None
    try:
        if text.encode(encoding) != data[len(bom) :]:
            raise PlaylistFormatError("The existing playlist bytes cannot be preserved.")
        updated_text = "".join(rewritten)
        updated = updated_text.encode(encoding)
        if updated.decode(encoding) != updated_text:
            raise PlaylistFormatError("The new path cannot use the existing playlist encoding.")
        return PlaylistRewrite(bom + updated, tuple(entries))
    except UnicodeEncodeError as exc:
        raise PlaylistFormatError(
            "The new path cannot use the existing playlist encoding."
        ) from exc


def replace_playlist_lines(
    playlist: Path,
    data: bytes,
    lines: Mapping[int, tuple[Collection[str], str]],
    *,
    encoding: str | None = None,
) -> bytes:
    """0.9.8: ``data`` with numbered lines replaced (one-based, as :class:`PlaylistEntryChange`
    counts them). Each line's text must be one of the texts given for it, and it becomes the
    new text. The line endings, the encoding, a byte-order mark and every other byte stay.
    0.9.9: ``encoding``: the one the playlist was read in before (:func:`unmarked_encoding`)."""

    bom, encoding, records = _records(playlist, data, encoding)
    rewritten = [line + ending for line, ending in records]
    for number, (allowed, text) in lines.items():
        if not 1 <= number <= len(records) or records[number - 1][0] not in allowed:
            raise PlaylistFormatError("A playlist entry is no longer as BeatNeat read it.")
        rewritten[number - 1] = text + records[number - 1][1]
    return _encoded(bom, encoding, "".join(rewritten))


def split_playlist_lines(
    playlist: Path, data: bytes, groups: Iterable[Mapping[int, tuple[str, str]]]
) -> Iterator[bytes]:
    """0.9.8: ``data`` once for each group of line changes (line: before, after), with only
    that group's lines changed, one version at a time. The playlist is read once, however many
    groups there are, and only one version is held at a time."""

    bom, encoding, records = _records(playlist, data)
    encoded = [bom, *((line + ending).encode(encoding) for line, ending in records)]
    if b"".join(encoded) != data:
        raise PlaylistFormatError("The existing playlist bytes cannot be preserved.")
    for group in groups:
        parts = list(encoded)
        for number, (before, after) in group.items():
            if not 1 <= number <= len(records) or records[number - 1][0] != before:
                raise PlaylistFormatError("A playlist entry is no longer as BeatNeat read it.")
            parts[number] = _encoded(b"", encoding, after + records[number - 1][1])
        yield b"".join(parts)


def _records(
    playlist: Path, data: bytes, encoding: str | None = None
) -> tuple[bytes, str, list[tuple[str, str]]]:
    """The playlist's byte-order mark, encoding and lines, read as :func:`rewrite_playlist`
    reads them."""

    decoded = _decode(playlist, data, encoding)
    if decoded is None or "\x00" in decoded[2]:
        raise PlaylistFormatError("The playlist needs a supported text encoding.")
    bom, encoding, text = decoded
    if text.encode(encoding) != data[len(bom) :]:
        raise PlaylistFormatError("The existing playlist bytes cannot be preserved.")
    return (
        bom,
        encoding,
        [(line, ending) for line, ending in _RECORD.findall(text) if line or ending],
    )


def _encoded(bom: bytes, encoding: str, text: str) -> bytes:
    try:
        updated = text.encode(encoding)
    except UnicodeEncodeError as exc:
        raise PlaylistFormatError(
            "The new path cannot use the existing playlist encoding."
        ) from exc
    if updated.decode(encoding) != text:
        raise PlaylistFormatError("The new path cannot use the existing playlist encoding.")
    return bom + updated


def relocate_playlist(playlist: Path, data: bytes, target: Path, *, folder: Path) -> bytes:
    """0.9.2: ``data`` as it reads once ``playlist`` is ``target``, with what is left of ``folder``.

    What the playlist names inside ``folder`` moves with it, so a relative entry stays as written.
    A relative entry that names a file elsewhere gets the way there from the new place, and a full
    path into ``folder`` its new one. Every other byte is the same."""

    decoded = _decode(playlist, data)
    if decoded is None or "\x00" in decoded[2]:
        raise PlaylistFormatError("The playlist needs a supported text encoding.")
    bom, encoding, text = decoded
    moved = target.parent
    for part in playlist.parent.relative_to(folder).parts:
        if moved.name.casefold() != part.casefold():
            raise PlaylistFormatError("The playlist doesn't move with its folder.")
        moved = moved.parent
    rewritten: list[str] = []
    for line, ending in _RECORD.findall(text):
        path = None if not line or line.startswith("#") else _local_path(playlist.parent, line)
        if line.upper().startswith("#EXT-X-"):
            raise PlaylistFormatError("HLS playlist entries need manual review.")
        if path is not None:
            named = Path(os.path.normpath(path))
            inside = _path_key(named).startswith(_path_key(folder) + os.sep)
            relative = not Path(line.replace("\\", os.sep)).is_absolute()
            if inside != relative:
                place = moved / os.path.relpath(named, folder) if inside else named
                line = _spell_destination(line, place, parent=target.parent)
        rewritten.append(line + ending)
    try:
        if text.encode(encoding) != data[len(bom) :]:
            raise PlaylistFormatError("The existing playlist bytes cannot be preserved.")
        updated = "".join(rewritten).encode(encoding)
    except UnicodeEncodeError as exc:
        raise PlaylistFormatError(
            "The new path cannot use the existing playlist encoding."
        ) from exc
    if updated.decode(encoding) != "".join(rewritten):
        raise PlaylistFormatError("The new path cannot use the existing playlist encoding.")
    return bom + updated


@dataclass(frozen=True, slots=True)
class LocalPlaylistEntry:
    line: int
    text: str
    path: Path | None
    relative: bool


def contains_playlist_control(value: str) -> bool:
    """Spaces, combining marks, joiners and soft hyphens are valid name characters."""
    return any(category(char) in {"Cc", "Zl", "Zp"} for char in value)


def _unsupported_line(line: str) -> str:
    """Show the skipped line, omitting account information and parameters in links."""
    value = line.strip()
    if not _SCHEME.match(value) and not value.startswith("//"):
        return line
    if PureWindowsPath(value).is_absolute() and value[1:2] == ":":
        return line
    value = value.partition("?")[0].partition("#")[0]
    if "@" in value:
        scheme, sep, _ = value.partition("://")
        value = (scheme + sep if sep else "") + value.rsplit("@", 1)[1]
    return value or "…"


def local_playlist_entries(
    playlist: Path, data: bytes
) -> tuple[str, tuple[LocalPlaylistEntry, ...]]:
    """Read song lines as for a local rewrite. Do not open links or keep credentials."""
    decoded = _decode(playlist, data)
    if decoded is None:
        if playlist.suffix.casefold() == ".m3u8":
            raise PlaylistFormatError("M3U8 playlists need valid UTF-8 text.")
        raise PlaylistFormatError("The playlist needs a supported text encoding.")
    _bom, encoding, content = decoded
    if "\x00" in content:
        raise PlaylistFormatError("The playlist contains null bytes.")
    entries: list[LocalPlaylistEntry] = []
    count = 0
    for number, match in enumerate(_RECORD.finditer(content), 1):
        line = match[1]
        clean = line.lstrip()
        if clean.upper().startswith("#EXT-X-"):
            raise PlaylistFormatError("HLS streams cannot become a local music playlist.")
        if not clean or clean.startswith("#"):
            continue
        count += 1
        if count > 20_000:
            continue
        path = None
        if len(line) <= 4096 and not contains_playlist_control(line):
            path = _local_path(playlist.parent, line)
        if path is None or ":" in line.removeprefix(PureWindowsPath(line).drive):
            entries.append(LocalPlaylistEntry(number, _unsupported_line(line), None, False))
        else:
            entries.append(
                LocalPlaylistEntry(
                    number,
                    line,
                    Path(os.path.normpath(path)),
                    not Path(line.replace("\\", os.sep)).is_absolute(),
                )
            )
    if count > 20_000:
        raise PlaylistFormatError(
            f"This file has {count:,} entries. A preview can check up to 20,000 entries."
        )
    if not entries:
        raise PlaylistFormatError("This playlist has no song lines.")
    return encoding, tuple(entries)


def mapped_playlist_entries(
    playlist: Path, data: bytes, form: EntryForm, *, limit: int
) -> tuple[tuple[int, Path | None], ...]:
    """Find mapped music entries without retaining the original URI of an unmapped line."""
    decoded = _decode(playlist, data)
    if decoded is None:
        raise PlaylistFormatError("The playlist needs a supported text encoding.")
    _bom, _encoding, content = decoded
    if "\x00" in content:
        raise PlaylistFormatError("The playlist contains null bytes.")
    entries: list[tuple[int, Path | None]] = []
    for number, match in enumerate(_RECORD.finditer(content), start=1):
        line = match[1]
        stripped = line.lstrip()
        if stripped.upper().startswith("#EXT-X-"):
            raise PlaylistFormatError("HLS playlist entries need manual review.")
        if not stripped or stripped.startswith("#"):
            continue
        refusal = form.refusal(stripped)
        if refusal is not None:
            raise PlaylistFormatError(refusal)
        if len(entries) >= limit:
            raise PlaylistFormatError("The playlist exceeds the remaining entry-check limit.")
        entries.append((number, form.local_path(line)))
    return tuple(entries)


@dataclass(frozen=True, slots=True)
class PlaylistEntryKeys:
    """0.8.61: what the playlist index keeps of one playlist, read as :func:`rewrite_playlist`
    reads it. ``readable`` false: the playlist cannot be matched entry by entry (no supported
    encoding, null bytes), so every review reads it again and reports it. ``paths`` are the
    path keys of its local entries (relative ones under the playlist's folder), ``file_uris``
    the path keys of its ``file:`` entries and ``unc_names`` the file names of its UNC entries:
    the three ways an entry can match a change or make the review report it."""

    readable: bool
    paths: frozenset[str] = frozenset()
    file_uris: frozenset[str] = frozenset()
    unc_names: frozenset[str] = frozenset()


def playlist_entry_keys(playlist: Path, data: bytes) -> PlaylistEntryKeys | None:
    """0.8.61: every key by which :func:`rewrite_playlist` could change ``playlist`` or report
    it, for the playlist index (None: not a supported playlist). A playlist whose keys hold none
    of a change's keys is one :func:`rewrite_playlist` leaves unchanged and does not report."""

    if playlist.suffix.casefold() not in PLAYLIST_SUFFIXES:
        return None
    decoded = _decode(playlist, data)
    if decoded is None:
        return PlaylistEntryKeys(readable=False)
    _bom, _encoding, text = decoded
    if "\x00" in text:
        return PlaylistEntryKeys(readable=False)
    paths: set[str] = set()
    file_uris: set[str] = set()
    unc_names: set[str] = set()
    for line, _ending in _RECORD.findall(text):
        if not line or line.startswith("#"):
            continue
        path = _local_path(playlist.parent, line)
        if path is not None:
            paths.add(_path_key(path))
        if line[:5].casefold() == "file:":
            uri_path = _file_uri_local_path(playlist.parent, line)
            if uri_path is not None:
                file_uris.add(_path_key(uri_path))
        if line.startswith(("\\\\", "//")):
            candidate = PureWindowsPath(line)
            if candidate.drive.startswith("\\\\") and not candidate.drive.startswith(
                ("\\\\?\\", "\\\\.\\")
            ):
                unc_names.add(candidate.name.casefold())
    return PlaylistEntryKeys(True, frozenset(paths), frozenset(file_uris), frozenset(unc_names))


def playlist_change_keys(
    changes: Mapping[Path, Path | None],
) -> tuple[frozenset[str], frozenset[str]]:
    """0.8.61: the path keys of the changed files, as :func:`rewrite_playlist` compares them, and
    (Windows) the file names of the changed drive-letter files a UNC entry may also name."""

    keys = frozenset(_path_key(path) for path in changes)
    names = (
        frozenset(path.name.casefold() for path in changes if path.drive.endswith(":"))
        if os.name == "nt"
        else frozenset()
    )
    return keys, names


def unmarked_encoding(playlist: Path, data: bytes) -> str | None:
    """0.9.9: the encoding a playlist is read in when neither its name nor a byte-order mark
    says it (an M3U file): then it depends on the letters the file holds now, and a change of
    some lines can change it. A run that changes the playlist in several steps keeps the first
    one. None: the file always says it, or it can't be read."""

    if playlist.suffix.casefold() != ".m3u" or data.startswith(
        (BOM_UTF8, BOM_UTF16_LE, BOM_UTF16_BE)
    ):
        return None
    decoded = _decode(playlist, data)
    return None if decoded is None else decoded[1]


def _decode(
    playlist: Path, data: bytes, encoding: str | None = None
) -> tuple[bytes, str, str] | None:
    choices: tuple[tuple[bytes, str], ...]
    if encoding is not None:
        choices = ((b"", encoding),)
    elif data.startswith(BOM_UTF8):
        choices = ((BOM_UTF8, "utf-8"),)
    elif playlist.suffix.casefold() == ".m3u8":
        choices = ((b"", "utf-8"),)
    elif data.startswith(BOM_UTF16_LE):
        choices = ((BOM_UTF16_LE, "utf-16-le"),)
    elif data.startswith(BOM_UTF16_BE):
        choices = ((BOM_UTF16_BE, "utf-16-be"),)
    elif data.isascii():
        choices = ((b"", locale.getencoding() if os.name == "nt" else "ascii"),)
    else:
        choices = ((b"", "utf-8"), (b"", locale.getencoding() if os.name == "nt" else "cp1252"))
    for bom, choice in choices:
        try:
            return bom, choice, data[len(bom) :].decode(choice)
        except UnicodeDecodeError:
            continue
    return None


def _path_key(path: Path) -> str:
    return os.path.normcase(os.path.normpath(path))


def _unsupported_path(
    parent: Path,
    line: str,
    replacements: Mapping[str, Path | None],
    drive_filenames: set[str],
) -> str | None:
    if line[:5].casefold() == "file:":
        path = _file_uri_local_path(parent, line)
        if path is not None and _path_key(path) in replacements:
            return "The matching entry uses a file URI and needs manual review."
    if drive_filenames and line.startswith(("\\\\", "//")):
        candidate = PureWindowsPath(line)
        if (
            candidate.drive.startswith("\\\\")
            and not candidate.drive.startswith(("\\\\?\\", "\\\\.\\"))
            and candidate.name.casefold() in drive_filenames
        ):
            return "A UNC entry may refer to the selected drive-letter file."
    return None


def _file_uri_local_path(parent: Path, uri: str) -> Path | None:
    """Read a local file URI's spelling for diagnostics without opening or resolving it."""
    try:
        parsed = urlsplit(uri)
        if parsed.netloc.casefold() not in {"", "localhost"}:
            return None
        path = unquote(parsed.path, errors="strict")
    except (ValueError, UnicodeError):
        return None
    if os.name == "nt" and path.startswith("/") and path[2:3] == ":":
        path = path[1:]
    return _local_path(parent, path) if path else None


def _local_path(parent: Path, line: str) -> Path | None:
    windows = PureWindowsPath(line)
    if line.startswith(("\\\\?\\", "\\\\.\\", "//?/", "//./")) or (
        _SCHEME.match(line) is not None
        and not (windows.is_absolute() and windows.drive.endswith(":"))
    ):
        return None
    if os.name != "nt" and (windows.drive or line.startswith("\\")):
        return None
    path = Path(line.replace("\\", os.sep))
    return path if path.is_absolute() else parent / path


def _spell_destination(line: str, target: Path, *, parent: Path) -> str:
    relative = not Path(line.replace("\\", os.sep)).is_absolute()
    try:
        result = os.path.relpath(target, parent) if relative else str(target)
    except ValueError as exc:
        raise PlaylistFormatError("The new path cannot stay relative to this playlist.") from exc
    separator = "\\" if line.rfind("\\") > line.rfind("/") else "/" if "/" in line else os.sep
    result = result.replace(os.sep, separator)
    if relative and (line.startswith(("./", ".\\")) or result.startswith("#")):
        result = "." + separator + result
    if any(character in result for character in "\r\n\x00"):
        raise PlaylistFormatError("The new path cannot be represented on one playlist line.")
    return result
