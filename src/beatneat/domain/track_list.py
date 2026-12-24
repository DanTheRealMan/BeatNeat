"""Paste a track list (0.9.8): read pasted lines and pair them with one album's songs.

For albums no database knows (bootlegs, private pressings, rare releases) a person selects the
songs of one album in Library and pastes its track list. This module is pure: it reads the text
and proposes which line belongs to which song. ``automation/track_list.py`` turns the pairs into
an ordinary tag-editor preview (old and new values, confirmation, backup, Undo).

Reading the text (``parse_track_list``): each line is one track. A line may start with a number
("1.", "01 -", "3)", "#4", "Track 6:", a tab), a disc and track ("1-03", a taper's "d1t03",
or "101", "102", ... when every number of the list has three digits), a vinyl side ("A1", "B2":
counted in list order) and end with a length ("3:45", "(4:02)", "[1:02:03]", "- 3:45"). A bare
number followed by a space is a track number only when the list is numbered (some line has a
clear number, or every line starts with a number), so "99 Red Kites" in an unnumbered list keeps
its number. A four-digit number from 1000 up looks like a year ("1999 - Opening") and is never a
track number: it stays in the title. "Artist - Title" is read when every line has a spaced dash,
the parts after the dashes differ ("Opening - Live" on every line is a title) and no part before
a dash is only a number, or when the person says the lines start with the artist. Quotes
around a title are removed. Headings ("Tracklist", "Side A", "Disc 2") are skipped and
reported; "Disc 2" or "CD 2" gives the lines below it disc 2.

Pairing lines with songs (``match_track_list``), each step only where it is unambiguous (one
song and one line agree, both ways) and never across discs (a song's disc is its disc number,
else a "CD 2" or "Disc 2" folder, else a "2-03" or "d2t03" file name): the person's own
choices; a title that equals the song's title or file name; the song's track number; a number
in its file name ("03 ...", "Track 03", "d1t03"); its length (within two seconds); then the
remaining songs in path order when as many songs as lines remain. The number steps use only
the numbers the lines give; a line without a number is paired by title, length or order. A
song on disc 2 or later is paired by number only with a line that names its disc ("2-03",
"d2t03", a "Disc 2" heading): a list numbered 1 to 20 for the whole album would otherwise give
disc 2's first song disc 1's first line. Such a song left without a line says why
(``why_unpaired``). A
pair whose lengths differ by more than five seconds is flagged for the person to check. The
track total is the highest track number of each disc.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import PureWindowsPath
from typing import Annotated, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from beatneat.domain.tag_editor import validate_tag_date

MAX_TRACK_LIST_TEXT: Final = 65_536
MAX_TRACK_LIST_ENTRIES: Final = 256
MAX_LENGTH_SECONDS: Final = 24 * 60 * 60
# Pair by length within this many seconds; flag a pair whose lengths differ by more.
LENGTH_PAIR_SECONDS: Final = 2.0
LENGTH_WARNING_SECONDS: Final = 5.0

type TrackListField = Literal["title", "track_number", "track_total", "disc_number", "artist"]
TRACK_LIST_FIELDS: Final[tuple[TrackListField, ...]] = (
    "title",
    "track_number",
    "track_total",
    "disc_number",
    "artist",
)
type PairedBy = Literal["chosen", "title", "file_name", "track_number", "length", "file_order"]
# Why a song has no line: the list's numbers do not say which disc they count.
type UnpairedBecause = Literal["numbers_not_by_disc"]

type _Text = Annotated[str, Field(strict=True, min_length=1, max_length=4096)]


class TrackListEntry(BaseModel):
    """One line of a track list: its title, and its number, artist and length when known."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    title: _Text
    number: int | None = Field(default=None, strict=True, ge=1, le=9999)
    artist: _Text | None = None
    length_seconds: int | None = Field(default=None, strict=True, ge=0, le=MAX_LENGTH_SECONDS)
    disc: int | None = Field(default=None, strict=True, ge=1, le=99)

    @field_validator("title", "artist", mode="after")
    @classmethod
    def _trimmed(cls, value: str | None) -> str | None:
        if value is not None and (value != value.strip() or "\x00" in value):
            raise ValueError("Remove spaces around the text and any control characters.")
        return value


@dataclass(frozen=True, slots=True)
class ParsedTrackList:
    entries: tuple[TrackListEntry, ...]
    # The text's line numbers (from 1) that were read as headings, not tracks.
    skipped_lines: tuple[int, ...]
    artist_first: bool


@dataclass(frozen=True, slots=True)
class TrackListSong:
    """What the pairing reads of one selected song (from the Library's records)."""

    inventory_id: int
    path: str
    track_number: int | None = None
    duration_seconds: float | None = None
    title: str | None = None
    disc_number: int | None = None


@dataclass(frozen=True, slots=True)
class TrackListPair:
    inventory_id: int
    # The entry's line in the list (from 1), or None: no line for this song.
    line: int | None
    how: PairedBy | None
    length_differs: bool = False
    why_unpaired: UnpairedBecause | None = None

    def document(self) -> dict[str, object]:
        return {
            "inventory_id": self.inventory_id,
            "line": self.line,
            "how": self.how,
            "length_differs": self.length_differs,
            "why_unpaired": self.why_unpaired,
        }


class TrackReference(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    inventory_id: int = Field(strict=True, ge=1, le=2**63 - 1)
    path: str = Field(strict=True, min_length=1, max_length=32767)


class TrackListChoice(BaseModel):
    """The person's own pairing of one song: a line of the list, or None to leave it out."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    inventory_id: int = Field(strict=True, ge=1, le=2**63 - 1)
    line: int | None = Field(strict=True, ge=1, le=MAX_TRACK_LIST_ENTRIES)


class AlbumFieldValues(BaseModel):
    """Album details typed once for every paired song. Empty text means: leave it as it is."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    album: _Text | None = None
    album_artist: _Text | None = None
    date: str | None = Field(default=None, max_length=10)
    disc_number: int | None = Field(default=None, strict=True, ge=1, le=9999)
    disc_total: int | None = Field(default=None, strict=True, ge=1, le=9999)

    @field_validator("album", "album_artist", "date", mode="before")
    @classmethod
    def _stripped(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip() or None
        return value

    @field_validator("date", mode="after")
    @classmethod
    def _date(cls, value: str | None) -> str | None:
        if value is not None:
            validate_tag_date(value)
        return value

    @model_validator(mode="after")
    def _disc(self) -> Self:
        if (
            self.disc_number is not None
            and self.disc_total is not None
            and self.disc_number > self.disc_total
        ):
            raise ValueError("The disc number cannot be larger than the number of discs.")
        return self

    def values(self) -> dict[str, str]:
        """The tag values to set, by tag field."""

        found = {
            "album": self.album,
            "album_artist": self.album_artist,
            "date": self.date,
            "disc_number": None if self.disc_number is None else str(self.disc_number),
            "disc_total": None if self.disc_total is None else str(self.disc_total),
        }
        return {field: value for field, value in found.items() if value is not None}


class TrackListPreviewRequest(BaseModel):
    """``library.tags.track_list.preview``: the selected songs and the pasted list."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tracks: tuple[TrackReference, ...] = Field(min_length=1, max_length=MAX_TRACK_LIST_ENTRIES)
    text: str | None = Field(default=None, min_length=1, max_length=MAX_TRACK_LIST_TEXT)
    entries: tuple[TrackListEntry, ...] | None = Field(
        default=None, min_length=1, max_length=MAX_TRACK_LIST_ENTRIES
    )
    artist_first: bool | None = Field(default=None, strict=True)
    matches: tuple[TrackListChoice, ...] = Field(default=(), max_length=MAX_TRACK_LIST_ENTRIES)
    # Empty: only the album details typed once (``album_fields``) are written.
    fields: tuple[TrackListField, ...] = Field(
        default=TRACK_LIST_FIELDS, max_length=len(TRACK_LIST_FIELDS)
    )
    album_fields: AlbumFieldValues | None = None
    navidrome_write_now: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def _one_list(self) -> Self:
        if (self.text is None) == (self.entries is None):
            raise ValueError("Give the track list either as text or as entries.")
        if self.artist_first is not None and self.text is None:
            raise ValueError("artist_first only applies to text.")
        ids = [track.inventory_id for track in self.tracks]
        if len(set(ids)) != len(ids):
            raise ValueError("Choose each song only once.")
        chosen = [choice.inventory_id for choice in self.matches]
        if len(set(chosen)) != len(chosen) or not set(chosen) <= set(ids):
            raise ValueError("Pair each selected song at most once.")
        if len(set(self.fields)) != len(self.fields):
            raise ValueError("Name each field once.")
        if not self.fields and (self.album_fields is None or not self.album_fields.values()):
            raise ValueError("Choose at least one field to write.")
        return self

    def parsed(self) -> ParsedTrackList:
        if self.entries is not None:
            return ParsedTrackList(self.entries, (), False)
        return parse_track_list(self.text or "", artist_first=self.artist_first)


# -- reading the text -----------------------------------------------------------------------

_DASH: Final = "-\u2013\u2014"
_HEADING: Final = re.compile(
    r"^(?:track\s*list(?:ing)?|tracks|side\s+[a-z0-9]{1,2})\s*:?$",
    re.IGNORECASE,
)
_DISC_HEADING: Final = re.compile(
    r"^(?:disc|disk|cd)\s*(?P<disc>\d{1,2})(?:\s*[:" + _DASH + r"].*)?\s*:?$",
    re.IGNORECASE,
)
_VINYL: Final = re.compile(r"^[A-Ha-h]\d{1,2}(?:[.)]\s*|\s+)(?P<rest>\S.*)$")
_SEPARATOR: Final = r"(?:[.):\]]\s*|\s+)(?:[" + _DASH + r"]\s+)?"
_DISC_TRACK: Final = re.compile(
    r"^(?P<disc>\d{1,2})-(?P<number>\d{1,3})" + _SEPARATOR + r"(?P<rest>\S.*)$"
)
# A taper's disc and track ("d1t03", "gd77-05-08d1t03").
_TAPER: Final = re.compile(
    r"^[a-z0-9-]*?d(?P<disc>\d{1,2})t(?P<number>\d{1,3})" + _SEPARATOR + r"(?P<rest>\S.*)$",
    re.IGNORECASE,
)
# A clear number: "1.", "1)", "1:", "1]", "1 -", "#1", "Track 1".
_STRONG: Final = re.compile(
    r"^(?:(?:#|track\s*)(?P<a>\d{1,4})\s*[.):\]]?\s*"
    r"|(?P<b>\d{1,4})\s*(?:[.):\]]|\s[" + _DASH + r"]|[" + _DASH + r"]\s))"
    r"\s*(?P<rest>\S.*)$",
    re.IGNORECASE,
)
_WEAK: Final = re.compile(r"^(?P<number>\d{1,4})\s+(?P<rest>\S.*)$")
# The lowest four-digit number, which looks like a year ("1999 - Opening"), not a track number.
_YEAR_LIKE: Final = 1000
_TIME: Final = r"(?P<time>\d{1,2}(?::\d{2}){1,2})"
_LENGTH: Final = (
    re.compile(r"\s*[(\[]\s*" + _TIME + r"\s*[)\]]\s*$"),
    re.compile(r"(?:\s*[" + _DASH + r"]\s*|\s+)" + _TIME + r"\s*$"),
)
_ARTIST_SPLIT: Final = re.compile(r"\s+[" + _DASH + r"]\s+")
_QUOTES: Final = (('"', '"'), ("\u201c", "\u201d"), ("\u201e", "\u201c"), ("'", "'"))


@dataclass(slots=True)
class _Line:
    number: int | None
    strong: bool
    text: str
    length: int | None
    disc: int | None = None
    # A weak number as it was typed ("007"), to put back when the list is not numbered.
    digits: str = ""


def parse_track_list(text: str, *, artist_first: bool | None = None) -> ParsedTrackList:
    """Read pasted text, one track per line (see the module)."""

    if len(text) > MAX_TRACK_LIST_TEXT:
        raise ValueError("The track list is too long. Paste at most 64 KB of text.")
    lines: list[_Line] = []
    skipped: list[int] = []
    heading_disc: int | None = None
    for index, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if not stripped:
            continue
        if (heading := _DISC_HEADING.match(stripped)) is not None:
            heading_disc = int(heading.group("disc")) or None
            skipped.append(index)
            continue
        if _HEADING.match(stripped):
            skipped.append(index)
            continue
        read = _read_line(raw)
        if read is None:
            skipped.append(index)
            continue
        if read.disc is None:
            read.disc = heading_disc
        lines.append(read)
    if not lines:
        raise ValueError("The pasted text has no track lines.")
    if len(lines) > MAX_TRACK_LIST_ENTRIES:
        raise ValueError(f"A track list can have at most {MAX_TRACK_LIST_ENTRIES} tracks.")
    numbered = any(line.strong for line in lines) or all(line.number is not None for line in lines)
    if not numbered:
        for line in lines:
            if line.number is not None and not line.strong:
                line.text = _rejoin(line)
                line.number = None
    _three_digit_discs(lines)
    texts = [line.text for line in lines]
    if artist_first is None:
        artist_first = _reads_artists(texts)
    entries: list[TrackListEntry] = []
    for line in lines:
        artist, title = _split_artist(line.text) if artist_first else (None, line.text)
        entries.append(
            TrackListEntry(
                title=_unquoted(title)[:4096].strip(),
                number=line.number,
                artist=None if artist is None else artist[:4096].strip(),
                length_seconds=line.length,
                disc=line.disc,
            )
        )
    return ParsedTrackList(tuple(entries), tuple(skipped), artist_first)


def _three_digit_discs(lines: Sequence[_Line]) -> None:
    """ "101", "102", "201": disc and track, when every number of the list reads that way."""

    numbers = [line for line in lines if line.number is not None]
    if (
        len(numbers) >= 2
        and all(line.disc is None for line in lines)
        and all(
            line.number is not None and 101 <= line.number <= 999 and line.number % 100 >= 1
            for line in numbers
        )
    ):
        for line in numbers:
            line.disc, line.number = divmod(line.number or 0, 100)


def _reads_artists(texts: Sequence[str]) -> bool:
    """Every line has a spaced dash, the parts after them are not all the same, and no part
    before them is only a number ("1999 - Opening" is a title)."""

    if not all(_ARTIST_SPLIT.search(value) for value in texts):
        return False
    split = [_split_artist(value) for value in texts]
    if any(artist is not None and artist.isdigit() for artist, _title in split):
        return False
    rights = {_key(title) for _artist, title in split}
    return len(texts) > 1 and len(rights) > 1


def _read_line(raw: str) -> _Line | None:
    number: int | None = None
    disc: int | None = None
    strong = False
    length: int | None = None
    if "\t" in raw:
        cells = [cell.strip() for cell in raw.split("\t") if cell.strip()]
        if len(cells) > 1 and cells[0].isdigit() and _track_number(cells[0]) is not None:
            number, strong = int(cells.pop(0)), True
        if len(cells) > 1 and (seconds := _seconds(cells[-1])) is not None:
            length = seconds
            cells.pop()
        line = " - ".join(cells)
    else:
        line = raw.strip()
    digits = ""
    if number is None:
        before = line
        disc, number, strong, line = _number(line)
        if number is not None and not strong:
            digits = before[: len(before) - len(line)].strip()
    for pattern in _LENGTH:
        found = pattern.search(line)
        if found is not None and found.start() > 0:
            seconds = _seconds(found.group("time"))
            if seconds is not None:
                length = seconds if length is None else length
                line = line[: found.start()].rstrip()
                break
    line = line.strip().strip(_DASH).strip()
    if not line or "\x00" in line:
        return None
    if number == 0:
        number = None
    return _Line(number, strong, line, length, disc or None, digits)


def _number(line: str) -> tuple[int | None, int | None, bool, str]:
    """(disc, track number, a clear number, the rest of the line)."""

    for pattern in (_TAPER, _DISC_TRACK):
        if (found := pattern.match(line)) is not None:
            return (
                int(found.group("disc")),
                int(found.group("number")),
                True,
                found.group("rest"),
            )
    if (found := _VINYL.match(line)) is not None:
        return None, None, True, found.group("rest")
    if (found := _STRONG.match(line)) is not None:
        number = _track_number(found.group("a") or found.group("b"))
        return (None, None, False, line) if number is None else (None, number, True, found["rest"])
    if (found := _WEAK.match(line)) is not None:
        number = _track_number(found.group("number"))
        return (None, None, False, line) if number is None else (None, number, False, found["rest"])
    return None, None, False, line


def _track_number(digits: str) -> int | None:
    """The track number the digits give; None for a four-digit number that looks like a year."""

    number = int(digits)
    return None if len(digits) == 4 and number >= _YEAR_LIKE else number


def _rejoin(line: _Line) -> str:
    return f"{line.digits or line.number} {line.text}"


def _seconds(value: str) -> int | None:
    if re.fullmatch(r"\d{1,2}(?::\d{2}){1,2}", value.strip()) is None:
        return None
    parts = [int(part) for part in value.strip().split(":")]
    if any(part >= 60 for part in parts[1:]):
        return None
    total = 0
    for part in parts:
        total = total * 60 + part
    return total if total <= MAX_LENGTH_SECONDS else None


def _split_artist(text: str) -> tuple[str | None, str]:
    found = _ARTIST_SPLIT.search(text)
    if found is None:
        return None, text
    artist, title = text[: found.start()].strip(), text[found.end() :].strip()
    if not artist or not title:
        return None, text
    return _unquoted(artist), title


def _unquoted(text: str) -> str:
    value = text.strip()
    for opening, closing in _QUOTES:
        if len(value) > 2 and value.startswith(opening) and value.endswith(closing):
            inner = value[1:-1].strip()
            if inner and opening not in inner and closing not in inner:
                return inner
    return value


def positions(entries: Sequence[TrackListEntry]) -> tuple[int, ...]:
    """Each entry's track number: its own number, else its place among its disc's lines."""

    counts: dict[int | None, int] = {}
    found: list[int] = []
    for entry in entries:
        counts[entry.disc] = counts.get(entry.disc, 0) + 1
        found.append(entry.number if entry.number is not None else counts[entry.disc])
    return tuple(found)


def track_totals(entries: Sequence[TrackListEntry]) -> tuple[int, ...]:
    """Each entry's track total: the highest track number on its disc."""

    numbers = positions(entries)
    highest: dict[int | None, int] = {}
    for entry, number in zip(entries, numbers, strict=True):
        highest[entry.disc] = max(highest.get(entry.disc, 0), number)
    return tuple(highest[entry.disc] for entry in entries)


def track_total(entries: Sequence[TrackListEntry]) -> int | None:
    """The list's track total when it is one disc, else None (each disc has its own)."""

    totals = set(zip((entry.disc for entry in entries), track_totals(entries), strict=True))
    discs = {disc for disc, _total in totals}
    return max((total for _disc, total in totals), default=0) if len(discs) <= 1 else None


# -- pairing lines with songs ---------------------------------------------------------------

_STEM_NUMBER: Final = re.compile(r"^\s*(?:\d{1,2}[-.])?\d{1,3}(?:\s*[.)\]_" + _DASH + r"]|\s)\s*")
_FILE_NUMBERS: Final = (
    re.compile(r"^\s*(?:\d{1,2}[-.])?(\d{1,3})(?!\d)"),
    re.compile(r"d\d{1,2}t(\d{1,3})(?!\d)", re.IGNORECASE),
    re.compile(r"(?:^|[^a-z])t(?:rack)?[ _-]?(\d{1,3})(?!\d)", re.IGNORECASE),
)
_FOLDER_DISC: Final = re.compile(r"^(?:cd|disc|disk)\s*[-_.]?\s*0*(\d{1,2})(?!\d)", re.IGNORECASE)
_FILE_DISCS: Final = (
    re.compile(r"^\s*(\d{1,2})-\d{1,3}(?!\d)"),
    re.compile(r"d(\d{1,2})t\d{1,3}(?!\d)", re.IGNORECASE),
)


def song_disc(song: TrackListSong) -> int | None:
    """The song's disc: its disc number, else its "CD 2" or "Disc 2" folder, else its name."""

    if song.disc_number is not None and song.disc_number >= 1:
        return song.disc_number
    path = PureWindowsPath(song.path)
    if (found := _FOLDER_DISC.match(path.parent.name)) is not None and int(found.group(1)):
        return int(found.group(1))
    for pattern in _FILE_DISCS:
        if (found := pattern.search(path.stem)) is not None and int(found.group(1)):
            return int(found.group(1))
    return None


def match_track_list(
    entries: Sequence[TrackListEntry],
    songs: Sequence[TrackListSong],
    chosen: Mapping[int, int | None],
) -> tuple[TrackListPair, ...]:
    """Pair each song with at most one line (see the module); in the order of ``songs``."""

    known = {song.inventory_id for song in songs}
    if not set(chosen) <= known:
        raise ValueError("Pair only the selected songs.")
    lines = [line for line in chosen.values() if line is not None]
    if len(set(lines)) != len(lines):
        raise ValueError("Choose each line of the track list once.")
    for line in lines:
        if not 1 <= line <= len(entries):
            raise ValueError(f"The track list has no line {line}.")
    found: dict[int, tuple[int | None, PairedBy | None]] = {
        key: (line, "chosen") for key, line in chosen.items()
    }
    discs = {song.inventory_id: song_disc(song) for song in songs}
    songs_left = [song for song in songs if song.inventory_id not in found]
    lines_left = [index for index in range(len(entries)) if index + 1 not in set(lines)]

    def same_disc(song: TrackListSong, index: int) -> bool:
        disc = entries[index].disc
        return disc is None or discs[song.inventory_id] in (None, disc)

    def numbers_fit(song: TrackListSong, index: int) -> bool:
        """The line's number counts the song's disc: the line names a disc, or the song is on
        the first disc (a list numbered through the whole album starts there) or no disc."""

        return entries[index].disc is not None or discs[song.inventory_id] in (None, 1)

    def pair_unique(how: Callable[[TrackListSong, int], PairedBy | None]) -> None:
        """Pair where one song and one line agree, both ways."""

        by_song: dict[int, list[tuple[int, PairedBy]]] = {}
        by_line: dict[int, list[int]] = {}
        for song in songs_left:
            for index in lines_left:
                if same_disc(song, index) and (kind := how(song, index)) is not None:
                    by_song.setdefault(song.inventory_id, []).append((index, kind))
                    by_line.setdefault(index, []).append(song.inventory_id)
        for song in list(songs_left):
            options = by_song.get(song.inventory_id, [])
            if len(options) == 1 and by_line[options[0][0]] == [song.inventory_id]:
                index, kind = options[0]
                found[song.inventory_id] = (index + 1, kind)
                songs_left.remove(song)
                lines_left.remove(index)

    # Titles: the song's title or its file name equals the line's title.
    titles = {index: _key(entries[index].title) for index in lines_left}
    tags = {song.inventory_id: _key(song.title or "") for song in songs_left}
    names = {song.inventory_id: _file_keys(song.path) for song in songs_left}

    def by_title(song: TrackListSong, index: int) -> PairedBy | None:
        key = titles[index]
        if not key:
            return None
        if key == tags[song.inventory_id]:
            return "title"
        return "file_name" if key in names[song.inventory_id] else None

    pair_unique(by_title)

    # Numbers the lines give: the song's track number, then a number in its file name.
    def by_number(song: TrackListSong, index: int) -> PairedBy | None:
        number = entries[index].number
        matched = number is not None and number == song.track_number
        return "track_number" if matched and numbers_fit(song, index) else None

    file_numbers = {song.inventory_id: _file_number(song.path) for song in songs_left}

    def by_file_number(song: TrackListSong, index: int) -> PairedBy | None:
        number = entries[index].number
        matched = number is not None and number == file_numbers[song.inventory_id]
        return "file_name" if matched and numbers_fit(song, index) else None

    pair_unique(by_number)
    pair_unique(by_file_number)

    # Lengths within two seconds.
    def by_length(song: TrackListSong, index: int) -> PairedBy | None:
        length = entries[index].length_seconds
        if song.duration_seconds is None or length is None:
            return None
        return "length" if abs(song.duration_seconds - length) <= LENGTH_PAIR_SECONDS else None

    pair_unique(by_length)

    # Path order, when as many songs as lines are left and no pair crosses a disc.
    if songs_left and len(songs_left) == len(lines_left):
        ordered = sorted(songs_left, key=lambda song: _natural(song.path))
        order = list(zip(ordered, list(lines_left), strict=True))
        if all(same_disc(song, index) for song, index in order):
            for song, index in order:
                found[song.inventory_id] = (index + 1, "file_order")

    # The songs the number steps passed over: a numbered line that names no disc was left.
    passed_over = {
        song.inventory_id
        for song in songs_left
        if song.inventory_id not in found
        and any(
            entries[index].number is not None and not numbers_fit(song, index)
            for index in lines_left
        )
    }
    result: list[TrackListPair] = []
    for song in songs:
        paired_line, how_paired = found.get(song.inventory_id, (None, None))
        why: UnpairedBecause | None = (
            "numbers_not_by_disc" if song.inventory_id in passed_over else None
        )
        differs = False
        if paired_line is not None and song.duration_seconds is not None:
            length = entries[paired_line - 1].length_seconds
            differs = (
                length is not None and abs(song.duration_seconds - length) > LENGTH_WARNING_SECONDS
            )
        result.append(TrackListPair(song.inventory_id, paired_line, how_paired, differs, why))
    return tuple(result)


def _key(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text).casefold()
    return "".join(character for character in folded if character.isalnum())


def _stem(path: str) -> str:
    return PureWindowsPath(path).stem


def _file_keys(path: str) -> set[str]:
    stem = _stem(path)
    bare = _STEM_NUMBER.sub("", stem, count=1)
    keys = {_key(stem), _key(bare)}
    parts = _ARTIST_SPLIT.split(bare)
    if len(parts) > 1:
        keys.add(_key(parts[-1]))
    keys.discard("")
    return keys


def _file_number(path: str) -> int | None:
    stem = _stem(path)
    for pattern in _FILE_NUMBERS:
        found = pattern.search(stem)
        if found is not None:
            return int(found.group(1))
    return None


def _natural(path: str) -> list[int | str]:
    """The whole path in natural order (CD1\\02 before CD2\\01, Track 9 before Track 10)."""

    return [
        int(part) if part.isdigit() else part.casefold()
        for part in re.split(r"(\d+)", str(PureWindowsPath(path)))
    ]
