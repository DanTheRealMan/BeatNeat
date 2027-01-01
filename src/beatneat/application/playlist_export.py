"""A playlist as a file another program reads: M3U8, M3U, PLS, XSPF or CSV.

0.9.11. This module only makes bytes: the caller writes them. It opens no song and asks no
program. A *spelling* turns a song's path on this computer into the way the other program names
the file: :func:`beside_the_playlist` for a file inside the music folder (Navidrome),
:func:`mapped_paths` for a program with its own folder names (Kodi). A song the file can't name
is left out and listed with its place and reason, never written in a way that finds another file.
"""

from __future__ import annotations

import csv
import ntpath
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from io import StringIO
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Final, Literal, cast, get_args
from urllib.parse import quote, unquote, urlsplit
from xml.etree.ElementTree import (  # nosec B405
    Element,
    SubElement,
    XMLPullParser,
    fromstring,
    indent,
    tostring,
)

from beatneat.application.comparison_export import csv_cell
from beatneat.application.media_server_settings import (
    NetworkPathMapping,
    absolute_media_server_path,
    map_network_path,
    relative_media_server_parts,
)
from beatneat.application.streamed_payload import StreamedPayload
from beatneat.domain.playlist_files import (
    M3U_DECLARATION,
    M3U_ENCODING,
    MAX_PLAYLIST_PATH,
    NO_PLAYBACK,
    PlaylistFormatError,
    PlaylistPlayback,
    contains_playlist_control,
    names_a_song,
    require_playlist_songs,
)

type PlaylistFormat = Literal["m3u8", "m3u", "pls", "xspf", "csv"]
type Spelling = Callable[[str], str | None]
type LeftOutReason = Literal[
    "no_file", "outside", "characters", "encoding", "too_long", "not_listed", "listed_twice"
]
PLAYLIST_FORMATS: Final[tuple[PlaylistFormat, ...]] = get_args(PlaylistFormat.__value__)
# What a person can do about a song that was left out, in the words of the page and the answers.
LEFT_OUT_REASONS: Final[dict[LeftOutReason, str]] = {
    "no_file": "BeatNeat knows no file for this song.",
    "outside": "Its file is outside the folders the other program knows.",
    "characters": "Its file name holds a character this kind of playlist can't hold.",
    "encoding": "M3U can't write its file name. Choose M3U8.",
    "too_long": "The path is too long to read back. Use a shorter folder or file name.",
    # 0.9.12: only a copy to JRiver, which holds its own entries and no file names.
    "not_listed": "JRiver doesn't list this file. Import it in JRiver first.",
    "listed_twice": "JRiver lists this file twice. Remove one of the two entries in JRiver.",
}
# A program that reads a table may stop at a longer cell, as Python's own reader does.
_LONGEST_CELL: Final = 131_072
# Behind these, Kodi and players on the network name a file as it is: Kodi makes the escapes itself
# when it opens the file, so "a%20b.mp3" and "a b.mp3" are two files, and "#" begins no other part.
# Every other address with ``://`` is a web address, and has its own escapes already.
_PLAIN_ADDRESSES: Final = frozenset({"smb", "nfs"})
_ADDRESS: Final = re.compile(r"([A-Za-z][A-Za-z0-9+.-]+)://([^/?#]*)([^?#]*)(\?[^#]*)?(#.*)?", re.S)
CSV_COLUMNS: Final = (
    "place",
    "title",
    "artist",
    "album",
    "seconds",
    "path",
    "musicbrainz_recording_id",
)


@dataclass(frozen=True, slots=True)
class ExportSong:
    """One place of the playlist. ``path`` as this computer reaches it (None: not known)."""

    path: str | None
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    seconds: float | None = None
    recording_id: str | None = None
    playback: PlaylistPlayback = NO_PLAYBACK


@dataclass(frozen=True, slots=True)
class LeftOutSong:
    """``place`` counts from 0 in the exported playlist."""

    place: int
    reason: LeftOutReason


@dataclass(frozen=True, slots=True)
class PlaylistExport:
    """``paths``: each written song as the file names it, in its order. ``titles_changed``: how
    many titles have a letter that the file can't write."""

    payload: StreamedPayload
    written: int
    left_out: tuple[LeftOutSong, ...]
    paths: tuple[str, ...] = ()
    titles_changed: int = 0
    changed_places: tuple[int, ...] = ()

    @property
    def data(self) -> bytes:
        """Materialize only for consumers of the in-memory format API."""
        return b"".join(self.payload.chunks())

    @property
    def lines(self) -> list[str]:
        """The song lines of an M3U8 or M3U file."""

        return [_entry(path) for path in self.paths]


class PlaylistExportError(ValueError):
    """The playlist can't be written as this kind of file. The words say why."""


# ---- how another program names a file -----------------------------------------------------------
def same_paths(path: str) -> str | None:
    """The full path as this computer names it."""

    return path


def mapped_paths(mappings: Sequence[NetworkPathMapping]) -> Spelling:
    """The path or ``smb://`` address of a program that has its own folder names."""

    return lambda path: map_network_path(path, mappings)


def beside_the_playlist(playlist: str, root: str) -> Spelling:
    """The way from the playlist's folder to the song, for a playlist inside the music folder.

    Both must be inside ``root``, the folder the program shares with this computer: there it may
    be named otherwise, but what lies inside it is the same."""

    base = absolute_media_server_path(root)
    target = absolute_media_server_path(playlist)
    inside = None if base is None or target is None else relative_media_server_parts(target, base)
    if base is None or not inside:
        raise ValueError("The playlist must be inside the music folder.")
    folder = inside[:-1]
    # As Windows compares names: "ß" and "ss" are two folders.
    fold = ntpath.normcase if isinstance(base, PureWindowsPath) else str

    def spell(path: str) -> str | None:
        song = absolute_media_server_path(path)
        parts = None if song is None else relative_media_server_parts(song, base)
        if not parts:
            return None
        same = 0
        while same < min(len(folder), len(parts) - 1) and fold(folder[same]) == fold(parts[same]):
            same += 1
        return "/".join([*[".."] * (len(folder) - same), *parts[same:]])

    return spell


# ---- the file ------------------------------------------------------------------------------------
def playlist_export(
    songs: Iterable[ExportSong],
    file_format: PlaylistFormat,
    *,
    name: str = "",
    spelling: Spelling = same_paths,
) -> PlaylistExport:
    """The playlist's bytes, in order, with every repeat it holds. ``name`` is written where the
    format has a place for it."""

    if file_format not in PLAYLIST_FORMATS:
        raise ValueError("Choose M3U8, M3U, PLS, XSPF or CSV.")
    named: list[tuple[int, ExportSong, str]] = []
    left_out: list[LeftOutSong] = []
    for place, song in enumerate(songs):
        path = spelling(song.path) if song.path else None
        reason: LeftOutReason | None = None
        if file_format == "csv" and not song.path:
            path = ""  # a table for reading keeps a song without a file
        elif not path:
            reason = "outside" if song.path else "no_file"
        elif (
            not _writable(path, "utf-8")
            or (file_format in {"m3u8", "m3u", "pls"} and contains_playlist_control(path))
            # Programs drop the spaces at the end of a line in PLS.
            or (file_format == "pls" and path != path.rstrip())
        ):
            reason = "characters"
        elif file_format in {"m3u8", "m3u"} and len(_entry(path)) > MAX_PLAYLIST_PATH:
            reason = "too_long"
        elif file_format == "m3u" and not _writable(path, M3U_ENCODING):
            reason = "encoding"
        if reason is None and path is not None:
            named.append((place, song, path))
        elif reason is not None:
            left_out.append(LeftOutSong(place, reason))
    name = _line(name)
    data = StreamedPayload.prepare(lambda: _WRITERS[file_format](named, name))
    changed: tuple[int, ...] = ()
    if file_format == "m3u":
        changed = tuple(
            at for at, song, path in named if not _writable(_label(song, path), M3U_ENCODING)
        )
    return PlaylistExport(
        data,
        len(named),
        tuple(left_out),
        tuple(path for _place, _song, path in named),
        len(changed) + int(file_format == "m3u" and not _writable(name, M3U_ENCODING)),
        changed,
    )


def reads_in_order(
    data: bytes | StreamedPayload, file_format: PlaylistFormat, paths: Sequence[str]
) -> bool:
    """Whether another program finds exactly ``paths`` in ``data``, in this order. Only for bytes
    that :func:`playlist_export` made."""

    if isinstance(data, StreamedPayload):
        return _stream_in_order(data, file_format, paths)
    if file_format == "xspf":
        root = fromstring(data)  # nosec B314 - these are BeatNeat's own bytes
        found = [entry.text or "" for entry in root.iter("{http://xspf.org/ns/0/}location")]
        return len(found) == len(paths) and all(map(_names, found, paths))
    if file_format == "csv":
        rows = list(csv.reader(StringIO(data.decode("utf-8-sig"), newline="")))
        return [row[CSV_COLUMNS.index("path")] for row in rows[1:]] == [csv_cell(p) for p in paths]
    if file_format == "pls":
        lines = (line.split("=", 1) for line in data.decode("utf-8").splitlines() if "=" in line)
        named = {key.strip(): value.strip() for key, value in lines}
        return int(named["NumberOfEntries"]) == len(paths) and all(
            named.get(f"File{number}") == _entry(path) for number, path in enumerate(paths, 1)
        )
    entries = [_entry(path) for path in paths]
    if any(len(line) > MAX_PLAYLIST_PATH for line in entries):
        return False
    try:
        require_playlist_songs(Path(f"list.{file_format}"), data, entries)
    except PlaylistFormatError:
        return False
    return True


type _Named = Sequence[tuple[int, ExportSong, str]]


def _stream_in_order(data: StreamedPayload, kind: PlaylistFormat, paths: Sequence[str]) -> bool:
    """Check the encoder's records without assembling a second copy of the file."""
    chunks = iter(data.chunks())
    if kind == "xspf":
        parser: XMLPullParser[Element] = XMLPullParser()
        index = 0
        for chunk in chunks:
            parser.feed(chunk)
            # The default events are end elements only, never namespace declarations.
            for _, element in cast("Iterable[tuple[str, Element]]", parser.read_events()):
                if element.tag == "{http://xspf.org/ns/0/}location":
                    if index >= len(paths) or not _names(element.text or "", paths[index]):
                        return False
                    index += 1
                element.clear()
        parser.close()
        return index == len(paths)
    if kind == "csv":
        rows = csv.reader(chunk.decode("utf-8") for chunk in chunks)
        next(rows)
        column = CSV_COLUMNS.index("path")
        return (
            all(next(rows)[column] == csv_cell(path) for path in paths) and next(rows, None) is None
        )
    encoding = M3U_ENCODING if kind == "m3u" else "utf-8"
    lines = (line for chunk in chunks for line in chunk.decode(encoding).splitlines())
    if kind == "pls":
        number = 0
        for line in lines:
            if line.startswith("File"):
                if (
                    number >= len(paths)
                    or line.strip() != f"File{number + 1}={_entry(paths[number])}"
                ):
                    return False
                number += 1
            elif line.startswith("NumberOfEntries="):
                return number == len(paths) and line == f"NumberOfEntries={number}"
        return False
    songs = (line for line in lines if names_a_song(line))
    return (
        all(
            len(_entry(path)) <= MAX_PLAYLIST_PATH and next(songs, None) == _entry(path)
            for path in paths
        )
        and next(songs, None) is None
    )


def _writable(text: str, encoding: str) -> bool:
    try:
        text.encode(encoding)
    except UnicodeEncodeError:
        return False
    return True


def _line(text: str | None) -> str:
    """A name or title on one line, without characters a playlist or XML can't hold."""

    if not text:
        return ""
    if text.isprintable():
        return " ".join(text.split())
    kept = (" " if contains_playlist_control(c) else c for c in text)
    clean = "".join(c for c in kept if not "\ud800" <= c <= "\udfff" and c not in "\ufffe\uffff")
    return " ".join(clean.split())


def _label(song: ExportSong, path: str) -> str:
    if song.playback.title:
        # EXTINF already holds the complete label, sometimes including the artist.
        return song.playback.title
    title = _line(song.title) or _line(path.replace("\\", "/").rsplit("/", 1)[-1])
    artist = _line(song.artist)
    return f"{artist} - {title}" if artist else title


def _seconds(song: ExportSong) -> int:
    """Whole seconds; -1 says the length isn't known."""

    known = song.seconds is not None and 0 < song.seconds < 1 << 31
    return max(1, round(song.seconds or 0)) if known else -1


def _entry(path: str) -> str:
    """A file name may begin like a comment or with a space that players cut off."""

    return f"./{path}" if path.startswith("#") or path[:1].isspace() else path


def _m3u_text(named: _Named, name: str) -> Iterable[str]:
    if name:
        yield f"#PLAYLIST:{name}"
    for _place, song, path in named:
        length = song.playback.duration or str(_seconds(song))
        yield f"#EXTINF:{length},{_label(song, path)}"
        for key, value in song.playback.times:
            yield f"#EXTVLCOPT:{key}={value}"
        yield _entry(path)


def _m3u8(named: _Named, name: str) -> Iterable[bytes]:
    yield b"#EXTM3U\n"
    for line in _m3u_text(named, name):
        yield (line + "\n").encode()


def _m3u(named: _Named, name: str) -> Iterable[bytes]:
    yield f"#EXTM3U\r\n{M3U_DECLARATION}\r\n".encode()
    for line in _m3u_text(named, name):
        yield (line + "\r\n").encode(M3U_ENCODING, "replace")


def _pls(named: _Named, name: str) -> Iterable[bytes]:
    yield b"[playlist]\r\n"
    for number, (_place, song, path) in enumerate(named, 1):
        yield (
            f"File{number}={_entry(path)}\r\nTitle{number}={_label(song, path)}\r\n"
            f"Length{number}={_seconds(song)}\r\n"
        ).encode()
    yield f"NumberOfEntries={len(named)}\r\nVersion=2\r\n".encode()


def _xspf(named: _Named, name: str) -> Iterable[bytes]:
    yield b"<?xml version='1.0' encoding='utf-8'?>\n"
    yield b'<playlist version="1" xmlns="http://xspf.org/ns/0/">\n'
    if name:
        title = Element("title")
        title.text = name
        yield b"  " + tostring(title, encoding="utf-8") + b"\n"
    if not named:
        yield b"  <trackList />\n</playlist>\n"
        return
    yield b"  <trackList>\n"
    for _place, song, path in named:
        track = Element("track")
        SubElement(track, "location").text = _location(path)
        if song.recording_id:
            address = f"https://musicbrainz.org/recording/{quote(song.recording_id, safe='')}"
            SubElement(track, "identifier").text = address
        for tag, text in (("title", song.title), ("creator", song.artist), ("album", song.album)):
            if value := _line(text):
                SubElement(track, tag).text = value
        if (seconds := song.seconds) is not None and 0 < seconds < 1 << 31:
            SubElement(track, "duration").text = str(round(seconds * 1000))
        indent(track, level=2)
        yield b"    " + tostring(track, encoding="utf-8") + b"\n"
    yield b"  </trackList>\n</playlist>\n"


def _location(path: str) -> str:
    """The path as the address XSPF asks for; a path beside the playlist stays relative."""

    if address := _ADDRESS.fullmatch(path):
        scheme, host, folders, query, fragment = (part or "" for part in address.groups())
        if scheme.casefold() in _PLAIN_ADDRESSES:
            return f"{scheme}://{host}{quote(folders + query + fragment, safe='/')}"
        rest = quote(folders, safe=_KEPT) + quote(query, safe=_KEPT + "?")
        # What has its escapes keeps them. Only a "%" that begins none becomes one.
        rest = _LONE_PERCENT.sub("%25", rest + quote(fragment, safe=_KEPT + "?#"))
        return f"{scheme}://{host}{rest}"
    windows = PureWindowsPath(path)
    if windows.drive.startswith("\\\\"):
        return "file:" + quote(windows.as_posix(), safe="/")
    if windows.drive and windows.root:
        return f"file:///{windows.drive}" + quote(windows.as_posix()[2:], safe="/")
    if PurePosixPath(path).is_absolute():
        return "file://" + quote(path, safe="/")
    return quote(path.replace("\\", "/"), safe="/")


_KEPT: Final = "%/:@!$&'()*+,;=~"
_LONE_PERCENT: Final = re.compile(r"%(?![0-9A-Fa-f]{2})")


def _names(location: str, path: str) -> bool:
    """Whether a program that reads ``location`` as an address finds ``path``."""

    try:
        found = urlsplit(location)
    except ValueError:
        return False
    folders = unquote(found.path)
    if address := _ADDRESS.fullmatch(path):
        scheme, host = address[1].casefold(), address[2]
        if (found.scheme, found.netloc) != (scheme, host):
            return False
        if scheme in _PLAIN_ADDRESSES:
            plain = path[len(scheme) + len(host) + 3 :]
            return not found.query and not found.fragment and folders == plain
        asked = urlsplit(path)
        return all(
            unquote(part) == unquote(other)
            for part, other in (
                (found.path, asked.path),
                (found.query, asked.query),
                (found.fragment, asked.fragment),
            )
        )
    if found.query or found.fragment or found.scheme not in {"", "file"}:
        return False
    windows = PureWindowsPath(path)
    if found.netloc:
        if found.scheme != "file" or not windows.drive.startswith("\\\\"):
            return False
        host, _, rest = windows.as_posix()[2:].partition("/")
        return unquote(found.netloc) == host and folders == f"/{rest}"
    if windows.drive and windows.root:
        return found.scheme == "file" and folders == f"/{windows.as_posix()}"
    return folders == path if found.scheme else folders == path.replace("\\", "/")


def _csv(named: _Named, name: str) -> Iterable[bytes]:
    text = StringIO(newline="")
    table = csv.writer(text, delimiter=",", quoting=csv.QUOTE_ALL)
    table.writerow(CSV_COLUMNS)
    yield text.getvalue().encode("utf-8-sig")
    for place, song, path in named:
        length = _seconds(song)
        words = map(csv_cell, (_line(song.title), _line(song.artist), _line(song.album)))
        row = [
            place + 1,
            *words,
            "" if length < 0 else length,
            csv_cell(path),
            csv_cell(song.recording_id),
        ]
        for column, cell in zip(CSV_COLUMNS, row, strict=True):
            if len(str(cell)) > _LONGEST_CELL:
                raise PlaylistExportError(
                    f"The {column} of song {place + 1} is too long for a table. Choose another "
                    "kind of file."
                )
        text.seek(0)
        text.truncate()
        table.writerow(row)
        yield text.getvalue().encode()


_WRITERS: Final[dict[PlaylistFormat, Callable[[_Named, str], Iterable[bytes]]]] = {
    "m3u8": _m3u8,
    "m3u": _m3u,
    "pls": _pls,
    "xspf": _xspf,
    "csv": _csv,
}
__all__ = [
    "CSV_COLUMNS",
    "LEFT_OUT_REASONS",
    "PLAYLIST_FORMATS",
    "ExportSong",
    "LeftOutReason",
    "LeftOutSong",
    "PlaylistExport",
    "PlaylistExportError",
    "PlaylistFormat",
    "Spelling",
    "beside_the_playlist",
    "mapped_paths",
    "playlist_export",
    "reads_in_order",
    "same_paths",
]
