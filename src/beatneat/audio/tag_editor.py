"""Scoped native tag edits used inside the existing staged metadata writers."""

from __future__ import annotations

import io
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, cast

from mutagen import MutagenError
from mutagen.apev2 import TEXT, APENoHeaderError, APEv2
from mutagen.asf import ASF
from mutagen.flac import FLAC
from mutagen.id3 import ID3, TXXX, USLT, Frames, ID3NoHeaderError
from mutagen.mp4 import MP4, AtomDataType, MP4FreeForm
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis

from beatneat.audio.classical_tags import id3_work_frames
from beatneat.audio.credit_values import PRODUCER_ROLE, is_role
from beatneat.audio.formats import media_backend, media_format_for_path
from beatneat.audio.id3_reader import _metadata_from_tags
from beatneat.audio.id3_writer import (
    ID3WriteError,
    _format_position,
    _replace_involved_role,
    _validate_date,
    _validate_position,
)
from beatneat.audio.tag_preservation import LYRICS, WriteScope
from beatneat.domain.genre_values import split_genre_values
from beatneat.domain.lyrics import MP4_LYRICS_KEY, VORBIS_LYRICS_KEY, lyric_text
from beatneat.domain.tag_editor import (
    CUSTOM_PREFIX,
    UNREADABLE_CUSTOM_TAG,
    TagPatch,
    TagValue,
    custom_tag_name,
    is_reserved_custom_name,
    readable_custom_text,
    tag_position_value,
    validate_typed_tag_value,
)

_ID3_TEXT: Final = {
    "album": "TALB",
    "album_artist": "TPE2",
    "artist": "TPE1",
    "title": "TIT2",
    "composer": "TCOM",
    "publisher": "TPUB",
    "movement_name": "MVNM",
    "bpm": "TBPM",
    "initial_key": "TKEY",
}
_ID3_DATE: Final = ("TDRC", "TYER", "TDAT", "TIME")
_POSITION_FRAMES: Final = {"track": "TRCK", "disc": "TPOS"}
_SCOPED_FIELDS: Final = {
    "track_number": "track",
    "track_total": "track",
    "disc_number": "disc",
    "disc_total": "disc",
    "work": "classical_work",
    "movement_name": "classical_movement_name",
    "movement_number": "classical_movement_number",
}
_ID3_EXACT_KEYS: Final = {
    "bpm": ("ID3:TBPM",),
    "initial_key": ("ID3:TKEY",),
    "mood": ("ID3:TMOO", "ID3:TXXX:MOOD"),
}
_VORBIS_FORMATS: Final = {".flac": FLAC, ".ogg": OggVorbis, ".opus": OggOpus}
_MP4_FORMATS: Final = frozenset({".m4a", ".mp4"})
_PLAIN_LYRICS_DESCRIPTION: Final = "BeatNeat"
_MP4_CUSTOM_PREFIX: Final = "----:com.apple.iTunes:"


def require_tag_editor_format(path: Path) -> None:
    if media_format_for_path(path) is None:
        raise ID3WriteError("This format has no verified tag editor writer.")


def tag_patch_scope(patch: TagPatch) -> WriteScope:
    if patch.release_fill:
        from beatneat.audio.release_fill import fill_scope

        return fill_scope(patch)
    fields = {
        field.casefold() if custom_tag_name(field) is not None else _SCOPED_FIELDS.get(field, field)
        for field, _values in patch.fields
    }
    for field, _values in patch.fields:
        fields.update(f"key:{key}" for key in _ID3_EXACT_KEYS.get(field, ()))
    if LYRICS in fields:
        fields.add("tag_editor_lyrics")
    return WriteScope(frozenset(fields), "tag_editor", keep_malformed=True)


def read_editable_tags(
    path: Path, *, suffix: str | None = None, custom_fields: tuple[str, ...] = ()
) -> dict[str, TagValue]:
    """Read editable native values and validate the selected custom text slots."""
    system, tags = _read_tag_data(path, suffix)
    return _editable_values(path, suffix, custom_fields, system, tags)


def read_form_tags(path: Path) -> dict[str, TagValue]:
    """Read native values once. Comments are display-only, never part of a patch."""
    system, tags = _read_tag_data(path, None)
    values = _editable_values(path, None, (), system, tags)
    if tags is None:
        comments: TagValue = ()
    elif system == "id3":
        comments = tuple(
            str(text) for frame in tags.getall("COMM") if not frame.desc for text in frame.text
        )
    elif system == "apev2":
        comments = tuple(str(tags["Comment"]).split("\0")) if "Comment" in tags else ()
    elif system == "matroska":
        from beatneat.audio.matroska_media import _found, _texts

        comments = _texts(_found(tags, "COMMENT"))
    else:
        key = {"mp4": "©cmt", "asf": "Description"}.get(system, "comment")
        comments = tuple(str(value) for value in tags.get(key, ()))
    return {**values, "comment": comments}


def _editable_values(
    path: Path, suffix: str | None, custom_fields: tuple[str, ...], system: str, tags: Any
) -> dict[str, TagValue]:
    readers = {
        "vorbis": _vorbis_values,
        "mp4": _mp4_values,
        "apev2": _ape_values,
        "id3": _id3_values,
        "asf": _asf_values,
        "matroska": _matroska_values,
    }
    values = readers[system](tags)
    if system == "id3":
        media_format = media_format_for_path(path if suffix is None else path.with_suffix(suffix))
        if media_format is not None and media_format.key == "wav":
            # 0.8.61: a WAV's RIFF INFO list fills the fields its ID3 chunk lacks (the Library's
            # view of the file).
            from beatneat.audio.wav_media import with_info_values

            values = with_info_values(path, values)
    values.update(_selected_custom_values(system, tags, custom_fields))
    return values


def read_custom_tags(path: Path) -> dict[str, TagValue]:
    """Expose existing custom text under its native spelling."""
    system, tags = _read_tag_data(path, None)
    return read_native_custom_text(system, tags)


def read_native_custom_text(system: str, tags: Any) -> dict[str, TagValue]:
    """Read custom values from a native tag already parsed by the format's inspector."""
    groups = _custom_groups(system, tags)
    values: dict[str, TagValue] = {}
    for items in groups.values():
        first = items[0]
        if len(items) > 1:
            values[first.name] = (UNREADABLE_CUSTOM_TAG,)
        elif first.text is not None:
            values[first.name] = readable_custom_text(first.text)
    return values


def _read_tag_data(path: Path, suffix: str | None) -> tuple[str, Any]:
    try:
        return _load_native_tags(path, suffix)
    except (MutagenError, EOFError, struct.error) as error:
        raise ID3WriteError("The file's tags could not be read.") from error


def _load_native_tags(path: Path, suffix: str | None) -> tuple[str, Any]:
    format_path = path if suffix is None else path.with_suffix(suffix)
    media_format = media_format_for_path(format_path)
    if media_format is None:
        raise ID3WriteError("This format has no verified tag editor writer.")
    extension = format_path.suffix.casefold()
    if factory := _VORBIS_FORMATS.get(extension):
        return "vorbis", cast(Any, factory)(path).tags
    if extension in _MP4_FORMATS:
        return "mp4", cast(Any, MP4)(path).tags
    if media_format.tag_system == "apev2":
        try:
            ape_tags = cast(Any, APEv2)(path)
        except APENoHeaderError:
            ape_tags = None
        return "apev2", ape_tags
    if media_format.tag_system == "asf":
        return "asf", cast(Any, ASF)(path).tags
    if media_format.tag_system == "matroska":
        from beatneat.audio.matroska_media import read_file

        return "matroska", read_file(path)
    if media_format.mpeg_layers:
        return "id3", _load_id3(path)
    reader = media_backend(media_format).read_embedded_id3_tag
    if reader is not None:
        return "id3", _load_id3(io.BytesIO(reader(path)), load_v1=False)
    raise ID3WriteError("Choose Format conversion to create an editable copy of this file.")


@dataclass(frozen=True, slots=True)
class _CustomItem:
    name: str
    key: str
    text: TagValue | None


def _mp4_custom_text(entries: Any) -> TagValue | None:
    if any(
        not isinstance(entry, MP4FreeForm) or entry.dataformat != AtomDataType.UTF8
        for entry in entries
    ):
        return None
    try:
        return tuple(entry.decode("utf-8") for entry in entries)
    except UnicodeDecodeError:
        return None


def _custom_groups(system: str, tags: Any) -> dict[str, list[_CustomItem]]:
    groups: dict[str, list[_CustomItem]] = {}
    if not tags:
        return groups
    items: list[_CustomItem] = []
    if system == "id3":
        items = [
            _CustomItem(frame.desc, frame.HashKey, tuple(frame.text))
            for frame in tags.getall("TXXX")
        ]
    elif system == "vorbis":
        comments: dict[str, tuple[str, list[str]]] = {}
        for name, value in tags:
            comments.setdefault(name.casefold(), (name, []))[1].append(value)
        items = [_CustomItem(name, name, tuple(values)) for name, values in comments.values()]
    elif system == "mp4":
        for key, values in tags.items():
            if key.startswith(_MP4_CUSTOM_PREFIX):
                name = key.removeprefix(_MP4_CUSTOM_PREFIX)
                items.append(_CustomItem(name, key, _mp4_custom_text(values)))
    elif system == "apev2":
        items = [
            _CustomItem(name, name, tuple(item) if item.kind == TEXT else None)
            for name, item in tags.items()
        ]
    for item in items:
        if not is_reserved_custom_name(item.name):
            groups.setdefault(item.name.casefold(), []).append(item)
    return groups


def _custom_item(groups: dict[str, list[_CustomItem]], name: str) -> _CustomItem | None:
    matches = groups.get(name.casefold(), ())
    if len(matches) > 1:
        raise ID3WriteError(f"The custom field {name} has ambiguous native keys.")
    if not matches:
        return None
    item = matches[0]
    if item.text is None:
        raise ID3WriteError(f"The custom field {name} has a non-text value.")
    return item


def _selected_custom_values(system: str, tags: Any, fields: tuple[str, ...]) -> dict[str, TagValue]:
    if not fields:
        return {}
    if system in {"asf", "matroska"}:
        raise ID3WriteError("Custom text fields are unavailable for this format.")
    groups = _custom_groups(system, tags)
    output: dict[str, TagValue] = {}
    for field in fields:
        if (name := custom_tag_name(field)) is not None:
            item = _custom_item(groups, name)
            output[field if item is None else CUSTOM_PREFIX + item.name] = (
                () if item is None else item.text or ()
            )
    return output


def _apply_custom_patch(system: str, tags: Any, patch: TagPatch) -> None:
    edits = [(name, text) for field, text in patch.fields if (name := custom_tag_name(field))]
    if not edits:
        return
    if system in {"asf", "matroska"}:
        raise ID3WriteError("Custom text fields are unavailable for this format.")
    groups = _custom_groups(system, tags)
    for requested, text in edits:
        item = _custom_item(groups, requested)
        name = requested if item is None else item.name
        if item is not None:
            del tags[item.key]
        if not text:
            continue
        if system == "id3":
            tags.add(cast(Any, TXXX)(encoding=1, desc=name, text=list(text)))
        elif system == "vorbis":
            tags.extend((name, value) for value in text)
        elif system == "mp4":
            tags[_MP4_CUSTOM_PREFIX + name] = [
                cast(Any, MP4FreeForm)(value.encode("utf-8")) for value in text
            ]
        else:
            tags[name] = text[0] if len(text) == 1 else list(text)


def _load_id3(source: Path | io.BytesIO, *, load_v1: bool = True) -> Any:
    factory = cast(Any, ID3)
    try:
        return factory(source, load_v1=load_v1)
    except ID3NoHeaderError:
        return factory()


def _frame_text(tags: Any, key: str) -> TagValue:
    return tuple(str(value) for frame in tags.getall(key) for value in frame.text)


def _id3_values(tags: Any) -> dict[str, TagValue]:
    metadata = _metadata_from_tags(tags)
    values = {field: _frame_text(tags, frame) for field, frame in _ID3_TEXT.items()}
    for field in (
        "track_number",
        "track_total",
        "disc_number",
        "disc_total",
        "date",
        "movement_number",
    ):
        value = getattr(metadata, field)
        values[field] = () if value is None else (str(value),)
    values["genre"] = metadata.genres
    values["work"] = tuple(str(text) for frame in id3_work_frames(tags) for text in frame.text)
    values["producer"] = tuple(
        str(person)
        for frame in tags.getall("TIPL") or tags.getall("IPLS")
        for role, person in frame.people
        if is_role(role, PRODUCER_ROLE)
    )
    values["mood"] = _frame_text(tags, "TMOO") + _frame_text(tags, "TXXX:MOOD")
    values["lyrics"] = tuple(str(frame.text) for frame in tags.getall("USLT"))
    return values


def _int_position(field: str, values: TagValue) -> int | None:
    if not values:
        return None
    return tag_position_value(field, values[0])


def validate_tag_patch(patch: TagPatch) -> None:
    """Refuse a write that would silently normalize a selected value."""
    values: dict[str, TagValue] = dict(patch.fields)
    for field, entries in patch.fields:
        if not entries:
            continue
        first = entries[0]
        if field == "lyrics":
            if lyric_text(first) != first:
                raise ValueError("Lyrics need bounded text with LF line endings.")
        elif any(value != value.strip() for value in entries):
            raise ValueError(f"{field.replace('_', ' ').capitalize()} has surrounding whitespace.")
        if field == "date":
            _validate_date(first)
        elif field == "genre" and split_genre_values(entries) != entries:
            raise ValueError("Genres need distinct names without semicolons or repeated spaces.")
        else:
            validate_typed_tag_value(field, first)
    for family, number, total in (
        ("track", "track_number", "track_total"),
        ("disc", "disc_number", "disc_total"),
    ):
        if number in values:
            _validate_position(
                family, _int_position(number, values[number]), _int_position(total, values[total])
            )


def apply_id3_patch(tags: Any, patch: TagPatch) -> None:
    """Apply the manifest's fields to the staged ID3 tag object."""
    validate_tag_patch(patch)
    if patch.release_fill:
        from beatneat.audio.release_fill import write_fill

        return write_fill(tags, patch, kind="id3")
    _apply_custom_patch("id3", tags, patch)
    values: dict[str, TagValue] = dict(patch.fields)
    for field, entries in patch.fields:
        if frame := _ID3_TEXT.get(field):
            _set_id3_text(tags, frame, entries)
    for family, frame, number, total in (
        ("track", "TRCK", "track_number", "track_total"),
        ("disc", "TPOS", "disc_number", "disc_total"),
    ):
        if number in values:
            current = _frame_text(tags, _POSITION_FRAMES[family])
            if len(current) > 1:
                raise ID3WriteError(f"The original {family} position is ambiguous.")
            text = _format_position(
                _int_position(number, values[number]), _int_position(total, values[total])
            )
            _set_id3_text(tags, frame, (text,) if text is not None else ())
    if "date" in values:
        for frame in _ID3_DATE:
            tags.delall(frame)
        _set_id3_text(tags, "TDRC", values["date"])
    if "genre" in values:
        _set_id3_text(tags, "TCON", values["genre"])
    if "producer" in values:
        _replace_involved_role(tags, PRODUCER_ROLE, values["producer"])
    if "work" in values:
        for frame in id3_work_frames(tags):
            del tags[frame.HashKey]
        if values["work"]:
            tags.add(cast(Any, TXXX)(encoding=1, desc="WORK", text=list(values["work"])))
    if "movement_number" in values:
        _set_id3_movement_number(tags, values["movement_number"])
    if "mood" in values:
        tags.delall("TMOO")
        tags.delall("TXXX:MOOD")
        if values["mood"]:
            tags.add(cast(Any, TXXX)(encoding=1, desc="MOOD", text=list(values["mood"])))
    if "lyrics" in values:
        # Keep a single frame's identity when replacing its text. An explicit
        # replacement of several values still creates one undetermined-language frame.
        previous = tags.getall("USLT")
        existing = previous[0] if len(previous) == 1 else None
        tags.delall("USLT")
        if values["lyrics"]:
            tags.add(
                cast(Any, USLT)(
                    encoding=1,
                    lang=existing.lang if existing is not None else "und",
                    desc=existing.desc if existing is not None else _PLAIN_LYRICS_DESCRIPTION,
                    text=values["lyrics"][0],
                )
            )


def _set_id3_text(tags: Any, frame: str, values: TagValue) -> None:
    tags.delall(frame)
    if values:
        tags.add(cast(Any, Frames[frame])(encoding=1, text=list(values)))


def _set_id3_movement_number(tags: Any, values: TagValue) -> None:
    current = _frame_text(tags, "MVIN")
    total = current[0].partition("/")[2] if current else ""
    if len(current) > 1 or (total and (not total.isascii() or not total.isdecimal())):
        raise ID3WriteError("The original movement number is ambiguous.")
    if total and (not values or int(total) < int(values[0])):
        raise ID3WriteError("This edit would discard or contradict the existing movement total.")
    final = (f"{values[0]}/{total}",) if total else values
    _set_id3_text(tags, "MVIN", final)


def clear_id3v1_fallback(trailer: bytes | None, patch: TagPatch) -> bytes | None:
    """Clear only the legacy fields explicitly cleared in the scoped ID3 patch."""
    if trailer is None:
        return None
    clear = {field for field, values in patch.fields if not values}
    updated = bytearray(trailer)
    for field, start, end in (
        ("title", 3, 33),
        ("artist", 33, 63),
        ("album", 63, 93),
        ("date", 93, 97),
    ):
        if field in clear:
            updated[start:end] = bytes(end - start)
    if "genre" in clear:
        updated[127] = 255  # The ID3v1 code for no known genre.
    if "track_number" in clear and updated[125] == 0:
        # Only the ID3v1.1 track-number byte, leaving the comment untouched.
        updated[126] = 0
    return bytes(updated)


def require_tag_patch_written(path: Path, patch: TagPatch, *, suffix: str) -> None:
    if patch.release_fill:
        from beatneat.audio.release_fill import verify_fill

        kind, tags = _read_tag_data(path, suffix)
        return verify_fill(tags, patch, kind=kind)
    fields = tuple(field for field, _values in patch.fields if custom_tag_name(field))
    _require_values(read_editable_tags(path, suffix=suffix, custom_fields=fields), patch)


def require_id3_patch_written(rendered: bytes, patch: TagPatch) -> None:
    tags = _load_id3(io.BytesIO(rendered), load_v1=False)
    if patch.release_fill:
        from beatneat.audio.release_fill import verify_fill

        return verify_fill(tags, patch, kind="id3")
    fields = tuple(field for field, _values in patch.fields if custom_tag_name(field))
    values = _id3_values(tags) | _selected_custom_values("id3", tags, fields)
    _require_values(values, patch)


def _require_values(actual: dict[str, TagValue], patch: TagPatch) -> None:
    folded = {name.casefold(): values for name, values in actual.items()}
    for name, values in patch.fields:
        if folded.get(name.casefold()) != values:
            raise ID3WriteError(
                f"The staged tag did not preserve the exact proposed {name.replace('_', ' ')}."
            )


# Tags with aliases are exposed as the values the selected field would replace. Unselected
# aliases remain in the preserved scope and are never passed through a tag normalizer.
def _vorbis_keys() -> dict[str, tuple[str, ...]]:
    from beatneat.audio import vorbis_comments as vc

    return {
        "title": (vc.TITLE,),
        "artist": (vc.ARTIST,),
        "album_artist": vc._ALBUM_ARTIST_KEYS,
        "album": (vc.ALBUM,),
        "track_number": (vc.TRACK_NUMBER,),
        "track_total": vc._TRACK_TOTAL_KEYS,
        "disc_number": (vc.DISC_NUMBER,),
        "disc_total": vc._DISC_TOTAL_KEYS,
        "date": (vc.DATE, vc.YEAR),
        "genre": (vc.GENRE,),
        "composer": (vc.COMPOSER,),
        "producer": (vc.PRODUCER,),
        "publisher": vc._PUBLISHER_KEYS,
        "work": ("WORK",),
        "movement_name": ("MOVEMENTNAME",),
        "movement_number": ("MOVEMENT",),
        "bpm": ("BPM",),
        "initial_key": ("KEY",),
        "mood": ("MOOD",),
        "lyrics": (VORBIS_LYRICS_KEY,),
    }


def _vorbis_values(tags: Any) -> dict[str, TagValue]:
    from beatneat.audio import vorbis_comments as vc

    values = {
        field: tuple(str(value) for key in keys for value in vc.values(tags, key))
        for field, keys in _vorbis_keys().items()
    }
    metadata = vc.metadata_from_comments(tags, artwork_count=0)
    _read_positions(values, metadata)
    values["date"] = () if metadata.date is None else (metadata.date,)
    values["genre"] = metadata.genres
    return values


def apply_vorbis_patch(tags: Any, patch: TagPatch) -> None:
    validate_tag_patch(patch)
    if patch.release_fill:
        from beatneat.audio.release_fill import write_fill

        return write_fill(tags, patch, kind="vorbis")
    _apply_custom_patch("vorbis", tags, patch)
    keys = _vorbis_keys()
    for field, values in patch.fields:
        aliases = keys.get(field, ())
        if not aliases:
            continue
        for key in aliases:
            if key in tags:
                del tags[key]
        if values:
            tags[aliases[0]] = list(values)


_MP4_TEMPO = "tmpo"
_MP4_KEY = "----:com.apple.iTunes:initialkey"
_MP4_MOOD = "----:com.apple.iTunes:MOOD"


def _mp4_keys() -> dict[str, str]:
    from beatneat.audio import mp4_writer as mw

    return {
        **mw._TEXT_KEYS,
        "producer": mw._PRODUCER,
        "publisher": mw._PUBLISHER,
        "work": "\N{COPYRIGHT SIGN}wrk",
        "movement_name": "\N{COPYRIGHT SIGN}mvn",
        "movement_number": "\N{COPYRIGHT SIGN}mvi",
        "bpm": _MP4_TEMPO,
        "initial_key": _MP4_KEY,
        "mood": _MP4_MOOD,
        "lyrics": MP4_LYRICS_KEY,
    }


def _mp4_values(tags: Any) -> dict[str, TagValue]:
    from beatneat.audio.mp4_reader import metadata_from_mp4_tags

    tags = tags or {}
    values = {
        field: tuple(_read_atom_value(value) for value in tags.get(key, ()))
        for field, key in _mp4_keys().items()
    }
    metadata = metadata_from_mp4_tags(tags)
    values["genre"] = metadata.genres
    _read_positions(values, metadata)
    return values


def _read_atom_value(value: object) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8")
    return str(value)


def _read_positions(values: dict[str, TagValue], metadata: Any) -> None:
    for field in ("track_number", "track_total", "disc_number", "disc_total"):
        value = getattr(metadata, field)
        values[field] = () if value is None else (str(value),)


def apply_mp4_patch(tags: Any, patch: TagPatch) -> None:
    from beatneat.audio import mp4_writer as mw

    validate_tag_patch(patch)
    if patch.release_fill:
        from beatneat.audio.release_fill import write_fill

        return write_fill(tags, patch, kind="mp4")
    _apply_custom_patch("mp4", tags, patch)
    values: dict[str, TagValue] = dict(patch.fields)
    keys = _mp4_keys()
    for field, entries in patch.fields:
        key = keys.get(field)
        if key is None:
            continue
        tags.pop(key, None)
        if field == "genre":
            tags.pop("gnre", None)
        if entries:
            if key.startswith("----:"):
                tags[key] = [cast(Any, MP4FreeForm)(value.encode("utf-8")) for value in entries]
            elif field in {"bpm", "movement_number"}:
                tags[key] = [int(entries[0])]
            else:
                tags[key] = list(entries)
    for key, number, total in (
        ("trkn", "track_number", "track_total"),
        ("disk", "disc_number", "disc_total"),
    ):
        if number in values:
            mw._set_position(
                tags,
                key,
                _int_position(number, values[number]),
                _int_position(total, values[total]),
            )


def _ape_keys() -> dict[str, tuple[str, ...]]:
    from beatneat.audio import ape_media as am

    return {
        "title": (am._TITLE,),
        "artist": (am._ARTIST,),
        "album_artist": am._ALBUM_ARTIST_KEYS,
        "album": (am._ALBUM,),
        "date": (am._YEAR,),
        "genre": (am._GENRE,),
        "composer": (am._COMPOSER,),
        "producer": (am._PRODUCER,),
        "publisher": am._PUBLISHER_KEYS,
        "work": ("WORK",),
        "movement_name": ("MOVEMENTNAME",),
        "movement_number": ("MOVEMENT",),
    }


def _ape_values(tags: Any) -> dict[str, TagValue]:
    from beatneat.audio import ape_media as am

    values = {
        name: tuple(str(entry) for key in keys for entry in am._texts(tags, key))
        for name, keys in _ape_keys().items()
    }
    metadata = am._metadata(tags)
    values["genre"] = metadata.genres
    _read_positions(values, metadata)
    return values


def apply_ape_patch(tags: Any, patch: TagPatch) -> None:
    from beatneat.audio import ape_media as am

    validate_tag_patch(patch)
    if patch.release_fill:
        from beatneat.audio.release_fill import write_fill

        return write_fill(tags, patch, kind="apev2")
    _apply_custom_patch("apev2", tags, patch)
    values: dict[str, TagValue] = dict(patch.fields)
    keys = _ape_keys()
    for name, entries in patch.fields:
        if aliases := keys.get(name):
            _set_ape_text(tags, aliases, entries)
    for key, number, total in (
        (am._TRACK, "track_number", "track_total"),
        (am._DISC, "disc_number", "disc_total"),
    ):
        if number in values:
            position_text = _format_position(
                _int_position(number, values[number]), _int_position(total, values[total])
            )
            _set_ape_text(tags, (key,), (position_text,) if position_text is not None else ())


def _set_ape_text(tags: Any, aliases: tuple[str, ...], entries: TagValue) -> None:
    for key in aliases:
        if key in tags:
            if getattr(tags[key], "kind", None) != TEXT:
                raise ID3WriteError(f"The APE item {key} has a non-text value.")
            del tags[key]
    if entries:
        # Assigning a scalar to a new item also works with a Mutagen APEv2 tag that has no keys.
        tags[aliases[0]] = entries[0] if len(entries) == 1 else list(entries)


def _asf_keys() -> dict[str, str]:
    from beatneat.audio import asf_media as wm

    return {
        "title": wm._TITLE,
        "artist": wm._AUTHOR,
        "album_artist": wm._ALBUM_ARTIST,
        "album": wm._ALBUM,
        "date": wm._YEAR,
        "genre": wm._GENRE,
        "composer": wm._COMPOSER,
        "producer": wm._PRODUCER,
        "publisher": wm._PUBLISHER,
    }


def _asf_values(tags: Any) -> dict[str, TagValue]:
    from beatneat.audio import asf_media as wm

    values = {name: wm._texts(tags, key) for name, key in _asf_keys().items()}
    metadata = wm._metadata(tags)
    values["genre"] = metadata.genres
    _read_positions(values, metadata)
    return values


def _matroska_values(file: Any) -> dict[str, TagValue]:
    """0.8.62: a Matroska or WebM file's editable fields (``audio/matroska_media``)."""

    from beatneat.audio.matroska_media import editable_values

    return dict(editable_values(file))


def apply_asf_patch(tags: Any, patch: TagPatch) -> None:
    from beatneat.audio import asf_media as wm

    validate_tag_patch(patch)
    _apply_custom_patch("asf", tags, patch)
    values: dict[str, TagValue] = dict(patch.fields)
    keys = _asf_keys()
    for name, entries in patch.fields:
        if key := keys.get(name):
            if name == "artist" and len(entries) > 1:
                raise ID3WriteError("WMA can store only one Author value. Join the artist values.")
            if any(isinstance(wm._raw(value), bytes) for value in wm._values(tags, key)):
                raise ID3WriteError(f"The WMA attribute {key} has a non-text value.")
            wm._set(tags, key, entries or None)
    if "track_number" in values:
        track = _int_position("track_number", values["track_number"])
        total = _int_position("track_total", values["track_total"])
        wm._delete(tags, wm._LEGACY_TRACK)
        for key in wm._TRACK_TOTAL_KEYS:
            wm._delete(tags, key)
        wm._set(tags, wm._TRACK, None if track is None else str(track))
        if total is not None:
            wm._set(tags, wm._TRACK_TOTAL_KEYS[0], str(total))
    if "disc_number" in values:
        wm._delete(tags, wm._DISC_TOTAL)
        wm._set(
            tags,
            wm._DISC,
            _format_position(
                _int_position("disc_number", values["disc_number"]),
                _int_position("disc_total", values["disc_total"]),
            ),
        )
