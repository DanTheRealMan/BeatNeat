"""The chapters of a song file, read and written in the ways that players know.

* MP3: ID3 ``CHAP`` frames in the order of a ``CTOC`` frame.
* FLAC, Ogg Vorbis, Opus: ``CHAPTER001=00:00:00.000`` with ``CHAPTER001NAME`` and ``…URL``.
* MP4: a chapter track and the ``chpl`` box (``mp4_chapters``).
* WMA: they are seen, but not read.
* WAV and AIFF hold none.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from io import BytesIO
from pathlib import Path
from typing import Any, Final, cast

from mutagen._file import File as MutagenFile
from mutagen.asf import ASF
from mutagen.id3 import ID3
from mutagen.id3._frames import APIC, CHAP, CTOC, TIT2, WXXX
from mutagen.id3._tags import ID3Header, read_frames
from mutagen.mp4 import MP4

from beatneat.audio.mp4_chapters import Mp4Chapters, read_mp4_chapters, write_mp4_chapters
from beatneat.domain.chapters import (
    Chapter,
    ChapterForm,
    ChapterPicture,
    MovedChapters,
    as_held,
    same_marks,
)

VORBIS_CHAPTER: Final = re.compile(r"CHAPTER(\d{2,4})(NAME|URL)?", re.ASCII)
_TIME: Final = re.compile(r"(\d{1,4}):([0-5]?\d):([0-5]?\d)(?:[.,](\d{1,9}))?", re.ASCII)
_TOP_LEVEL, _IN_ORDER = 2, 1
_NO_OFFSET: Final = 0xFFFF_FFFF
# A list of contents counts its entries in one byte.
_ENTRIES_MOST: Final = 255


def form_of(media: Any) -> ChapterForm:
    if isinstance(media, MP4):
        return ChapterForm.MP4
    tags = getattr(media, "tags", None)
    return ChapterForm.ID3 if isinstance(tags, ID3) else ChapterForm.COMMENTS


def of_tags(tags: Any) -> tuple[Chapter, ...]:
    """The chapters in ID3 tags or in Vorbis comments, by their start. ``ValueError``: they can't
    be read."""

    if isinstance(tags, ID3):
        return tuple(_of_frame(frame) for frame in _frames(tags))
    return tuple(sorted(_of_comments(tags), key=lambda chapter: chapter.start_ms))


def _frames(tags: Any) -> list[Any]:
    """The chapters by their start. Those that begin together keep the order of the contents."""

    lists = {it.element_id: list(it.child_element_ids) for it in tags.getall("CTOC")}
    inside = {name for children in lists.values() for name in children}
    places: dict[str, int] = {}
    names = [name for name in reversed(lists) if name not in inside]
    while names:
        if (name := names.pop()) not in places:
            places[name] = len(places)
            names += reversed(lists.get(name, []))

    def place(frame: Any) -> tuple[int, int, str]:
        name = str(frame.element_id)
        return int(frame.start_time), places.get(name, len(places)), name

    return sorted(tags.getall("CHAP"), key=place)


def _of_frame(frame: Any) -> Chapter:
    return Chapter(
        int(frame.start_time),
        _sub_text(frame, "TIT2"),
        _sub_link(frame),
        int(frame.end_time),
        tuple(
            ChapterPicture(bytes(it.data), str(it.mime), int(it.type), str(it.desc))
            for it in frame.sub_frames.getall("APIC")
        ),
    )


def _of_comments(tags: Any) -> list[Chapter]:
    parts: dict[int, dict[str, str]] = {}
    # Comments are a list of pairs, and asking them for one name reads all of them.
    pairs: Iterable[tuple[Any, Any]] = tags if isinstance(tags, list) else tags.items()
    for key, value in pairs:
        if (match := VORBIS_CHAPTER.fullmatch(str(key).upper())) is None:
            continue
        text = str(value[0] if isinstance(value, list) and value else value)
        part, kind = parts.setdefault(int(match[1]), {}), match[2] or "at"
        if part.setdefault(kind, text) != text and kind == "at":
            raise ValueError("Two chapters have the same number.")
    found = []
    for number in sorted(parts):
        part = parts[number]
        time = _TIME.fullmatch(part.get("at", "").strip())
        if time is None:
            raise ValueError("A chapter has no readable time.")
        hours, minutes, seconds = int(time[1]), int(time[2]), int(time[3])
        thousandths = round(int(time[4]) / 10 ** (len(time[4]) - 3)) if time[4] else 0
        start = ((hours * 60 + minutes) * 60 + seconds) * 1000 + thousandths
        found.append(Chapter(start, part.get("NAME", ""), part.get("URL", "")))
    return found


def read_chapters(path: Path) -> tuple[Chapter, ...]:
    """The chapters of a file (none: it has none, or its format holds none). ``ValueError``: they
    can't be read, or not all of them."""

    media = MutagenFile(path)
    return chapters_in(path, media, getattr(media, "tags", None)).chapters


def chapters_in(path: Path, media: Any, tags: Any) -> Mp4Chapters:
    """:func:`read_chapters` for a file that is open, and what its chapters have besides."""

    if isinstance(media, MP4):
        return read_mp4_chapters(path)
    if isinstance(media, ASF):
        from beatneat.audio.asf_media import has_marks

        if has_marks(path):
            raise ValueError("The chapters of a WMA file can't be read.")
    if tags is None:
        return Mp4Chapters()
    if lose_frames(path, tags):
        raise ValueError("Several chapters have the same name.")
    return Mp4Chapters(of_tags(tags), more_in_chapters(tags))


def lose_frames(path: Path, tags: Any = None) -> bool:
    """Whether the file has more ``CHAP`` frames than Mutagen reads and writes. Each has a name of
    its own; of several with one name only the last one stays, and damaged ones are dropped."""

    tags = getattr(MutagenFile(path), "tags", None) if tags is None else tags
    if not isinstance(tags, ID3):
        return False
    from beatneat.audio.tag_preservation import _raw_id3_frame_ids_in

    raw = _tag_bytes(path)
    read = len(cast(Any, tags).getall("CHAP"))
    if raw.count(b"CHAP") <= read:
        return False
    stream = BytesIO(raw)
    header = cast(Any, ID3Header)(stream)
    frames, others, _rest = cast(Any, read_frames)(header, stream.read(), header.known_frames)
    there = sum(it.FrameID == "CHAP" for it in frames) + sum(it[:4] == b"CHAP" for it in others)
    walked = _raw_id3_frame_ids_in(BytesIO(raw)).count("CHAP")
    return there > read or walked > read


def _tag_bytes(path: Path) -> bytes:
    """The ID3 tag of a file as it is stored. Nothing: it can't be looked at so."""

    from beatneat.audio.formats import media_backend, media_format_for_path
    from beatneat.audio.id3_writer import ID3WriteError, read_id3v2_tag_bytes

    try:
        kind = media_format_for_path(path)
        own = kind is None or kind.backend_module is None
        inside = None if own else media_backend(cast(Any, kind)).read_embedded_id3_tag
        return (read_id3v2_tag_bytes(path) if inside is None else inside(path)) or b""
    except (ID3WriteError, ValueError):
        return b""


def write_chapters(path: Path, chapters: Sequence[Chapter]) -> None:
    """Put exactly these chapters into a file that BeatNeat made, and read them back."""

    media = MutagenFile(path)
    if isinstance(media, MP4):
        chapters = write_mp4_chapters(path, chapters)
    else:
        if media is None:
            raise ValueError("This file can hold no chapters.")
        if media.tags is None:
            media.add_tags()
        put_in_tags(media.tags, chapters, length_ms=round(media.info.length * 1000))
        media.save()
    require_chapters(path, chapters)


def require_chapters(path: Path, chapters: Sequence[Chapter]) -> None:
    """Read a finished file: it holds these chapters and no others."""

    if not same_marks(read_chapters(path), chapters):
        raise ValueError("The chapters did not read back as planned.")


def carry_chapters(
    source: Path, stage: Path, cut: Callable[[Sequence[Chapter]], MovedChapters] | None = None
) -> MovedChapters:
    """The last step for a new file of the same format that has every tag of its song: the marks
    that aren't tags, or that a cut moves. They are read back.

    ID3 frames stay as they are but for their times, so nothing that they hold besides gets lost.
    ``cut``: what it does to the marks. Without one, marks that can't be read stay as they are."""

    media = cast(Any, MutagenFile(stage))
    form = form_of(media)
    try:
        found = read_chapters(source)
    except ValueError:
        if cut is not None:
            raise
        return MovedChapters()
    if not found:
        return MovedChapters()
    if form is ChapterForm.COMMENTS and cut is None:
        require_chapters(stage, found)
        return MovedChapters(found, tuple(range(len(found))))
    held, _left = as_held(found, form, round(media.info.length * 1000) if cut is None else None)
    moved = MovedChapters(held, tuple(range(len(held)))) if cut is None else cut(held)
    if form is ChapterForm.ID3:
        move_frames(media.tags, moved)
        media.save()
        require_chapters(stage, moved.chapters)
    else:
        write_chapters(stage, moved.chapters)
    return moved


def move_frames(tags: Any, moved: MovedChapters) -> None:
    """Give the ``CHAP`` frames of ID3 tags new times. Whatever else they hold stays."""

    new = dict(zip(moved.places, moved.chapters, strict=True))
    gone = set()
    for place, frame in enumerate(_frames(tags)):
        chapter = new.get(place)
        if chapter is None:
            gone.add(frame.element_id)
            del tags[frame.HashKey]
            continue
        frame.start_time = chapter.start_ms
        frame.end_time = chapter.start_ms if chapter.end_ms is None else chapter.end_ms
        # They count bytes of the old sound.
        frame.start_offset = frame.end_offset = _NO_OFFSET
    while gone:
        empty = set()
        for toc in tags.getall("CTOC"):
            children = [name for name in toc.child_element_ids if name not in gone]
            if toc.child_element_ids and not children:
                empty.add(toc.element_id)
                del tags[toc.HashKey]
            toc.child_element_ids = children
        gone = empty


def put_in_tags(tags: Any, chapters: Sequence[Chapter], *, length_ms: int) -> None:
    """Replace the chapters in ID3 tags or in Vorbis comments. The caller saves them."""

    if isinstance(tags, ID3):
        _put_frames(cast(Any, tags), chapters, length_ms)
        return
    new: list[tuple[str, str]] = []
    for number, chapter in enumerate(chapters, start=1):
        seconds, thousandths = divmod(chapter.start_ms, 1000)
        minutes, seconds = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)
        key = f"CHAPTER{number:03}"
        new.append((key, f"{hours:02}:{minutes:02}:{seconds:02}.{thousandths:03}"))
        if chapter.title:
            new.append((f"{key}NAME", chapter.title))
        if chapter.url:
            new.append((f"{key}URL", chapter.url))
    if isinstance(tags, list):  # all at once: one by one, each looks through all the others
        kept = [it for it in tags if not VORBIS_CHAPTER.fullmatch(str(it[0]).upper())]
        tags[:] = [*kept, *new]
        return
    for key in [key for key in tags if VORBIS_CHAPTER.fullmatch(str(key).upper())]:
        del tags[key]
    tags.update({key: [text] for key, text in new})


def _put_frames(tags: Any, chapters: Sequence[Chapter], length_ms: int) -> None:
    tags.delall("CHAP")
    tags.delall("CTOC")
    starts = [*(chapter.start_ms for chapter in chapters[1:]), length_ms]
    names = [f"chp{number}" for number in range(len(chapters))]
    for name, chapter, following in zip(names, chapters, starts, strict=False):
        sub: list[Any] = []
        if chapter.title:
            sub.append(cast(Any, TIT2)(encoding=3, text=[chapter.title]))
        if chapter.url:
            sub.append(cast(Any, WXXX)(encoding=3, desc="chapter url", url=chapter.url))
        sub += [
            cast(Any, APIC)(encoding=3, mime=it.mime, type=it.kind, desc=it.text, data=it.data)
            for it in chapter.pictures
        ]
        tags.add(
            cast(Any, CHAP)(
                element_id=name,
                start_time=chapter.start_ms,
                end_time=chapter.end_ms or max(following, chapter.start_ms),
                start_offset=_NO_OFFSET,
                end_offset=_NO_OFFSET,
                sub_frames=sub,
            )
        )
    if len(names) > _ENTRIES_MOST:
        parts = [names[at : at + _ENTRIES_MOST] for at in range(0, len(names), _ENTRIES_MOST)]
        names = [f"toc{number}" for number in range(1, len(parts) + 1)]
        for name, children in zip(names, parts, strict=True):
            _put_contents(tags, name, _IN_ORDER, children)
    if names:
        _put_contents(tags, "toc", _TOP_LEVEL | _IN_ORDER, names)


def _put_contents(tags: Any, name: str, flags: int, children: list[str]) -> None:
    tags.add(
        cast(Any, CTOC)(element_id=name, flags=flags, child_element_ids=children, sub_frames=[])
    )


def _sub_text(frame: Any, name: str) -> str:
    found = frame.sub_frames.get(name)
    return "" if found is None or not found.text else str(found.text[0])


def _sub_link(frame: Any) -> str:
    return next((str(it.url) for it in frame.sub_frames.getall("WXXX")), "")


def more_in_chapters(tags: Any) -> tuple[str, ...]:
    """What ID3 chapters have besides a time, a name, a link and pictures, for the list of what
    stays behind: also the names of parts, which only their contents hold."""

    if not isinstance(tags, ID3):
        return ()
    known = {"TIT2", "WXXX", "APIC"}
    frames, contents = (cast(Any, tags).getall(name) for name in ("CHAP", "CTOC"))
    others = {str(it.FrameID) for frame in frames for it in frame.sub_frames.values()} - known
    links = any(len(frame.sub_frames.getall("WXXX")) > 1 for frame in frames)
    # A list that is too long for one frame has several, and that alone says nothing.
    parts = len(contents) > 1 and len(frames) <= _ENTRIES_MOST
    said = any(len(it.sub_frames) for it in contents)
    return ("Other chapter details",) if others or links or parts or said else ()


__all__ = [
    "VORBIS_CHAPTER",
    "Chapter",
    "carry_chapters",
    "chapters_in",
    "lose_frames",
    "more_in_chapters",
    "move_frames",
    "of_tags",
    "put_in_tags",
    "read_chapters",
    "require_chapters",
    "write_chapters",
]
