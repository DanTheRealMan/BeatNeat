"""Plan sample ranges in a single-file album. A cue sheet never chooses a path to open.

0.9.13: :func:`plan_cue_album` reads the album's own lines too, and each refusal says in plain words
what doesn't fit. A pause before a song (INDEX 00) is a part of the file: it stays at the end of the
song before, as a CD player counts it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import PureWindowsPath
from typing import Final

from beatneat.application.cue_sheets import _MAX_BYTES, _decoded
from beatneat.audio import cd_edition_toc as toc

# Keep the disc reader's syntax but accept only ASCII for keywords, not Unicode lookalikes.
_FLAGS = re.IGNORECASE | re.ASCII
_FILE = re.compile(toc._CUE_FILE.pattern, _FLAGS)
_TRACK = re.compile(toc._CUE_TRACK.pattern, _FLAGS)
_DATA = re.compile(r"TRACK\s+\d+\s+MODE[12](?:/\d+)?", _FLAGS)
_TIME = r"[0-9]{1,3}:[0-9]{2}:[0-9]{2}"
_INDEX = re.compile(rf"INDEX\s+([0-9]{{2}})\s+({_TIME})", _FLAGS)
_GAP = re.compile(rf"(?:PREGAP|POSTGAP)\s+({_TIME})", _FLAGS)
_SUPPORTED_FLAGS = re.compile(r"FLAGS(?:\s+(?:DCP|SCMS))+", _FLAGS)
_REMARK: Final = re.compile(
    r'REM\s+(DATE|GENRE|DISCNUMBER|TOTALDISCS)\s+(?:"([^"]*)"|(.*))', _FLAGS
)
# The lines that say which sound a song has. A damaged one must not pass for an unknown one.
_CUTS: Final = ("TRACK", "INDEX", "FILE", "FLAGS", "PREGAP", "POSTGAP")
_DAMAGED: Final = re.compile(
    r"""(TRACK|INDEX|FILE|FLAGS|PREGAP|POSTGAP)(?=[0-9"':;=])|(FLAG)(?=\s)""", _FLAGS
)
_NAMES_SOUND: Final = re.compile(
    r'.*\.[A-Z0-9]{2,4}"?\s+(?:WAVE|FLAC|MP3|AIFF|BINARY|MOTOROLA)', _FLAGS
)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028\u2029]")

DATA_TRACK: Final = "This sheet has a data track. BeatNeat can't split it."
BAD_TIME: Final = "This time is wrong. Use minutes, seconds and frames, like 0:32:00."
BAD_MARK: Final = "The marks in this song are out of order."
BAD_TEXT: Final = "There is a letter here that BeatNeat can't read."
NAMES_ANOTHER: Final = "The cue sheet must name the selected WAV or FLAC file."
SEVERAL_FILES: Final = "The cue sheet names several files, so its songs are not all in this one."
BAD_ORDER: Final = "The songs of the cue sheet don't begin one after the other."
BEYOND_END: Final = "The cue sheet is for a longer file: song {number} begins at or after its end."
BETWEEN_SAMPLES: Final = (
    "Song {number} would begin between two samples of this file, so it can't be cut exactly."
)
BAD_TRACK: Final = "Use two-digit song numbers from 01 to 99 in order, without skipping any."
BAD_INDEX: Final = "Song {number} needs exactly one start (INDEX 01) in the cue sheet."
BAD_LABEL: Final = "Check for a repeated title or artist, or missing quotation marks."
EMPHASIS: Final = (
    "Song {number} has a mark (FLAGS PRE or 4CH) that a cut file can't keep. It would sound wrong."
)
ONE_SONG: Final = "The cue sheet has only one song. There is nothing to split."


@dataclass(frozen=True, slots=True)
class CueSegment:
    """A song's half-open range of samples per channel."""

    number: int
    start_sample: int
    end_sample: int
    title: str | None = None
    performer: str | None = None


@dataclass(frozen=True, slots=True)
class CueAlbum:
    """The songs of one file, and what the sheet says of the album."""

    songs: tuple[CueSegment, ...]
    title: str | None = None
    performer: str | None = None
    date: str | None = None
    genre: str | None = None
    disc_number: int | None = None
    disc_total: int | None = None
    # The songs that begin after a pause: it stays at the end of the song before.
    after_pause: tuple[int, ...] = ()
    intro_samples: int = 0
    gaps: bool = False


@dataclass(slots=True)
class _Remarks:
    values: dict[str, str]

    def number(self, name: str) -> int | None:
        text = self.values.get(name, "").lstrip("0")
        return int(text) if len(text) <= 3 and text.isascii() and text.isdigit() else None


def check_data_tracks(lines: Iterable[str]) -> None:
    # A mixed disc can also name another file. Explain the data track first.
    for row, line in enumerate(lines, 1):
        if _DATA.fullmatch(line.strip()):
            raise at_line(row, DATA_TRACK)


def at_line(line: int, reason: str) -> ValueError:
    return ValueError(f"Line {line}: {reason}")


@dataclass(slots=True)
class _Track:
    number: int
    line: int
    labels: dict[str, str]
    start: int | None = None
    pause: int | None = None
    last_index: int = -1
    last_sample: int = -1

    def index(self, line: str, previous: int, rate: int, total: int) -> None:
        match = _INDEX.fullmatch(line)
        if not match:
            raise ValueError(BAD_TIME)
        mark = int(match[1])
        sample = _sample(match[2], self.number, sample_rate=rate, total_samples=total)
        if mark == 1:
            if self.start is not None:
                raise ValueError(BAD_INDEX.format(number=self.number))
            if sample <= previous or sample < self.last_sample:
                raise ValueError(BAD_ORDER)
            self.start = sample
        elif mark == 0:
            if self.last_index != -1 or sample <= previous:
                raise ValueError(BAD_MARK)
            self.pause = sample
        elif self.start is None or mark <= self.last_index or sample <= self.last_sample:
            raise ValueError(BAD_MARK)
        self.last_index, self.last_sample = mark, sample

    def require_start(self) -> int:
        if self.start is None:
            raise at_line(self.line, BAD_INDEX.format(number=self.number))
        return self.start


def _command(line: str) -> str:
    """The command of this line. FILE"B.wav", TRACK03 and a last line cut off in TRAC count as what
    they were: the songs of another file would else be cut out of this one, without a word."""

    key = line.split(maxsplit=1)[0].upper()
    if key in {"REM", "TITLE", "PERFORMER"} or key in _CUTS:
        return key
    if found := _DAMAGED.match(line):
        return found[1].upper() if found[1] else "FLAGS"
    if key == line.upper() and (cut := next((it for it in _CUTS if it.startswith(key)), None)):
        return cut
    return "FILE" if _NAMES_SOUND.fullmatch(line) else key


def _label(labels: dict[str, str], key: str, line: str) -> None:
    value = line[len(key) :].strip()
    if key in labels:
        raise ValueError(BAD_LABEL)
    if value.startswith('"'):
        if len(value) < 2 or not value.endswith('"'):
            raise ValueError(BAD_LABEL)
        value = value[1:-1].strip()
    labels[key] = value


def _require_source(line: str, source_name: str) -> None:
    file = _FILE.fullmatch(line)
    suffix = PureWindowsPath(source_name).suffix.lower()
    if (
        file is None
        or (file[1] or file[2]) != source_name
        or not toc._basename(source_name)
        or suffix not in {".wav", ".flac"}
        or (suffix == ".wav" and line.upper().endswith("FLAC"))
    ):
        raise ValueError(NAMES_ANOTHER)


def _sample(time: str, number: int, *, sample_rate: int, total_samples: int) -> int:
    sectors = toc._time_sectors(time)
    if sectors is None:
        raise ValueError(BAD_TIME)
    sample, remainder = divmod(sectors * sample_rate, toc._SECTORS_PER_SECOND)
    if remainder:
        raise ValueError(BETWEEN_SAMPLES.format(number=number))
    if sample >= total_samples:
        raise ValueError(BEYOND_END.format(number=number))
    return sample


def plan_cue_segments(
    data: bytes, *, source_name: str, sample_rate: int, total_samples: int
) -> tuple[CueSegment, ...]:
    """Partition a known source or raise ValueError without returning a partial plan.

    Each track needs one INDEX 01. Cut only at exact samples, keeping the whole file.
    Labels are optional track text, never filenames or write authority.
    """

    return plan_cue_album(
        data, source_name=source_name, sample_rate=sample_rate, total_samples=total_samples
    ).songs


def plan_cue_album(
    data: bytes,
    *,
    source_name: str,
    sample_rate: int,
    total_samples: int,
    separate_intro: bool = False,
) -> CueAlbum:
    """The songs and the album lines of a sheet that fits this file exactly, or ValueError."""

    if any(type(value) is not int or value <= 0 for value in (sample_rate, total_samples)):
        raise ValueError("The sample rate and length must be positive whole numbers.")
    if not 0 < len(data) <= _MAX_BYTES:
        raise at_line(1, "The cue sheet is empty or too large.")
    try:
        text, _ = _decoded(data)
    except UnicodeDecodeError as error:
        raise at_line(data.count(b"\n", 0, error.start) + 1, BAD_TEXT) from error
    if bad := _CONTROL.search(text):
        raise at_line(len(re.findall(r"\r\n?|\n", text[: bad.start()])) + 1, BAD_TEXT)
    album: dict[str, str] = {}
    remarks = _Remarks({})
    tracks: list[_Track] = []
    track = None
    previous = -1
    file_line = 0
    gaps = False
    lines = text.splitlines()
    check_data_tracks(lines)
    for row, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line:
            continue
        key = _command(line)
        if key == "REM":
            if not track and (found := _REMARK.fullmatch(line)):
                value = (found[2] if found[2] is not None else found[3]).strip()
                if value:
                    remarks.values.setdefault(found[1].upper(), value)
        elif key == "FILE":
            try:
                _require_source(line, source_name)
            except ValueError as error:
                raise at_line(row, SEVERAL_FILES if file_line else NAMES_ANOTHER) from error
            file_line = row
        elif key == "TRACK":
            if not file_line:
                raise at_line(row, NAMES_ANOTHER)
            if track:
                track.require_start()
                previous = track.last_sample
            match = _TRACK.fullmatch(line)
            if not match or not (number := int(match[1])) or (track and number != track.number + 1):
                raise at_line(row, BAD_TRACK)
            track = _Track(number, row, {})
            tracks.append(track)
        elif key in {"TITLE", "PERFORMER"}:
            try:
                _label(track.labels if track else album, key, line)
            except ValueError as error:
                raise at_line(row, BAD_LABEL) from error
        elif key in {"INDEX", "PREGAP", "POSTGAP", "FLAGS"}:
            if track is None:
                raise at_line(row, BAD_TRACK)
            if key == "INDEX":
                try:
                    track.index(line, previous, sample_rate, total_samples)
                except ValueError as error:
                    raise at_line(row, str(error)) from error
            elif key == "FLAGS":
                if not _SUPPORTED_FLAGS.fullmatch(line):
                    raise at_line(row, EMPHASIS.format(number=track.number))
            else:
                gap = _GAP.fullmatch(line)
                if not gap or toc._time_sectors(gap[1]) is None:
                    raise at_line(row, BAD_TIME)
                gaps = True
        # Other commands (e.g. COMPOSER) do not select a file or a cut.
    if not tracks:
        raise at_line(file_line or 1, BAD_TRACK if file_line else NAMES_ANOTHER)
    starts = [item.require_start() for item in tracks]
    if len(tracks) < 2:
        raise at_line(tracks[0].line, ONE_SONG)
    return CueAlbum(
        songs=segments(
            starts,
            total_samples,
            [item.labels for item in tracks],
            first=tracks[0].number,
            separate_intro=separate_intro,
        ),
        title=album.get("TITLE") or None,
        performer=album.get("PERFORMER") or None,
        date=remarks.values.get("DATE"),
        genre=remarks.values.get("GENRE"),
        disc_number=remarks.number("DISCNUMBER"),
        disc_total=remarks.number("TOTALDISCS"),
        after_pause=tuple(
            item.number
            for item in tracks[1:]
            if item.pause is not None and item.pause < item.require_start()
        ),
        intro_samples=starts[0],
        gaps=gaps,
    )


def segments(
    starts: list[int],
    total_samples: int,
    labels: Iterable[dict[str, str]],
    *,
    first: int = 1,
    separate_intro: bool = False,
) -> tuple[CueSegment, ...]:
    """Partition the whole file, including sound before the first INDEX 01."""

    intro = (CueSegment(0, 0, starts[0]),) if separate_intro and starts[0] else ()
    ends = [*starts[1:], total_samples]
    return intro + tuple(
        CueSegment(
            number,
            start if intro or number != first else 0,
            end,
            said.get("TITLE") or None,
            said.get("PERFORMER") or None,
        )
        for number, (start, end, said) in enumerate(zip(starts, ends, labels, strict=True), first)
    )
