"""The chapter marks of a song, whatever file they are in: what each kind of file can hold of
them, and what a cut does to them (0.9.12).

``audio/chapters`` reads and writes them.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from itertools import pairwise
from math import floor
from typing import Final
from urllib.parse import quote

# An end this close to the next start, or to the end of the song, says nothing of its own.
_ABOUT_MS: Final = 500
# A cut falls between two samples, and a mark on a millisecond. So near they are one moment.
_SAME_MS: Final = 0.5
# The last moment that every kind of file can say, after 49 days. ID3 keeps the one behind it for
# "not said".
LAST_MS: Final = 0xFFFF_FFFE
UNREADABLE: Final = "Chapters (their times can't be read)"
CUT_UNREADABLE: Final = "Its chapter marks can't be read, so they can't move with the cut."
_MP3_FULL: Final = "The chapter pictures take up more room than an MP3 can hold."
_M4A_LATE: Final = "A chapter mark comes too late for an M4A file."
_MB: Final = 1_000_000
_ID3_TAG_LIMIT: Final = 1 << 28
_LOST: Final = re.compile(r"Chapters \((\d+)\)")
_PICTURES: Final = "Chapter pictures"
_JPEG: Final = b"\xff\xd8\xff"
_PNG: Final = b"\x89PNG\r\n\x1a\n"


class ChapterForm(StrEnum):
    ID3 = "id3"
    COMMENTS = "vorbis"
    MP4 = "mp4"


@dataclass(frozen=True, slots=True)
class ChapterPicture:
    data: bytes = field(repr=False)
    mime: str = "image/jpeg"
    # What ID3 says besides: the number of its kind, and a description.
    kind: int = 0
    text: str = ""


@dataclass(frozen=True, slots=True)
class Chapter:
    start_ms: int
    title: str = ""
    url: str = ""
    # ID3 says where each chapter ends, and MP4 where the last one does. Elsewhere the next one,
    # or the end of the song, ends it.
    end_ms: int | None = None
    pictures: tuple[ChapterPicture, ...] = ()

    def __post_init__(self) -> None:
        """``ValueError``: no song has such a moment. An end that is not after the start says
        nothing, wherever it comes from."""

        if not 0 <= self.start_ms <= LAST_MS:
            raise ValueError("A chapter has no readable time.")
        if self.end_ms is not None and not self.start_ms < self.end_ms <= LAST_MS:
            object.__setattr__(self, "end_ms", None)

    @property
    def shown(self) -> tuple[int, str, str]:
        return self.start_ms, self.title, self.url


@dataclass(frozen=True, slots=True)
class ChapterPreview:
    """Only counts and words travel with the plan. The pictures stay with the reader."""

    picture_bytes: int = 0
    source_picture_bytes: int = 0
    note: str | None = None
    reason: str | None = None


NO_CHAPTERS: Final = ChapterPreview()


def mp4_picture_bytes(chapters: Sequence[Chapter]) -> int:
    """The picture track can point many times at the same bytes."""

    return sum(map(len, {it.pictures[0].data for it in chapters if it.pictures}))


def mp4_track_times(start_ms: int, length_ms: int, scale: int) -> tuple[int, int]:
    """The edit list rounds the delay and the time shown separately, in movie ticks."""

    return round(start_ms * scale / 1000), round(length_ms * scale / 1000)


def preview_chapters(
    chapters: Sequence[Chapter],
    form: ChapterForm | None,
    *,
    rate: int,
    length_ms: int,
    from_mp3: bool,
    source_picture_bytes: int,
) -> ChapterPreview:
    """What the writer will store after format mapping and any cut."""

    if not chapters and not source_picture_bytes:
        return NO_CHAPTERS
    if not chapters or form is ChapterForm.COMMENTS or form is None:
        return ChapterPreview(source_picture_bytes=source_picture_bytes)
    if form is ChapterForm.MP4:
        # The track header holds the delay plus duration in one unsigned 32-bit field.
        # The picture track can start later than the text track.
        last = chapters[-1]
        end = last.end_ms if last.end_ms is not None and last.end_ms < length_ms else length_ms
        end = max(end, last.start_ms)
        first_picture = next((it.start_ms for it in chapters if it.pictures), None)
        for start in (chapters[0].start_ms, first_picture):
            if start is not None and sum(mp4_track_times(start, end - start, rate)) > 0xFFFF_FFFF:
                return ChapterPreview(reason=_M4A_LATE)
        return ChapterPreview(mp4_picture_bytes(chapters), source_picture_bytes)

    # ID3 stores each picture inside its chapter frame. Its tag size has four 7-bit digits.
    size = frames = 0
    for chapter in chapters:
        # Each CHAP needs at least the header, a terminator and four 32-bit fields.
        frames += 10 + 1 + 16
        for picture in chapter.pictures:
            size += len(picture.data)
            # APIC header, encoding, type, MIME type and two string terminators.
            frames += 10 + 4 + len(picture.mime)
    if size and size + frames >= _ID3_TAG_LIMIT:
        return ChapterPreview(reason=_MP3_FULL)
    note = None
    if not from_mp3 and size >= 5 * _MB:
        repeated = size - sum(map(len, {pic.data for it in chapters for pic in it.pictures}))
        if repeated >= 5 * _MB:
            note = (
                f"The chapter pictures make the new file about {round(repeated / _MB)} MB larger, "
                "because an MP3 keeps a copy for each chapter."
            )
    return ChapterPreview(size, source_picture_bytes, note)


def picture_type(data: bytes) -> str | None:
    """What a picture is by its first bytes: the two kinds that an MP4 file holds."""

    if data.startswith(_JPEG):
        return "image/jpeg"
    return "image/png" if data.startswith(_PNG) else None


def as_held(
    chapters: Sequence[Chapter], form: ChapterForm, length_ms: int | None = None
) -> tuple[tuple[Chapter, ...], tuple[str, ...]]:
    """The chapters as a file of this form holds them, and the names of what stays behind.
    ``length_ms``: how long the song is. An end there is the end of the song, which every format
    has a little elsewhere: an MP3 counts the silence that its last packet is filled up with."""

    if not chapters:
        return (), ()
    if form is ChapterForm.ID3:
        return tuple(replace(it, url=_plain_link(it.url)) for it in chapters), ()
    left = []
    ends = [
        (chapter.end_ms, following.start_ms)
        for chapter, following in pairwise(chapters)
        if chapter.end_ms is not None
    ]
    last = chapters[-1].end_ms
    if form is ChapterForm.COMMENTS and last is not None and length_ms is not None:
        ends.append((last, length_ms))
    if any(abs(end - following) > _ABOUT_MS for end, following in ends):
        left.append("Where a chapter ends")
    pictures = [chapter.pictures for chapter in chapters]
    if form is ChapterForm.COMMENTS:
        left += [_PICTURES] * any(pictures)
        return tuple(replace(it, end_ms=None, pictures=()) for it in chapters), tuple(left)
    left += ["Chapter links"] * any(chapter.url for chapter in chapters)
    shown, names = _one_each(pictures)
    kept = [
        replace(chapter, url="", end_ms=None, pictures=picture)
        for chapter, picture in zip(chapters, shown, strict=True)
    ]
    if last is not None and (length_ms is None or last < length_ms - _ABOUT_MS):
        kept[-1] = replace(kept[-1], end_ms=last)
    return tuple(kept), (*left, *names)


def _plain_link(url: str) -> str:
    """ID3 holds links in Latin letters only. The same link says others with their numbers."""

    try:
        url.encode("latin-1")
    except UnicodeEncodeError:
        return "".join(it if it.isascii() else quote(it) for it in url)
    return url


def _one_each(
    pictures: Sequence[tuple[ChapterPicture, ...]],
) -> tuple[list[tuple[ChapterPicture, ...]], tuple[str, ...]]:
    """MP4 shows one JPEG or PNG at a time, and each until the next one comes. So a chapter
    without a picture after one with a picture can't be told. FFmpeg reads one kind in a file."""

    shown: list[tuple[ChapterPicture, ...]] = []
    for all_of_one in pictures:
        found = [(it, kind) for it in all_of_one if (kind := picture_type(it.data)) is not None]
        shown.append(tuple(ChapterPicture(it.data, kind) for it, kind in found[:1]))
    # From the first picture on there has to be one for each chapter, and all of one kind.
    first = next((at for at, one in enumerate(shown) if one), len(shown))
    if not all(shown[first:]) or len({it.mime for one in shown for it in one}) > 1:
        return [() for _ in pictures], (_PICTURES,)
    names = []
    if any(len(before) > len(after) for before, after in zip(pictures, shown, strict=True)):
        names.append("Some chapter pictures")
    if any(it.text for all_of_one in pictures for it in all_of_one):
        names.append("Descriptions of chapter pictures")
    return shown, tuple(names)


def same_marks(found: Sequence[Chapter], wanted: Sequence[Chapter]) -> bool:
    """Whether a file that was read back holds what was planned for it (``as_held``)."""

    return len(found) == len(wanted) and all(
        there.shown == plan.shown
        and there.pictures == plan.pictures
        and plan.end_ms in {None, there.end_ms}
        for there, plan in zip(found, wanted, strict=True)
    )


# -- a cut -----------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MovedChapters:
    """The marks after a cut. ``places``: which mark of the original each one was."""

    chapters: tuple[Chapter, ...] = ()
    places: tuple[int, ...] = ()
    # How many begin or end at the cut now, and how many lie in what was cut away.
    shortened: int = 0
    gone: int = 0


def after_cut(
    chapters: Sequence[Chapter], *, from_ms: float, to_ms: float, length_ms: float
) -> MovedChapters:
    """The marks of a song of which only the part between two moments stays. The first chapter
    begins with the song and the last one ends with it, so those two say nothing about the cut."""

    kept, places = [], []
    shortened = 0
    for place, chapter in enumerate(chapters):
        following = chapters[place + 1].start_ms if place + 1 < len(chapters) else length_ms
        end = float(chapter.end_ms if chapter.end_ms is not None else following)
        begins_later = chapter.start_ms < from_ms - _SAME_MS
        if (begins_later and end <= from_ms + _SAME_MS) or (
            to_ms < length_ms and chapter.start_ms >= to_ms - _SAME_MS
        ):
            continue
        ends_earlier = to_ms < length_ms and end > to_ms + _SAME_MS
        shortened += (begins_later and chapter.start_ms > 0) or (
            ends_earlier and end < length_ms - _ABOUT_MS
        )
        start_ms = max(0, round(chapter.start_ms - from_ms))
        end_ms = chapter.end_ms
        if end_ms is not None:
            end_ms = floor(to_ms - from_ms) if ends_earlier else round(end - from_ms)
        kept.append(replace(chapter, start_ms=start_ms, end_ms=end_ms))
        places.append(place)
    return MovedChapters(tuple(kept), tuple(places), shortened, len(chapters) - len(kept))


# -- in words --------------------------------------------------------------------------------------


def not_kept(count: int) -> str:
    """The name, among the tags that stay behind, of chapters that a format can't hold."""

    return f"Chapters ({count})"


def lost_count(name: str) -> int | None:
    found = _LOST.fullmatch(name)
    return None if found is None else int(found[1])


def lost_text(count: int) -> str:
    if count == 1:
        return "1 chapter mark can't be kept in this format."
    return f"The {count} chapter marks can't be kept in this format."


def cut_texts(moved: MovedChapters) -> list[str]:
    said = []
    if (n := moved.shortened) == 1:
        said.append("1 chapter mark begins or ends at the cut now.")
    elif n:
        said.append(f"{n} chapter marks begin or end at the cut now.")
    if (n := moved.gone) == 1:
        said.append("1 chapter mark lies in the part that is cut away and goes with it.")
    elif n:
        said.append(f"{n} chapter marks lie in the part that is cut away and go with it.")
    return said


__all__ = [
    "CUT_UNREADABLE",
    "UNREADABLE",
    "Chapter",
    "ChapterForm",
    "ChapterPicture",
    "MovedChapters",
    "after_cut",
    "as_held",
    "cut_texts",
    "lost_count",
    "lost_text",
    "not_kept",
    "picture_type",
    "same_marks",
]
