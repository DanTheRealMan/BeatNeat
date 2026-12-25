"""Move one ID3v2.3 tag to ID3v2.4, for a separate artist list the person asked for.

Some servers combine the names of a list in ID3v2.3 into one artist, so BeatNeat leaves such a
list out. A person can choose to change those files to ID3v2.4 when the list is added. This module
makes that change on the loaded tag, before the ordinary writer sets its own fields.

Only values with one exact ID3v2.4 form move: the date (``TYER``, ``TDAT`` and ``TIME`` become
``TDRC``), the original year (``TORY`` becomes ``TDOR``), the involved people (``IPLS`` becomes
``TIPL``) and MusicBrainz IDs joined with "/" (they become separate values). Every other frame
stays exactly as the file stores it. An empty field (a comment, encoder or web link without a
value) comes along as raw bytes. A tag with data that has no safe ID3v2.4 form is refused, and the
file keeps its version.

The returned snapshot tells the preservation check what to find afterwards. The change fails if
anything outside the moved values differs from the source.
"""

from __future__ import annotations

import io
import re
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

from beatneat.domain.release_identity import canonical_uuid

if TYPE_CHECKING:
    from beatneat.audio.tag_preservation import TagSnapshot, WriteScope

_DATE: Final = ("TYER", "TDAT", "TIME")
_YEAR: Final = re.compile(r"([0-9]{4})(-[0-9]{2}-[0-9]{2})?")
_PAIR: Final = re.compile(r"([0-9]{2})([0-9]{2})")
_ORIGINAL: Final = re.compile(r"[0-9]{4}(-[0-9]{2}(-[0-9]{2})?)?")
# Where a field's own name starts in its data, after the encoding and the language.
_NAMED: Final = {"TXXX": 1, "WXXX": 1, "COMM": 4, "USLT": 4}


def is_v24(tags: Any) -> bool:
    """Whether the loaded tag is, or was just changed to, ID3v2.4.

    An ID3 object made for a file without a tag also reports v2.4, but has no size.
    """
    return bool(getattr(tags, "_beatneat_v24", False) or (tags.size and tags.version[:2] == (2, 4)))


def switched(tags: Any) -> bool:
    return bool(getattr(tags, "_beatneat_v24", False))


def _refuse() -> Exception:
    from beatneat.audio.id3_writer import ID3WriteError
    from beatneat.domain.song_artists import SongArtistPlan

    return ID3WriteError(SongArtistPlan("id3v23_kept", "id3v23").reason)


def _only_text(tags: Any, frame_id: str) -> str | None:
    """The one text value of a frame, ``None`` without the frame. Several values are refused."""
    frames = tags.getall(frame_id)
    if not frames:
        return None
    if len(frames) != 1 or len(frames[0].text) != 1:
        raise _refuse()
    return str(frames[0].text[0])


def _move_date(tags: Any) -> tuple[str, ...]:
    """The date readers already show, as one ``TDRC`` value. A date they show in part is refused."""
    from mutagen.id3 import TDRC

    # An empty field has no part in the date. It comes along as it is.
    names = [name for name in _DATE if any(map(str, tags.getall(name)))]
    if tags.getall("TDRC") or "TYER" not in names:
        # TDRC wins in every reader, and a day without a year is not a date.
        return ()
    year, day, time = (_only_text(tags, name) if name in names else None for name in _DATE)
    found = _YEAR.fullmatch(year or "")
    if found is None:
        raise _refuse()
    text, month_day = found[1], found[2]
    if day is not None:
        parts = _PAIR.fullmatch(day)
        if parts is None or month_day not in (None, f"-{parts[2]}-{parts[1]}"):
            raise _refuse()
        month_day = f"-{parts[2]}-{parts[1]}"
    text += month_day or ""
    if time is not None:
        parts = _PAIR.fullmatch(time)
        if parts is None or not month_day:
            raise _refuse()
        text += f"T{parts[1]}:{parts[2]}:00"
    if month_day:
        try:
            datetime.fromisoformat(text)
        except ValueError:
            raise _refuse() from None
    for name in names:
        tags.delall(name)
    tags.add(cast(Any, TDRC)(encoding=0, text=[text]))
    return ("ID3:TDRC", *(f"ID3:{name}" for name in names))


def _move_original_date(tags: Any) -> tuple[str, ...]:
    from mutagen.id3 import TDOR

    frames = tags.getall("TORY")
    if (
        tags.getall("TDOR")
        or len(frames) != 1
        or len(frames[0].text) != 1
        or not _ORIGINAL.fullmatch(str(frames[0].text[0]))
    ):
        return ()
    tags.delall("TORY")
    tags.add(cast(Any, TDOR)(encoding=0, text=[str(frames[0].text[0])]))
    return ("ID3:TDOR", "ID3:TORY")


def _move_people(tags: Any) -> tuple[str, ...]:
    from mutagen.id3 import TIPL

    frames = tags.getall("IPLS")
    if tags.getall("TIPL") or len(frames) != 1:
        return ()
    people = [list(pair) for pair in frames[0].people]
    tags.delall("IPLS")
    tags.add(cast(Any, TIPL)(encoding=frames[0].encoding, people=people))
    return ("ID3:IPLS", "ID3:TIPL")


def _separate_ids(tags: Any) -> tuple[str, ...]:
    """MusicBrainz Picard joins IDs with "/" in ID3v2.3 only. Every part has to be a whole ID."""
    from beatneat.audio.release_identity import field_of_key
    from beatneat.domain.release_identity import UUID_FIELDS

    changed = []
    for frame in tags.getall("TXXX"):
        if field_of_key(f"TXXX:{frame.desc}") not in UUID_FIELDS or len(frame.text) != 1:
            continue
        parts = str(frame.text[0]).split("/")
        if len(parts) > 1 and all(canonical_uuid(part) for part in parts):
            frame.text = parts
            changed.append(f"ID3:{frame.HashKey}")
    return tuple(changed)


def _empty_data(frame_id: str, data: bytes) -> bytes | None:
    """The ID3v2.4 data of a text, comment, lyrics or link field without a value, else ``None``.

    The field's own name stays. Zero padding after the empty value goes, because ID3v2.4 reads it
    as more values and ID3v2.3 does not.
    """
    if data[0] > 3 or not (frame_id[0] == "T" or frame_id in _NAMED or frame_id == "IPLS"):
        return None
    step = 2 if data[0] in (1, 2) else 1
    start = _NAMED.get(frame_id, 1)
    if frame_id in _NAMED:
        for at in range(start, len(data), step):
            if data[at : at + step] == bytes(step):
                start = at + step
                break
    value = data[start:]
    nothing = {b"\x00", bytes(step)}
    if step == 2 and frame_id != "WXXX":  # A link is plain text in every encoding.
        nothing |= {b"\xff\xfe", b"\xfe\xff"}
    if any(value[at : at + step] not in nothing for at in range(0, len(value), step)):
        return None
    kept = value.rstrip(b"\x00")
    if not kept and frame_id not in _NAMED:
        kept = value[:step]  # One end mark, which readers take for an empty value.
    return data[:start] + kept


def _empty_field(raw: bytes) -> bytes | None:
    """A stored ID3v2.3 field without a value as ID3v2.4 stores it, ``None`` for anything else."""
    status, coding = raw[8:10]
    data = _empty_data(raw[:4].decode("latin-1"), raw[10:]) if raw[10:] else None
    if data is None or status & 0x1F or coding:
        return None
    size = bytes(len(data) >> shift & 0x7F for shift in (21, 14, 7, 0))
    # The three notes on keeping and changing the field sit one bit lower.
    return raw[:4] + size + bytes((status >> 1, 0)) + data


def switch_to_v24(tags: Any, scope: WriteScope, before: TagSnapshot) -> TagSnapshot:
    """Change the loaded tag and return the snapshot the written copy has to match.

    ``before`` is the source's own snapshot. The fields in ``scope`` belong to this write, so a
    date it replaces anyway is left to the writer.
    """
    chapters = [*tags.getall("CHAP"), *tags.getall("CTOC")]
    empty = [_empty_field(bytes(raw)) for raw in tags.unknown_frames]
    if (
        (tags.size and tags.version[:2] != (2, 3))
        or None in empty
        or any(chapter.sub_frames.unknown_frames for chapter in chapters)
    ):
        # Any other frame kept as raw bytes can be written back to its own version only.
        raise _refuse()
    moved = (
        *(() if "date" in scope.fields else _move_date(tags)),
        *_move_original_date(tags),
        *_move_people(tags),
        *_separate_ids(tags),
    )
    if empty:
        tags.unknown_frames = empty
        tags._unknown_v2_version = 4
    tags._beatneat_v24 = True
    return _switched_snapshot(tags, scope, before, frozenset(moved))


def _switched_snapshot(
    tags: Any, scope: WriteScope, before: TagSnapshot, moved: frozenset[str]
) -> TagSnapshot:
    from beatneat.audio import tag_preservation as preservation

    items = [item for frame in tags.values() for item in preservation.id3_frame_items(frame)]
    # ``switch_to_v24`` carries every raw frame, so an unknown one stays as well.
    items.extend(
        item
        for item in before.items
        if not item.key.startswith("ID3:") or item.key.startswith("ID3:unknown:")
    )
    expected = replace(before, items=tuple(items))
    kept = preservation.WriteScope(
        frozenset(f"key:{key}" for key in moved), scope.kind, keep_malformed=scope.keep_malformed
    )
    preservation.require_preserved(before, expected, kept, label="ID3")
    return expected


def can_switch(path: Path, *, date_managed: bool) -> bool:
    """Whether the whole tag can move to ID3v2.4, tried in memory only.

    A plan asks this before it offers the list. The confirmed write repeats every step and its
    own checks on the staged copy.
    """
    from beatneat.audio import id3_writer as writer
    from beatneat.audio import tag_preservation as preservation

    try:
        data = writer.read_id3v2_tag_bytes(path)
        if data is None:
            return False
        if not data:
            return True  # A new tag has nothing to move.
        scope = preservation.WriteScope(frozenset({"date"} if date_managed else ()))
        before = preservation.capture_id3_tag_bytes(data)
        tags = writer._tags_from_bytes(data)
        writer._discard_unserializable_legacy_frames(tags)
        writer.keep_unparsed_frames(tags, data, scope)
        writer.keep_empty_text_frames(tags, data, scope)
        expected = switch_to_v24(tags, scope, before)
        rendered = io.BytesIO()
        tags.save(rendered, v1=0, v2_version=4, v23_sep=None, padding=lambda _info: 0)
        after = preservation.capture_id3_tag_bytes(rendered.getvalue())
        preservation.require_preserved(expected, after, scope, label="ID3")
    except Exception:
        # A damaged or unreadable tag has no proven ID3v2.4 form. The file keeps its version.
        return False
    return True


__all__ = ["can_switch", "is_v24", "switch_to_v24", "switched"]
