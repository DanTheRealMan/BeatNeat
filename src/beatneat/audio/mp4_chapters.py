"""The chapters of an MP4 file, read and written (0.9.12).

An MP4 file can say its chapters in two ways, and players know one or the other:

* a **chapter track**, which the audio track names in its ``tref``: one text for each chapter, and a
  second track with their pictures. Apple's programs read only this one;
* the ``chpl`` box in ``moov.udta``: up to 255 chapters with names of up to 255 bytes.

BeatNeat reads the track, and the box when there is no track or when the track can't be read. A box
that is full may not hold them all, so it doesn't stand in for a track. BeatNeat writes both. The
sound itself is never touched: the new samples go into a box of their own at the end of the file,
and the tables that say where the sound lies move with the box that holds them. That box begins
with a mark, so that the checksum over the sound (``mp4_writer.mp4_media_payload_digest``) can
leave it out.
"""

from __future__ import annotations

import os
import struct
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from io import BytesIO
from itertools import accumulate, pairwise
from pathlib import Path
from typing import Any, BinaryIO, Final, cast

from mutagen._util import resize_bytes
from mutagen.mp4._atom import AtomError, Atoms
from PIL import Image

from beatneat.domain.chapters import Chapter, ChapterPicture, mp4_track_times

type Box = tuple[bytes, bytes]

_BOX_MOST: Final = 255
_TEXT_MOST: Final = 0xFFFF
_CHAPTERS_MOST: Final = 50_000
_PICTURE_BYTES_MOST: Final = 256 * 1024 * 1024
_32_BITS: Final = 0xFFFF_FFFF
_CONTAINERS: Final = frozenset({b"trak", b"mdia", b"minf", b"stbl"})
_TEXTS: Final = frozenset({b"text", b"sbtl"})
_PICTURES: Final[Mapping[bytes, str]] = {b"jpeg": "image/jpeg", b"png ": "image/png"}
_DAMAGED: Final = "The MP4 file's table of contents is damaged."
_UNREAD: Final = "The chapter track of the MP4 file can't be read."
_WRONG: Final = (struct.error, IndexError, OverflowError, MemoryError)
_OTHER: Final = "Other chapter details"
# A picture may begin a little after its chapter: the two tracks can count in other units.
_ABOUT_MS: Final = 10
_MATRIX: Final = struct.pack(">9I", 0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)
_UTF8: Final = struct.pack(">I4sI", 12, b"encd", 0x100)
_MILLISECONDS: Final = 1000
# How the box with BeatNeat's chapter samples begins. No sound ever lies in it.
CHAPTER_BOX_MARK: Final = b"BeatNeat chapter samples\0"


@dataclass(frozen=True, slots=True)
class Mp4Chapters:
    chapters: tuple[Chapter, ...] = ()
    # What the file has besides, for the list of what stays behind.
    more: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _Sample:
    start_ms: int
    end_ms: int
    data: bytes
    kind: bytes


def read_mp4_chapters(path: Path) -> Mp4Chapters:
    """``ValueError``: the file has chapters that can't be read."""

    with path.open("rb") as stream:
        try:
            moov = Atoms(stream)[b"moov"]
        except KeyError:
            return Mp4Chapters()
        except AtomError as error:
            raise ValueError(_DAMAGED) from error
        try:
            boxes = _boxes(_table(stream, moov))
            listed = _of_box(boxes)
            try:
                found = _of_tracks(stream, boxes)
            except (ValueError, *_WRONG):
                if not 0 < len(listed) < _BOX_MOST:
                    raise
                found = Mp4Chapters(more=(_OTHER,))
        except _WRONG as error:
            raise ValueError(_DAMAGED) from error
    return found if found.chapters else replace(found, chapters=listed)


def write_mp4_chapters(path: Path, chapters: Sequence[Chapter]) -> tuple[Chapter, ...]:
    """Give a file that BeatNeat made exactly these chapters. The answer is how the file says
    them: an end that lies at the end of the sound or behind it is no end of its own."""

    try:
        return _written(path, chapters)
    except _WRONG as error:
        raise ValueError("An MP4 file can't hold these chapters.") from error


def _written(path: Path, chapters: Sequence[Chapter]) -> tuple[Chapter, ...]:
    if len(chapters) > _CHAPTERS_MOST or any(
        len(it.title.encode()) > _TEXT_MOST or it.start_ms < 0 for it in chapters
    ):
        raise ValueError("An MP4 file can't hold these chapters.")
    with path.open("rb+") as stream:
        atoms = Atoms(stream)
        try:
            moov = atoms[b"moov"]
        except KeyError as error:
            raise ValueError("The MP4 file has no table of its audio.") from error
        if any(atom.name == b"moof" for atom in atoms.atoms):
            raise ValueError("Chapters can't be added to an MP4 file made of fragments.")
        boxes = _boxes(_table(stream, moov))
        plain = _without_tracks(boxes)
        if chapters:
            chapters = _within(chapters, _sound_ms(plain))
        end = path.stat().st_size
        last = atoms.atoms[-1]
        if len(plain) < len(boxes) and last.name == b"mdat" and not _used(plain, last.offset):
            end = last.offset  # it held nothing but the old chapters
            stream.truncate(end)
        plain = _with_box(plain, _chapter_box(chapters))
        old = moov._dataoffset - moov.offset + moov.datalength
        content, samples = _with_tracks(plain, chapters, lambda sizes: [0 for _ in sizes])
        moved = len(content) + 8 - old
        first = end + moved + 8 + len(CHAPTER_BOX_MARK)
        if first + len(samples) > _32_BITS:
            raise ValueError("The MP4 file is too big for its table of audio places.")

        def places(sizes: Sequence[int]) -> list[int]:
            return list(accumulate(sizes[:-1], initial=first))

        shifted = _boxes(_shifted(plain, moov.offset, moved))
        content, samples = _with_tracks(shifted, chapters, places)
        resize_bytes(cast(BinaryIO, stream), old, len(content) + 8, moov.offset)
        stream.seek(moov.offset)
        stream.write(_box(b"moov", content))
        if samples:
            stream.seek(0, 2)
            stream.write(_box(b"mdat", CHAPTER_BOX_MARK + samples))
    return tuple(chapters)


def _table(stream: BinaryIO, moov: Any) -> bytes:
    """The content of ``moov``. A damaged file can say that it is larger than the whole disk."""

    if moov._dataoffset + moov.datalength > os.fstat(stream.fileno()).st_size:
        raise ValueError(_DAMAGED)
    stream.seek(moov._dataoffset)
    return stream.read(moov.datalength)


def _within(chapters: Sequence[Chapter], sound_ms: int) -> tuple[Chapter, ...]:
    if not chapters or (end := chapters[-1].end_ms) is None or end < sound_ms:
        return tuple(chapters)
    return (*chapters[:-1], replace(chapters[-1], end_ms=None))


# -- reading ---------------------------------------------------------------------------------------


def _of_box(moov: Sequence[Box]) -> tuple[Chapter, ...]:
    body = next((it for name, it in _inside(moov, b"udta") if name == b"chpl"), b"")
    if len(body) < 5:
        return ()
    at = 8 if body[0] else 4  # the first version has no reserved bytes
    count, at = body[at], at + 1
    found = []
    for _ in range(count):
        start, size = struct.unpack_from(">QB", body, at)
        at += 9
        if at + size > len(body):
            raise ValueError(_DAMAGED)
        found.append(Chapter(round(start / 10_000), body[at : at + size].decode(errors="replace")))
        at += size
    return tuple(sorted(found, key=lambda chapter: chapter.start_ms))


def _of_tracks(stream: BinaryIO, moov: Sequence[Box]) -> Mp4Chapters:
    tracks = [_boxes(body) for name, body in moov if name == b"trak"]
    named = _named(tracks)
    if not named:
        return Mp4Chapters()
    scale = _scale(_body(moov, b"mvhd"))
    texts: list[_Sample] | None = None
    pictures: list[_Sample] = []
    more = []
    strange = False
    for track in tracks:
        if _track_id(track) not in named:
            continue
        kind = _handler(track)
        if kind in _TEXTS and texts is None:
            texts = _samples(stream, track, scale)
        elif kind != b"vide":
            more.append(_OTHER)
            strange |= kind not in _TEXTS
        else:
            shown = _samples(stream, track, scale)
            pictures += [it for it in shown if it.kind in _PICTURES and it.data]
            if any(it.kind not in _PICTURES for it in shown):
                more.append("Some chapter pictures")
    # A file made of fragments has samples that its table doesn't name.
    pieces = any(name == b"mvex" for name, _content in moov)
    if strange if texts is None else pieces:
        raise ValueError(_UNREAD)
    chapters = tuple(
        Chapter(it.start_ms, _text(it.data), "", it.end_ms, _shown_at(it.start_ms, pictures))
        for it in sorted(texts or (), key=lambda sample: sample.start_ms)
    )
    return Mp4Chapters(chapters, tuple(dict.fromkeys(more)))


def _shown_at(start_ms: int, pictures: Sequence[_Sample]) -> tuple[ChapterPicture, ...]:
    begun = [it for it in pictures if it.start_ms <= start_ms + _ABOUT_MS]
    if not begun:
        return ()
    last = max(begun, key=lambda sample: sample.start_ms)
    return (ChapterPicture(last.data, _PICTURES[last.kind]),)


def _text(sample: bytes) -> str:
    size = int.from_bytes(sample[:2])
    text = sample[2 : 2 + size]
    if text[:2] in {b"\xfe\xff", b"\xff\xfe"}:
        return text.decode("utf-16", errors="replace")
    try:
        return text.decode()
    except UnicodeDecodeError:
        return text.decode("mac_roman")  # what QuickTime writes when it names no encoding


def _samples(stream: BinaryIO, track: Sequence[Box], movie_scale: int) -> list[_Sample]:
    """The samples of a chapter track with the times at which they show."""

    media = _inside(track, b"mdia")
    scale = _scale(_body(media, b"mdhd"))
    table = dict(_inside(_inside(media, b"minf"), b"stbl"))
    kinds = _kinds(table[b"stsd"]) if b"stsd" in table else []
    sizes = _sizes(table.get(b"stsz", b""))
    spans = _spans(table.get(b"stts", b""), len(sizes))
    where = _where(table, sizes)
    before = _delay(track, movie_scale, scale)
    # Many chapters can show the same picture, which lies in the file once.
    read = {(place, size): b"" for size, (place, _kind) in zip(sizes, where, strict=True)}
    if sum(size for _place, size in read) > _PICTURE_BYTES_MOST:
        raise ValueError(_DAMAGED)
    for place, size in read:
        stream.seek(place)
        read[place, size] = stream.read(size)
    found = []
    for size, (start, end), (place, kind) in zip(sizes, spans, where, strict=True):
        data = read[place, size]
        if len(data) != size or not 1 <= kind <= len(kinds):
            raise ValueError(_DAMAGED)
        begins, stops = (round((at + before) * 1000 / scale) for at in (start, end))
        found.append(_Sample(max(0, begins), max(0, stops), data, kinds[kind - 1]))
    return found


def _kinds(table: bytes) -> list[bytes]:
    return [name for name, _body in _boxes(table[8:])]


def _sizes(table: bytes) -> list[int]:
    if not table:
        return []
    size, count = struct.unpack_from(">II", table, 4)
    if count > _CHAPTERS_MOST:
        raise ValueError(_DAMAGED)
    return [size] * count if size else list(struct.unpack_from(f">{count}I", table, 12))


def _spans(table: bytes, count: int) -> list[tuple[int, int]]:
    spans, at = list[tuple[int, int]](), 0
    for index in range(struct.unpack_from(">I", table, 4)[0] if table else 0):
        many, ticks = struct.unpack_from(">II", table, 8 + 8 * index)
        if len(spans) + many > count:
            raise ValueError(_DAMAGED)
        for _ in range(many):
            spans.append((at, at + ticks))
            at += ticks
    if len(spans) != count:
        raise ValueError(_DAMAGED)
    return spans


def _where(table: Mapping[bytes, bytes], sizes: Sequence[int]) -> list[tuple[int, int]]:
    """Where each sample lies in the file, and the number of its description."""

    kind, name = ("Q", b"co64") if b"co64" in table else ("I", b"stco")
    places, runs = table.get(name, b""), table.get(b"stsc", b"")
    if not sizes:
        return []
    (chunks,) = struct.unpack_from(">I", places, 4)
    (count,) = struct.unpack_from(">I", runs, 4)
    if max(chunks, count) > _CHAPTERS_MOST:
        raise ValueError(_DAMAGED)
    starts = struct.unpack_from(f">{chunks}{kind}", places, 8)
    steps = [struct.unpack_from(">III", runs, 8 + 12 * index) for index in range(count)]
    if not steps or steps[0][0] != 1:
        raise ValueError(_DAMAGED)
    found, step = list[tuple[int, int]](), 0
    for chunk, start in enumerate(starts, start=1):
        while step + 1 < len(steps) and steps[step + 1][0] <= chunk:
            step += 1
        _first, many, kind_number = steps[step]
        inside = sizes[len(found) : len(found) + many]
        found += [(at, kind_number) for at in accumulate(inside[:-1], initial=start)]
    if len(found) != len(sizes):
        raise ValueError(_DAMAGED)
    return found


def _delay(track: Sequence[Box], movie_scale: int, scale: int) -> int:
    """How many units later than its samples say the track shows: an edit list can begin with
    nothing, and leave out the beginning of the track."""

    table = next((body for name, body in _inside(track, b"edts") if name == b"elst"), b"")
    if not table:
        return 0
    wide = table[0] == 1
    one = struct.Struct(">QqI" if wide else ">IiI")
    edits = [
        one.unpack_from(table, 8 + one.size * index)
        for index in range(min(struct.unpack_from(">I", table, 4)[0], _CHAPTERS_MOST))
    ]
    empty = 0
    while edits and edits[0][1] < 0:
        empty += edits.pop(0)[0]
    if len(edits) > 1:
        raise ValueError("The chapters of the MP4 file were edited in a way BeatNeat can't read.")
    left_out = edits[0][1] if edits else 0
    return round(empty * scale / movie_scale) - int(left_out)


def _named(tracks: Iterable[Sequence[Box]]) -> frozenset[int]:
    """The tracks that an audio track names as its chapters."""

    found: set[int] = set()
    for track in tracks:
        if _handler(track) == b"soun":
            for name, body in _inside(track, b"tref"):
                if name == b"chap":
                    found.update(struct.unpack(f">{len(body) // 4}I", body[: len(body) // 4 * 4]))
    return frozenset(found - {0})


def _handler(track: Sequence[Box]) -> bytes:
    return _body(_inside(track, b"mdia"), b"hdlr")[8:12]


def _track_id(track: Sequence[Box]) -> int:
    head = _body(track, b"tkhd")
    return int(struct.unpack_from(">I", head, 20 if head[0] == 1 else 12)[0])


def _scale(head: bytes) -> int:
    """The units per second of a movie or of a track."""

    scale = int(struct.unpack_from(">I", head, 20 if head[0] == 1 else 12)[0])
    if not scale:
        raise ValueError(_DAMAGED)
    return scale


def _length_of(head: bytes) -> int:
    kind, at = (">Q", 24) if head[0] == 1 else (">I", 16)
    return int(struct.unpack_from(kind, head, at)[0])


def _sound_ms(moov: Sequence[Box]) -> int:
    """The last whole millisecond of the sound. A track that ends later makes the file longer.

    FFmpeg counts the padding of the last packet to the track, or notes the movie's length in
    milliseconds, rounded up. So the smaller one counts."""

    movie = _body(moov, b"mvhd")
    scale = _scale(movie)
    whole = _length_of(movie) * _MILLISECONDS // scale
    tracks = [_boxes(body) for name, body in moov if name == b"trak"]
    track = next((it for it in tracks if _handler(it) == b"soun"), None)
    if track is None:
        raise ValueError("The MP4 file has no table of its audio.")
    media = _inside(track, b"mdia")
    units = _scale(_body(media, b"mdhd"))
    try:
        table = _body(_inside(_inside(media, b"minf"), b"stbl"), b"stts")
        runs = struct.iter_unpack(">II", table[8 : 8 + 8 * int.from_bytes(table[4:8])])
        length = sum(many * ticks for many, ticks in runs) + _delay(track, scale, units)
    except ValueError:
        return whole
    return min(whole, length * _MILLISECONDS // units) if length > 0 else whole


# -- writing ---------------------------------------------------------------------------------------


def _without_tracks(moov: Sequence[Box]) -> list[Box]:
    named = _named(_boxes(body) for name, body in moov if name == b"trak")
    if not named:
        return list(moov)
    kept = []
    for name, body in moov:
        inner = _boxes(body) if name == b"trak" else []
        if inner and _track_id(inner) in named:
            continue
        kept.append((name, _with_named(inner, ()) if inner else body))
    return kept


def _with_named(track: Sequence[Box], ids: Sequence[int]) -> bytes:
    """The audio track with these tracks as its chapters, and with no others."""

    others = b"".join(_box(*it) for it in _inside(track, b"tref") if it[0] != b"chap")
    chap = _box(b"chap", struct.pack(f">{len(ids)}I", *ids)) if ids else b""
    found = [_box(*it) for it in track if it[0] != b"tref"]
    if others or chap:
        media = next(at for at, it in enumerate(found) if it[4:8] == b"mdia")
        found.insert(media, _box(b"tref", others + chap))
    return b"".join(found)


def _used(moov: Sequence[Box], begin: int) -> bool:
    """Whether a track still has samples from ``begin`` on."""

    for name, body in moov:
        if name != b"trak":
            continue
        table = dict(_inside(_inside(_inside(_boxes(body), b"mdia"), b"minf"), b"stbl"))
        kind, places = ("Q", table[b"co64"]) if b"co64" in table else ("I", table[b"stco"])
        (count,) = struct.unpack_from(">I", places, 4)
        if any(place >= begin for place in struct.unpack_from(f">{count}{kind}", places, 8)):
            return True
    return False


def _chapter_box(chapters: Sequence[Chapter]) -> bytes:
    if not chapters:
        return b""
    first = chapters[:_BOX_MOST]
    body = b"\x01\x00\x00\x00\x00\x00\x00\x00" + bytes([len(first)])
    for chapter in first:
        title = chapter.title.encode()[:_BOX_MOST].decode(errors="ignore").encode()
        body += struct.pack(">QB", chapter.start_ms * 10_000, len(title)) + title
    return _box(b"chpl", body)


def _with_box(moov: Sequence[Box], chpl: bytes) -> list[Box]:
    users = [body for name, body in moov if name == b"udta"]
    if len(users) > 1:
        raise ValueError(_DAMAGED)
    inner = b"".join(_box(*it) for it in _boxes(users[0] if users else b"") if it[0] != b"chpl")
    found = [it for it in moov if it[0] != b"udta"]
    at = next((at for at, it in enumerate(moov) if it[0] == b"udta"), len(found))
    if chpl + inner:
        found.insert(at, (b"udta", chpl + inner))
    return found


def _with_tracks(
    moov: Sequence[Box],
    chapters: Sequence[Chapter],
    places: Callable[[Sequence[int]], list[int]],
) -> tuple[bytes, bytes]:
    """``moov`` with the chapter tracks, and their samples. ``places``: where samples of these
    sizes lie in the file."""

    if not chapters:
        return b"".join(_box(*it) for it in moov), b""
    movie = _body(moov, b"mvhd")
    scale = _scale(movie)
    tracks = [_boxes(body) for name, body in moov if name == b"trak"]
    sound = next((at for at, it in enumerate(tracks) if _handler(it) == b"soun"), None)
    if sound is None:
        raise ValueError("The MP4 file has no table of its audio.")
    new = max(_track_id(track) for track in tracks) + 1
    last = max(chapters[-1].end_ms or _sound_ms(moov), chapters[-1].start_ms)
    starts = [chapter.start_ms for chapter in chapters]
    ticks = [following - start for start, following in pairwise([*starts, last])]
    texts = [_sample_text(chapter.title) for chapter in chapters]
    pictured = [at for at, chapter in enumerate(chapters) if chapter.pictures]
    pictures = [chapters[at].pictures[0].data for at in pictured]
    # One picture for the whole book lies in the file once, however many chapters show it.
    once = list(dict.fromkeys(pictures))
    at = places([len(it) for it in (*texts, *once)])
    where = dict(zip(once, at[len(texts) :], strict=True))
    made = [_text_track(new, scale, starts[0], ticks, texts, at[: len(texts)])]
    if pictures:
        first = pictured[0]
        if pictured != list(range(first, len(chapters))):
            raise ValueError("An MP4 file can't hold these chapter pictures.")
        there = [where[it] for it in pictures]
        made.append(_picture_track(new + 1, scale, starts[first], ticks[first:], pictures, there))
    ids = range(new, new + len(made))
    head = movie[:-4] + struct.pack(">I", new + len(made))
    found, number, last_track = list[bytes](), 0, 0
    for name, body in moov:
        content = head if name == b"mvhd" else body
        if name == b"trak":
            if number == sound:
                content = _with_named(tracks[sound], ids)
            number += 1
            last_track = len(found) + 1
        found.append(_box(name, content))
    found[last_track:last_track] = made
    return b"".join(found), b"".join((*texts, *once))


def _sample_text(title: str) -> bytes:
    text = title.encode()
    return struct.pack(">H", len(text)) + text + _UTF8


def _text_track(
    number: int,
    movie_scale: int,
    start_ms: int,
    ticks: Sequence[int],
    samples: Sequence[bytes],
    places: Sequence[int],
) -> bytes:
    # What QuickTime wants to find before it takes a track for chapters.
    header = _box(
        b"gmhd",
        _box(b"gmin", struct.pack(">I6H", 0, 0x40, 0x8000, 0x8000, 0x8000, 0, 0))
        + _box(b"text", _MATRIX),
    )
    look = struct.pack(">6xH", 1) + struct.pack(">II35x", 0, 1)
    return _track(
        number,
        (movie_scale, start_ms, ticks),
        (b"text", b"ChapterHandler", header),
        [_box(b"text", look)],
        [1] * len(samples),
        [len(it) for it in samples],
        places,
    )


def _picture_track(
    number: int,
    movie_scale: int,
    start_ms: int,
    ticks: Sequence[int],
    samples: Sequence[bytes],
    places: Sequence[int],
) -> bytes:
    looks: dict[bytes, int] = {}
    kinds = []
    width = height = 0
    for data in samples:
        kind = b"jpeg" if data.startswith(b"\xff\xd8") else b"png "
        size = _size_of(data)
        width, height = max(width, size[0]), max(height, size[1])
        look = struct.pack(">6xH16xHHIIIH32xHh", 1, *size, 0x480000, 0x480000, 0, 1, 24, -1)
        kinds.append(looks.setdefault(_box(kind, look), len(looks) + 1))
    return _track(
        number,
        (movie_scale, start_ms, ticks),
        (b"vide", b"ChapterPictures", _box(b"vmhd", struct.pack(">I4H", 1, 0, 0, 0, 0))),
        list(looks),
        kinds,
        [len(it) for it in samples],
        places,
        (width, height),
    )


def _size_of(data: bytes) -> tuple[int, int]:
    """The size of a picture, or none for one that can't be opened: it goes along all the same."""

    try:
        with Image.open(BytesIO(data)) as image:
            width, height = image.size
    except (OSError, ValueError, Image.DecompressionBombError):
        return 0, 0
    return (width, height) if max(width, height) <= 0xFFFF else (0, 0)


def _track(
    number: int,
    times: tuple[int, int, Sequence[int]],
    media: tuple[bytes, bytes, bytes],
    looks: Sequence[bytes],
    kinds: Sequence[int],
    sizes: Sequence[int],
    places: Sequence[int],
    shape: tuple[int, int] = (0, 0),
) -> bytes:
    """One track that players show only as chapters: it isn't switched on by itself."""

    movie_scale, start_ms, ticks = times
    handler, name, header = media
    length = sum(ticks)
    start, shown = mp4_track_times(start_ms, length, movie_scale)
    edits = [(start, -1), (shown, 0)] if start else [(shown, 0)]
    runs = [(at + 1, 1, kind) for at, kind in enumerate(kinds) if at == 0 or kind != kinds[at - 1]]
    count = len(sizes)
    table = (
        _full(b"stsd", struct.pack(">I", len(looks)) + b"".join(looks)),
        _full(
            b"stts", struct.pack(f">I{2 * count}I", count, *(it for t in ticks for it in (1, t)))
        ),
        _full(
            b"stsc", struct.pack(f">I{3 * len(runs)}I", len(runs), *(it for r in runs for it in r))
        ),
        _full(b"stsz", struct.pack(f">II{count}I", 0, count, *sizes)),
        _full(b"stco", struct.pack(f">I{count}I", count, *places)),
    )
    return _box(
        b"trak",
        _full(
            b"tkhd",
            struct.pack(">5I8xHHHH", 0, 0, number, 0, start + shown, 0, 0, 0, 0)
            + _MATRIX
            + struct.pack(">II", *(side << 16 for side in shape)),
            flags=2,
        )
        + _box(
            b"edts",
            _full(
                b"elst",
                struct.pack(">I", len(edits))
                + b"".join(struct.pack(">IiI", span, at, 0x10000) for span, at in edits),
            ),
        )
        + _box(
            b"mdia",
            _full(b"mdhd", struct.pack(">4IHH", 0, 0, _MILLISECONDS, length, 0x55C4, 0))
            + _full(b"hdlr", struct.pack(">I4s12x", 0, handler) + name + b"\0")
            + _box(
                b"minf",
                header
                + _box(b"dinf", _full(b"dref", struct.pack(">I", 1) + _full(b"url ", b"", flags=1)))
                + _box(b"stbl", b"".join(table)),
            ),
        ),
    )


# -- boxes -----------------------------------------------------------------------------------------


def _box(name: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body) + 8) + name + body


def _full(name: bytes, body: bytes, *, flags: int = 0) -> bytes:
    return _box(name, struct.pack(">I", flags) + body)


def _boxes(data: bytes) -> list[Box]:
    """The boxes in ``data``, each with its name and its content."""

    found, at = [], 0
    while at < len(data):
        if len(data) - at < 8:
            if any(data[at:]):
                raise ValueError(_DAMAGED)
            break  # some writers end a user data box with four zero bytes
        size, name = struct.unpack_from(">I4s", data, at)
        header = 8
        if size == 1:
            (size,) = struct.unpack_from(">Q", data, at + 8)
            header = 16
        if size == 0:
            size = len(data) - at
        if size < header or at + size > len(data):
            raise ValueError(_DAMAGED)
        found.append((name, data[at + header : at + size]))
        at += size
    return found


def _inside(boxes: Sequence[Box], name: bytes) -> list[Box]:
    return next((_boxes(body) for found, body in boxes if found == name), [])


def _body(boxes: Sequence[Box], name: bytes) -> bytes:
    body = next((body for found, body in boxes if found == name), b"")
    if len(body) < 16:
        raise ValueError(_DAMAGED)
    return body


def _shifted(moov: Sequence[Box], offset: int, moved: int) -> bytes:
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
        if kind == "I" and any(place > _32_BITS for place in moves):
            raise ValueError("The MP4 file is too big for its table of audio places.")
        return body[:8] + struct.pack(f">{count}{kind}", *moves)

    return b"".join(_box(name, shift(name, body)) for name, body in moov)


__all__ = ["CHAPTER_BOX_MARK", "Mp4Chapters", "read_mp4_chapters", "write_mp4_chapters"]
