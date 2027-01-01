"""The chapters of a song file, read and written in the ways that players know.

* MP3: ID3 ``CHAP`` frames in the order of a ``CTOC`` frame.
* FLAC, Ogg Vorbis, Opus: ``CHAPTER001=00:00:00.000`` with ``CHAPTER001NAME`` and ``…URL``.
* MP4: the ``chpl`` box, which holds up to 255 names. Mutagen reads it but cannot write it. The
  chapter track that iTunes makes is not read: :func:`chapter_track` says that there is one.
* WAV and AIFF hold none.
"""

from __future__ import annotations

import re
import struct
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, BinaryIO, Final, cast

from mutagen._file import File as MutagenFile
from mutagen._util import resize_bytes
from mutagen.id3 import ID3
from mutagen.id3._frames import CHAP, CTOC, TIT2, WXXX
from mutagen.mp4 import MP4
from mutagen.mp4._atom import Atoms

VORBIS_CHAPTER: Final = re.compile(r"CHAPTER(\d{2,4})(NAME|URL)?", re.ASCII)
MP4_MOST: Final = 255
_TIME: Final = re.compile(r"(\d{1,4}):([0-5]?\d):([0-5]?\d)(?:[.,](\d{1,9}))?", re.ASCII)
_TOP_LEVEL_IN_ORDER: Final = 3
_NO_OFFSET: Final = 0xFFFF_FFFF
_CONTAINERS: Final = frozenset({b"trak", b"mdia", b"minf", b"stbl"})


@dataclass(frozen=True, slots=True)
class Chapter:
    start_ms: int
    title: str = ""
    url: str = ""
    # Only ID3 says where a chapter ends. Elsewhere the next one ends it.
    end_ms: int | None = None

    @property
    def shown(self) -> tuple[int, str, str]:
        """What every format keeps."""

        return self.start_ms, self.title, self.url


def of_tags(tags: Any) -> tuple[Chapter, ...]:
    """The chapters in ID3 tags or in Vorbis comments, by their start. ``ValueError``: they can't
    be read."""

    if isinstance(tags, ID3):
        found = [
            Chapter(
                int(frame.start_time),
                _sub_text(frame, "TIT2"),
                _sub_link(frame),
                int(frame.end_time) if frame.end_time > frame.start_time else None,
            )
            for frame in cast(Any, tags).getall("CHAP")
        ]
    else:
        found = _of_comments(tags)
    return tuple(sorted(found, key=lambda chapter: chapter.start_ms))


def _of_comments(tags: Any) -> list[Chapter]:
    parts: dict[int, dict[str, str]] = {}
    for key, value in tags.items():
        if (match := VORBIS_CHAPTER.fullmatch(str(key).upper())) is None:
            continue
        text = str(value[0] if isinstance(value, list) and value else value)
        parts.setdefault(int(match[1]), {})[match[2] or "at"] = text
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
    """The chapters of a file (none: it has none, or its format holds none)."""

    media = MutagenFile(path)
    if isinstance(media, MP4):
        return of_mp4(media)
    tags = getattr(media, "tags", None)
    return () if tags is None else of_tags(tags)


def of_mp4(media: MP4) -> tuple[Chapter, ...]:
    return tuple(
        Chapter(round(chapter.start * 1000), chapter.title) for chapter in media.chapters or ()
    )


def for_mp4(chapters: Sequence[Chapter]) -> tuple[tuple[Chapter, ...], tuple[str, ...]]:
    """The chapters as an MP4 file can hold them, and what gets lost on the way."""

    if len(chapters) > MP4_MOST:
        return (), (f"Chapters ({len(chapters)}, an MP4 file holds {MP4_MOST})",)
    kept, left = [], []
    for chapter in chapters:
        name = chapter.title.encode()[:MP4_MOST].decode(errors="ignore")
        if name != chapter.title:
            left.append("The end of a long chapter name")
        if chapter.url:
            left.append("Chapter links")
        kept.append(replace(chapter, title=name, url=""))
    return tuple(kept), tuple(dict.fromkeys(left))


def write_chapters(path: Path, chapters: Sequence[Chapter]) -> None:
    """Put exactly these chapters into a file that BeatNeat made, and read them back."""

    media = MutagenFile(path)
    if isinstance(media, MP4):
        write_mp4(path, chapters)
    else:
        if media is None:
            raise ValueError("This file can hold no chapters.")
        if media.tags is None:
            media.add_tags()
        put_in_tags(media.tags, chapters, length_ms=round(media.info.length * 1000))
        media.save()
    if [it.shown for it in read_chapters(path)] != [it.shown for it in chapters]:
        raise ValueError("The chapters did not read back as planned.")


def put_in_tags(tags: Any, chapters: Sequence[Chapter], *, length_ms: int) -> None:
    """Replace the chapters in ID3 tags or in Vorbis comments. The caller saves them."""

    if isinstance(tags, ID3):
        frames = cast(Any, tags)
        frames.delall("CHAP")
        frames.delall("CTOC")
        starts = [*(chapter.start_ms for chapter in chapters[1:]), length_ms]
        names = [f"chp{number}" for number in range(len(chapters))]
        for name, chapter, following in zip(names, chapters, starts, strict=False):
            sub: list[Any] = []
            if chapter.title:
                sub.append(cast(Any, TIT2)(encoding=3, text=[chapter.title]))
            if chapter.url:
                sub.append(cast(Any, WXXX)(encoding=3, desc="chapter url", url=chapter.url))
            frames.add(
                cast(Any, CHAP)(
                    element_id=name,
                    start_time=chapter.start_ms,
                    end_time=chapter.end_ms or max(following, chapter.start_ms),
                    start_offset=_NO_OFFSET,
                    end_offset=_NO_OFFSET,
                    sub_frames=sub,
                )
            )
        if chapters:
            frames.add(
                cast(Any, CTOC)(
                    element_id="toc",
                    flags=_TOP_LEVEL_IN_ORDER,
                    child_element_ids=names,
                    sub_frames=[],
                )
            )
        return
    for key in [key for key in tags.keys() if VORBIS_CHAPTER.fullmatch(str(key).upper())]:  # noqa: SIM118
        del tags[key]
    for number, chapter in enumerate(chapters, start=1):
        seconds, thousandths = divmod(chapter.start_ms, 1000)
        minutes, seconds = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)
        key = f"CHAPTER{number:03}"
        tags[key] = [f"{hours:02}:{minutes:02}:{seconds:02}.{thousandths:03}"]
        if chapter.title:
            tags[f"{key}NAME"] = [chapter.title]
        if chapter.url:
            tags[f"{key}URL"] = [chapter.url]


def _sub_text(frame: Any, name: str) -> str:
    found = frame.sub_frames.get(name)
    return "" if found is None or not found.text else str(found.text[0])


def _sub_link(frame: Any) -> str:
    return next((str(it.url) for it in frame.sub_frames.getall("WXXX")), "")


def more_in_chapters(tags: Any) -> tuple[str, ...]:
    """What ID3 chapters have besides a time, a name and a link, for the list of what stays
    behind."""

    if not isinstance(tags, ID3):
        return ()
    known = {"TIT2", "WXXX"}
    frames = [it for chap in cast(Any, tags).getall("CHAP") for it in chap.sub_frames.values()]
    others = {str(frame.FrameID) for frame in frames} - known
    pictures = ("Chapter pictures",) if "APIC" in others else ()
    return (*pictures, *(("Other chapter details",) if others - {"APIC"} else ()))


# -- MP4 -------------------------------------------------------------------------------------------


def chapter_track(path: Path) -> bool:
    """Whether an MP4 file has a chapter track, which BeatNeat doesn't read."""

    with path.open("rb") as stream:
        try:
            moov = Atoms(stream)[b"moov"]
        except KeyError:
            return False
        stream.seek(moov._dataoffset)
        return b"tref" in (data := stream.read(moov.datalength)) and any(
            data[at + 12 : at + 16] == b"chap" for at in _at(data, b"tref", back=4)
        )


def _at(data: bytes, name: bytes, *, back: int) -> Iterable[int]:
    at = data.find(name)
    while at >= 0:
        yield at - back
        at = data.find(name, at + 4)


def write_mp4(path: Path, chapters: Sequence[Chapter]) -> None:
    """Replace ``moov.udta.chpl`` and move what the file says of its audio's place with it."""

    if len(chapters) > MP4_MOST or any(len(it.title.encode()) > MP4_MOST for it in chapters):
        raise ValueError("An MP4 file can't hold these chapters.")
    body = b"\x01\x00\x00\x00\x00\x00\x00\x00" + bytes([len(chapters)])
    for chapter in chapters:
        title = chapter.title.encode()
        body += struct.pack(">QB", chapter.start_ms * 10_000, len(title)) + title
    with path.open("rb+") as stream:
        atoms = Atoms(stream)
        try:
            moov = atoms[b"moov"]
        except KeyError as exc:
            raise ValueError("The MP4 file has no table of its audio.") from exc
        if any(atom.name == b"moof" for atom in atoms.atoms):
            raise ValueError("Chapters can't be added to an MP4 file made of fragments.")
        stream.seek(moov.offset)
        before = stream.read(moov.length)
        header = moov._dataoffset - moov.offset
        after = _with_chapters(before[header:], _box(b"chpl", body) if chapters else b"")
        moved = len(after) + 8 - moov.length
        if moved:
            after = _shifted(after, moov.offset, moved)
        resize_bytes(cast(BinaryIO, stream), moov.length, len(after) + 8, moov.offset)
        stream.seek(moov.offset)
        stream.write(_box(b"moov", after))


def _box(name: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body) + 8) + name + body


def _boxes(data: bytes) -> list[tuple[bytes, bytes]]:
    """The boxes in ``data``, each with its name and its content."""

    found, at = [], 0
    while at < len(data):
        if len(data) - at < 8:
            if any(data[at:]):
                raise ValueError("The MP4 file's table of contents is damaged.")
            break  # some writers end a user data box with four zero bytes
        size, name = struct.unpack_from(">I4s", data, at)
        header = 8
        if size == 1:
            (size,) = struct.unpack_from(">Q", data, at + 8)
            header = 16
        if size == 0:
            size = len(data) - at
        if size < header or at + size > len(data):
            raise ValueError("The MP4 file's table of contents is damaged.")
        found.append((name, data[at + header : at + size]))
        at += size
    return found


def _with_chapters(moov: bytes, chpl: bytes) -> bytes:
    boxes = _boxes(moov)
    users = [body for name, body in boxes if name == b"udta"]
    if len(users) > 1:
        raise ValueError("The MP4 file's table of contents is damaged.")
    inner = b"".join(
        _box(name, body) for name, body in _boxes(users[0] if users else b"") if name != b"chpl"
    )
    udta = chpl + inner
    if not users:
        boxes.append((b"udta", b""))
    return b"".join(
        (_box(name, udta) if udta else b"") if name == b"udta" else _box(name, body)
        for name, body in boxes
    )


def _shifted(moov: bytes, offset: int, moved: int) -> bytes:
    """The same boxes with every place of audio behind the table moved by ``moved``."""

    formats: Mapping[bytes, str] = {b"stco": "I", b"co64": "Q"}

    def shift(name: bytes, body: bytes) -> bytes:
        if name in _CONTAINERS:
            return b"".join(_box(inner, shift(inner, data)) for inner, data in _boxes(body))
        if (kind := formats.get(name)) is None:
            return body
        (count,) = struct.unpack_from(">I", body, 4)
        places = struct.unpack_from(f">{count}{kind}", body, 8)
        moves = [place + moved if place > offset else place for place in places]
        if kind == "I" and any(place > 0xFFFF_FFFF for place in moves):
            raise ValueError("The MP4 file is too big for its table of audio places.")
        return body[:8] + struct.pack(f">{count}{kind}", *moves)

    return b"".join(_box(name, shift(name, body)) for name, body in _boxes(moov))


__all__ = [
    "MP4_MOST",
    "VORBIS_CHAPTER",
    "Chapter",
    "chapter_track",
    "for_mp4",
    "more_in_chapters",
    "of_mp4",
    "of_tags",
    "put_in_tags",
    "read_chapters",
    "write_chapters",
    "write_mp4",
]
