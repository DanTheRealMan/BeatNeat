"""The songs of an album that is one long file, as its cue sheet describes them (0.9.13).

A sheet lies beside the FLAC or WAV, or in the FLAC itself: as text (the comment ``CUESHEET``) or as
the CD's own table of starts, which knows no titles. This module only reads:

- **which sheet is for the file** (:func:`sheets_for`): one that names it, also under the name it
  had before a conversion, or one with the file's own name;
- **which letters the sheet uses** (:func:`decode_sheet`): a sheet rarely says it. BeatNeat is sure
  only when it can be: the text is UTF-8 or UTF-16, or the file's name, its folder or its tags show
  the same letters. Else it says that it guesses, and the person chooses;
- **whether the sheet fits** (:func:`read_album`): the plan of ``cue_segments`` or its reason.

Nothing here opens a path that a sheet names, and nothing is written.
"""

from __future__ import annotations

import codecs
import re
import unicodedata
from collections.abc import Callable, Container, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any, Final, Literal, cast

from beatneat.application.cue_segments import (
    BEYOND_END,
    DATA_TRACK,
    EMPHASIS,
    NAMES_ANOTHER,
    ONE_SONG,
    SEVERAL_FILES,
    CueAlbum,
    at_line,
    check_data_tracks,
    plan_cue_album,
    segments,
)
from beatneat.application.cue_sheets import _FILE, _song, sheet_bytes
from beatneat.audio.album_split import AlbumAudio
from beatneat.audio.flac_rebuild import read_flac_blocks
from beatneat.audio.lossless_codec import LosslessCodecError, read_flac_vorbis_comments

type SheetKind = Literal["beside", "text_inside", "table_inside"]

# The encodings a sheet can be read with, as Windows programs in those places write them.
ENCODINGS: Final[tuple[str, ...]] = (
    "utf-8",
    "cp1252",
    "cp1250",
    "cp1251",
    "cp1253",
    "cp1254",
    "cp932",
    "gb18030",
    "big5",
    "cp949",
)
_CUE_BLOCK: Final = 5
_MAX_COMMENT: Final = 1024 * 1024
_CONTROL: Final = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028\u2029]")
_NAMING_LINE: Final = re.compile(r"(FILE|TITLE|PERFORMER)\s+(.*)", re.IGNORECASE)
_SOUND_FILES: Final = frozenset({"WAVE", "FLAC"})
# What the planner reads in the sheet's FILE line. The file's own name can be one that no sheet can
# hold, or end in .wave.
_THE_FILE: Final = "Album.wav"
NO_SHEET: Final = "No cue sheet for this file is beside it, and it has none inside."
BAD_LETTERS: Final = "The cue sheet can't be read with these letters. Choose others."
TABLE_LENGTH: Final = "The table of songs inside the file is for a file of another length."
TABLE_BROKEN: Final = "The table of songs inside the file can't be read."


@dataclass(frozen=True, slots=True)
class Sheet:
    """A cue sheet that can be for the file. ``key`` names it in a request."""

    key: str
    kind: SheetKind
    # What the person sees: the file's name, or where it is inside.
    name: str
    data: bytes
    path: Path | None = None


@dataclass(frozen=True, slots=True)
class SheetText:
    """A sheet's text with the letters it was read with."""

    text: str
    encoding: str
    # False: nothing shows that these are the right letters.
    sure: bool


@dataclass(frozen=True, slots=True)
class ReadAlbum:
    """A sheet that fits the file."""

    sheet: Sheet
    album: CueAlbum
    # None for the table inside a FLAC: it has no text.
    text: SheetText | None
    # The other name that the sheet gives the file; None when it gives the file's own.
    named: str | None = None


def files_named_in(sheet: Path) -> list[str]:
    """The files that a sheet names. ``OSError`` or ``ValueError``: it can't be read."""

    return _named_files(sheet_bytes(sheet))


def sheets_for(
    path: Path,
    beside: Iterable[Path],
    *,
    named_in: Callable[[Path], list[str]] = files_named_in,
) -> list[Sheet]:
    """The sheets for this file, the best one first. ``beside``: the files of its folder.

    ``named_in``: a caller that asks for many files of one folder keeps what each sheet names."""

    names = {entry.name.casefold(): entry for entry in beside}
    found: list[tuple[int, str, Sheet]] = []
    unreadable: OSError | ValueError | None = None
    for name, entry in names.items():
        if not name.endswith(".cue"):
            continue
        same_name = name in {
            f"{path.stem.casefold()}.cue",
            f"{path.name.casefold()}.cue",
        }
        try:
            rank = _rank(path, named_in(entry), names, same_name=same_name)
            if rank is not None:
                data = sheet_bytes(entry)
                found.append((rank, name, Sheet(entry.name, "beside", entry.name, data, entry)))
        except (OSError, ValueError) as error:
            if same_name:
                unreadable = error
    sheets = [sheet for _rank_, _name, sheet in sorted(found, key=lambda it: it[:2])]
    if path.suffix.casefold() == ".flac":
        sheets.extend(sheets_inside(path))
    if unreadable is not None and not sheets:
        raise unreadable
    return sheets


def _rank(
    path: Path, named: Sequence[str], names: Container[str], *, same_name: bool
) -> int | None:
    """How well a sheet fits by the names alone, the smallest first; None: it is for others."""

    own, song = path.name.casefold(), _song(path.name)
    folded = {PureWindowsPath(name).name.casefold() for name in named}
    if own in folded:
        return 0
    # It names a file that is here: then it is that one's sheet.
    if any(name in names for name in folded):
        return None
    if song in {_song(name) for name in folded}:
        return 1
    return 2 if same_name else None


def _named_files(data: bytes) -> list[str]:
    """The names in the FILE lines. The letters don't matter much here: each way to read the sheet
    adds its names."""

    found: dict[str, None] = {}
    for encoding in ("utf-8", *ENCODINGS[1:]):
        try:
            text = _as_text(data, encoding)
        except ValueError:
            continue
        for raw in text.splitlines():
            if match := _FILE.fullmatch(raw.strip()):
                found.setdefault(match[1] or match[2])
        if encoding == "utf-8":
            break
    return list(found)


def sheets_inside(path: Path) -> list[Sheet]:
    """The sheets in a FLAC: the text comment, and the table of a CD."""

    try:
        comments = read_flac_vorbis_comments(path)
        blocks = read_flac_blocks(path)
    except (LosslessCodecError, OSError, ValueError):
        return []
    found: list[Sheet] = []
    for key, value in comments:
        if key == "CUESHEET" and value.strip() and len(value) <= _MAX_COMMENT:
            found.append(Sheet("inside:text", "text_inside", path.name, value.encode("utf-8")))
            break
    table = next((content for code, content in blocks if code == _CUE_BLOCK), None)
    if table is not None:
        found.append(Sheet("inside:table", "table_inside", path.name, table))
    return found


def _as_text(data: bytes, encoding: str) -> str:
    """The text in one encoding, or ``ValueError``."""

    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        encoding = "utf-16"
    elif encoding == "utf-8":
        encoding = "utf-8-sig"
    text = data.decode(encoding)
    if bad := _CONTROL.search(text):
        raise at_line(len(re.findall(r"\r\n?|\n", text[: bad.start()])) + 1, BAD_LETTERS)
    return text


def _unreadable(error: UnicodeDecodeError) -> ValueError:
    prefix = error.object[: error.start].decode(error.encoding, errors="ignore")
    return at_line(len(re.findall(r"\r\n?|\n", prefix)) + 1, BAD_LETTERS)


def _plain(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def decode_sheet(data: bytes, clues: Iterable[str], encoding: str | None = None) -> SheetText:
    """The sheet's text. ``clues``: the names and tags of the file, which help choose a guess.

    ``encoding``: the person's choice."""

    if encoding is not None:
        if encoding not in ENCODINGS:
            raise ValueError("Choose one of the listed letters.")
        try:
            return SheetText(_as_text(data, encoding), encoding, True)
        except UnicodeDecodeError as error:
            raise _unreadable(error) from error
    with_mark = data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
    try:
        return SheetText(_as_text(data, "utf-8"), "utf-16" if with_mark else "utf-8", True)
    except UnicodeDecodeError as error:
        if with_mark or data.startswith(codecs.BOM_UTF8):
            raise _unreadable(error) from error
        unreadable = _unreadable(error)
    known = [clue for it in clues if (clue := _plain(it)) and not clue.isascii()]
    readable: list[SheetText] = []
    for name in ENCODINGS[1:]:
        try:
            read = SheetText(_as_text(data, name), name, False)
        except ValueError:
            continue
        readable.append(read)
        if _shows(read.text, known):
            # A matching name can guide the guess, never prove the rest of the text.
            return read
    if not readable:
        raise unreadable
    return readable[0]


def _shows(text: str, clues: Sequence[str]) -> bool:
    """Whether a name in the sheet is one that the file, its folder or its tags have too."""

    if not clues:
        return False
    # Line by line: one pattern over the whole text takes hours for a sheet of blank lines.
    for line in text.splitlines():
        match = _NAMING_LINE.fullmatch(line.strip())
        if match is None:
            continue
        value = match[2]
        if match[1].upper() == "FILE" and (named := _FILE.fullmatch(match[0])):
            value = PureWindowsPath(named[1] or named[2]).stem
        said = _plain(value.strip('"'))
        if not said.isascii() and any(said == clue or said in clue for clue in clues):
            return True
    return False


def read_album(
    sheet: Sheet,
    path: Path,
    audio: AlbumAudio,
    *,
    clues: Iterable[str] = (),
    encoding: str | None = None,
    separate_intro: bool = False,
) -> ReadAlbum:
    """The songs that this sheet gives for this file, or ``ValueError`` with the reason."""

    if sheet.kind == "table_inside":
        return ReadAlbum(sheet, _from_table(sheet.data, audio, separate_intro=separate_intro), None)
    read = decode_sheet(sheet.data, clues, encoding)
    return read_text_album(sheet, path, audio, read, separate_intro=separate_intro)


def read_text_album(
    sheet: Sheet, path: Path, audio: AlbumAudio, read: SheetText, *, separate_intro: bool
) -> ReadAlbum:
    """Plan a decoded sheet. Its guess remains visible even when a line is refused."""
    lines = read.text.splitlines()
    places = [
        (index, match)
        for index, line in enumerate(lines)
        if (match := _FILE.fullmatch(line.strip())) is not None
    ]
    if len(places) != 1 or places[0][1][0].split()[-1].upper() not in _SOUND_FILES:
        check_data_tracks(lines)
    if not places:
        raise at_line(
            next(
                (i for i, line in enumerate(lines, 1) if line.strip().upper().startswith("FILE")), 1
            ),
            NAMES_ANOTHER,
        )
    first = places[0][1]
    original = first[1] or first[2]
    named = PureWindowsPath(original).name
    # Only the exact same name may repeat. Never collapse two folders to one basename.
    for index, match in places:
        if (match[1] or match[2]) != original:
            raise at_line(index + 1, SEVERAL_FILES)
        if match[0].split()[-1].upper() not in _SOUND_FILES:
            raise at_line(index + 1, NAMES_ANOTHER)
        # Which file it is was decided by sheets_for.
        lines[index] = f'FILE "{_THE_FILE}" WAVE'
    album = plan_cue_album(
        "\n".join(lines).encode("utf-8"),
        source_name=_THE_FILE,
        sample_rate=audio.sample_rate,
        total_samples=audio.total_samples,
        separate_intro=separate_intro,
    )
    own = named.casefold() == path.name.casefold()
    return ReadAlbum(sheet, album, read, None if own else named)


def _from_table(data: bytes, audio: AlbumAudio, *, separate_intro: bool) -> CueAlbum:
    """The table of songs that a FLAC keeps in samples. Its last entry is the end of the disc."""

    from mutagen.flac import CueSheet

    try:
        table: Any = cast(Any, CueSheet)(data)
        tracks = [*table.tracks]
    except Exception as error:  # mutagen raises its own and struct's errors for a damaged block
        raise ValueError(TABLE_BROKEN) from error
    songs = tracks[:-1]
    if len(songs) < 2:
        raise ValueError(ONE_SONG)
    if tracks[-1].start_offset != audio.total_samples:
        raise ValueError(TABLE_LENGTH)
    starts: list[int] = []
    pauses: list[int] = []
    first = songs[0].track_number
    for number, track in enumerate(songs, first):
        points = {point.index_number: point.index_offset for point in track.indexes}
        if track.type != 0:
            raise ValueError(DATA_TRACK)
        if (
            track.track_number != number
            or not 1 <= number <= 99
            or 1 not in points
            or len(points) != len(track.indexes)
            or points.get(0, 0) > points[1]
        ):
            raise ValueError(TABLE_BROKEN)
        if track.pre_emphasis:
            raise ValueError(EMPHASIS.format(number=number))
        start = track.start_offset + points[1]
        if starts and start <= starts[-1]:
            raise ValueError(TABLE_BROKEN)
        if start >= audio.total_samples:
            raise ValueError(BEYOND_END.format(number=number))
        if starts and 0 in points and points[0] < points[1]:
            pauses.append(number)
        starts.append(start)
    return CueAlbum(
        segments(
            starts,
            audio.total_samples,
            [{} for _start in starts],
            first=first,
            separate_intro=separate_intro,
        ),
        intro_samples=starts[0],
        after_pause=tuple(pauses),
    )


__all__ = [
    "BAD_LETTERS",
    "ENCODINGS",
    "NO_SHEET",
    "ReadAlbum",
    "Sheet",
    "SheetText",
    "decode_sheet",
    "read_album",
    "read_text_album",
    "sheets_for",
    "sheets_inside",
]
