"""Give a copy the tags its original has now (0.9.11).

A copy made in the Sound workshop follows the later corrections of its original. What belongs to
the copy stays: its loudness values, the note about its sound, and what its encoder wrote. In the
same format every tag follows, in another one every field that format can hold.
"""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Callable
from dataclasses import dataclass, replace
from io import BytesIO
from pathlib import Path
from typing import Any, Final, cast

from mutagen import File as MutagenFile
from mutagen import MutagenError
from mutagen.flac import FLAC, Picture
from mutagen.mp4 import MP4
from PIL import Image, ImageChops, ImageStat

from beatneat.audio import wav_media
from beatneat.audio.chapters import VORBIS_CHAPTER, put_in_tags
from beatneat.audio.format_conversion_tags import (
    _ALSO,
    _ID3,
    _MP4,
    _MP4_FREE,
    _VORBIS,
    ConversionTags,
    _sized_cover,
    _tag_system,
    _write_cover,
    _write_id3,
    _write_keyed,
    read_conversion_tags,
)
from beatneat.audio.id3_reader import EmbeddedArtworkPreview, EmbeddedPictureRefused
from beatneat.audio.mp4_chapters import read_mp4_chapters, write_mp4_chapters
from beatneat.audio.release_identity import (
    apply_id3_musicbrainz,
    apply_mp4_musicbrainz,
    apply_vorbis_musicbrainz,
    field_of_key,
)
from beatneat.audio.trim_tags import _TIMED, _dj_data, last_lyric_time, stale_value
from beatneat.domain.chapters import UNREADABLE, Chapter, ChapterForm, as_held, same_marks
from beatneat.domain.format_conversion import ConversionTarget
from beatneat.domain.release_identity import MusicBrainzTags
from beatneat.domain.sound_note import NOTE_FIELD
from beatneat.domain.user_frames import MP4_FREEFORM_PREFIX

_NOTE: Final = "sound note"
_PLAYS: Final = ("rating", "play count")
_TARGETS: Final = {
    ".flac": ConversionTarget.FLAC,
    ".m4a": ConversionTarget.AAC,
    ".wav": ConversionTarget.WAV,
    ".wave": ConversionTarget.WAV,
    ".aif": ConversionTarget.AIFF,
    ".aiff": ConversionTarget.AIFF,
    ".mp3": ConversionTarget.MP3,
    ".opus": ConversionTarget.OPUS,
    ".ogg": ConversionTarget.OGG_VORBIS,
}
# Two pictures are compared at this size; a smaller version of one differs by about 1 of 255.
_COMPARED: Final = (64, 64)
_SAME_COLOR: Final = 3.0
_WAV: Final = frozenset({".wav", ".wave"})
# What an encoder says of itself, and Ogg's loudness, which ``stale_value`` doesn't know.
_ENCODER: Final = frozenset(
    {"encoder", "encodersettings", "\N{COPYRIGHT SIGN}too", "tsse", "r128_track_gain"}
    | {"r128_album_gain", "itunpgap"}
)
_TOTALS: Final = frozenset({"TRACKTOTAL", "TOTALTRACKS", "DISCTOTAL", "TOTALDISCS"})
_USER: Final = {"FMPS_RATING": "rating", "FMPS_PLAYCOUNT": "play count"}
_USER_FRAMES: Final = {"POPM": "rating", "PCNT": "play count"}
_PICTURE: Final = "metadata_block_picture"
_LYRICS: Final = {"USLT", "SYLT", "LYRICS", "UNSYNCEDLYRICS", "\N{COPYRIGHT SIGN}LYR"}


class TagsNotFollowed(ValueError):
    """The copy could not take the original's tags. Nothing was changed."""


@dataclass(frozen=True, slots=True)
class Followed:
    """In plain words: what of the copy changes, and what the copy can't hold."""

    changed: tuple[str, ...] = ()
    stays: tuple[str, ...] = ()


def can_follow(copy: Path) -> bool:
    return copy.suffix.casefold() in _TARGETS


def follow_tags(
    original: Path,
    copy: Path,
    *,
    write: bool = False,
    keep_own: bool = False,
    cut: bool = False,
    cover_max_dimension: int | None = None,
) -> Followed:
    """Compare ``copy`` with the tags ``original`` has now. ``write``: put them into ``copy``,
    which is then BeatNeat's own unpublished stage.

    ``keep_own``: BeatNeat wrote tags into the copy itself since, so what the original lacks
    stays. ``cut``: the copy starts or ends elsewhere, so no times of the original fit it."""

    target = _TARGETS.get(copy.suffix.casefold())
    if target is None:
        raise TagsNotFollowed("The tags of this format can't be written.")
    media = MutagenFile(copy)
    if media is None:
        raise TagsNotFollowed("The copy can't be read.")
    if media.tags is None:
        media.add_tags()
    system = _tag_system(copy, media)
    before = _state(media, system)
    if original.suffix.casefold() == copy.suffix.casefold():
        stays = _take_all(original, media, system, keep_own=keep_own, cut=cut)
    else:
        try:
            planned = read_conversion_tags(original, target)
        except EmbeddedPictureRefused as error:
            raise TagsNotFollowed("The original's cover can't be read.") from error
        own = read_conversion_tags(copy, target)
        stays = planned.unmapped
        merged = _merged(planned, own, keep_own=keep_own, cut=cut)
        try:
            cover = _sized_cover(merged.cover, system, cover_max_dimension)
            if own.cover is not None and _same_picture(own.cover, cover):
                cover = own.cover
        except OSError as error:
            raise TagsNotFollowed("The original's cover can't be read.") from error
        _take_fields(media, system, replace(merged, cover=cover), chapters=not cut)
    chapters = _mp4_chapters(copy) if isinstance(media, MP4) else ()
    wanted = chapters
    if isinstance(media, MP4) and not cut:
        theirs = _chapters_for_mp4(original, target)
        if theirs or (theirs is not None and not keep_own):
            wanted = theirs
    info = _wav_info(original, copy)
    changed = _names(before, _state(media, system))
    if not same_marks(chapters, wanted):
        changed = (*changed, "chapters")
    if info is not None:
        changed = (*changed, "RIFF INFO")
    result = Followed(tuple(dict.fromkeys(changed)), stays)
    if not write or not changed:
        return result
    media.save()
    if "chapters" in changed and isinstance(media, MP4):
        write_mp4_chapters(copy, wanted)
    if info is not None:
        wav_media.mirror_info(copy, info, wav_media.INFO_FIELD_NAMES)
    again = follow_tags(
        original,
        copy,
        keep_own=keep_own,
        cut=cut,
        cover_max_dimension=cover_max_dimension,
    )
    if again.changed:
        raise TagsNotFollowed(
            "The copy did not take these tags as planned: " + ", ".join(again.changed) + "."
        )
    return result


def _mp4_chapters(copy: Path) -> tuple[Chapter, ...]:
    try:
        return read_mp4_chapters(copy).chapters
    except ValueError as error:
        raise TagsNotFollowed("The chapters of the copy can't be read.") from error


def _chapters_for_mp4(original: Path, target: ConversionTarget) -> tuple[Chapter, ...] | None:
    """The original's chapters as an MP4 copy holds them. None: they can't be read."""

    if original.suffix.casefold() != ".m4a":
        planned = read_conversion_tags(original, target)
        return None if UNREADABLE in planned.unmapped else planned.chapters
    try:
        found = read_mp4_chapters(original).chapters
        length = cast(Any, MP4)(original).info.length
        return as_held(found, ChapterForm.MP4, round(length * 1000))[0]
    except ValueError:
        return None


def _wav_info(original: Path, copy: Path) -> dict[str, str] | None:
    """The texts of the original's INFO list, when the copy has a list that says another thing."""

    if not {original.suffix.casefold(), copy.suffix.casefold()} <= _WAV:
        return None
    wanted, there = wav_media.info_fields(original), wav_media.info_fields(copy)
    return wanted if wanted != there else None


# -- the same format -------------------------------------------------------------------------------


def _take_all(
    original: Path, media: Any, system: str, *, keep_own: bool, cut: bool
) -> tuple[str, ...]:
    other = MutagenFile(original)
    if other is None:
        raise TagsNotFollowed("The original can't be read.")
    theirs, own = _all(other.tags), _all(media.tags)
    stays: set[str] = set()

    def belongs(key: str, values: Any) -> bool:
        if _own_value(key, system):
            return True
        if cut and (name := _timed(key, values, system)) is not None:
            stays.add(name)
            return True
        return False

    taken = {key: value for key, value in theirs.items() if not belongs(key, value)}
    kept = {key: value for key, value in own.items() if keep_own or belongs(key, value)}
    if keep_own:
        rated = {_user_name(key, system) for key in own} - {None}
        taken = {key: it for key, it in taken.items() if _user_name(key, system) not in rated}
        fresh = {_flat(key) for key in taken}
        kept = {key: value for key, value in kept.items() if _flat(key) not in fresh}
    tags = media.tags
    if system == "id3":
        tags.clear()
        for frame in (*kept.values(), *taken.values()):
            tags.add(frame)
    elif system == "mp4":
        for key in list(tags.keys()):
            del tags[key]
        tags.update({**kept, **taken})
    else:
        tags.clear()
        tags.extend(
            (key, text) for it in (kept, taken) for key, texts in it.items() for text in texts
        )
    if isinstance(media, FLAC) and isinstance(other, FLAC) and (other.pictures or not keep_own):
        cast(Any, media).clear_pictures()
        for picture in other.pictures:
            cast(Any, media).add_picture(picture)
    return tuple(sorted(stays))


def _all(tags: Any) -> dict[str, Any]:
    """Every value by its key; Vorbis keys keep their spelling and all their texts."""

    if tags is None:
        return {}
    if not isinstance(tags, list):
        return {str(key): value for key, value in tags.items()}
    found: dict[str, list[str]] = {}
    spelled: dict[str, str] = {}
    for key, value in tags:
        found.setdefault(spelled.setdefault(key.casefold(), key), []).append(value)
    return found


def _flat(key: str) -> str:
    return key.casefold()


def _free_name(key: str, system: str) -> str | None:
    """The free-text name of a key, upper case."""

    if system == "id3":
        return key[5:].upper() if key.startswith("TXXX:") else None
    if system == "mp4":
        return key[len(MP4_FREEFORM_PREFIX) :].upper() if key.startswith("----:") else None
    return key.upper()


def _own_value(key: str, system: str) -> bool:
    """What describes the copy's own sound or its encoding."""

    name = _free_name(key, system)
    if (name if name is not None else key.partition(":")[0]).casefold() in _ENCODER:
        return True
    if name == NOTE_FIELD:
        return True
    return stale_value(f"ID3:{key}" if name is None else f"APE:{name}") is not None


def _timed(key: str, values: Any, system: str) -> str | None:
    """What points to a moment in the song, in plain words."""

    name = _free_name(key, system)
    frame = key.partition(":")[0]
    if name is None and system == "id3" and frame in _TIMED:
        return _TIMED[frame][0]
    if name is not None and VORBIS_CHAPTER.fullmatch(name):
        return "chapters"
    if name in {"CUESHEET", "CUE SHEET", "CUE"}:
        return "a cue sheet"
    if (places := _dj_data(f"ID3:{key}" if name is None else f"APE:{name}")) is not None:
        return places
    if (name or frame).upper() in _LYRICS:
        texts = [str(getattr(values, "text", values))] if system == "id3" else map(str, values)
        if frame == "SYLT" or any(last_lyric_time(text) is not None for text in texts):
            return "timed lyrics"
    return None


def _user_name(key: str, system: str) -> str | None:
    name = _free_name(key, system)
    if name is not None:
        return _USER.get(name)
    return _USER_FRAMES.get(key.partition(":")[0]) if system == "id3" else None


# -- another format --------------------------------------------------------------------------------


def _merged(
    planned: ConversionTags, own: ConversionTags, *, keep_own: bool, cut: bool
) -> ConversionTags:
    """What the copy should hold: the original's fields, and what is the copy's own."""

    fields = {name: values for name, values in planned.fields.items() if name != _NOTE}
    if _NOTE in own.fields:
        fields[_NOTE] = own.fields[_NOTE]
    if cut and any(last_lyric_time(text) is not None for text in fields.get("lyrics", ())):
        fields.pop("lyrics")
        if "lyrics" in own.fields:
            fields["lyrics"] = own.fields["lyrics"]
    identifiers, cover, chapters = planned.musicbrainz, planned.cover, planned.chapters
    if keep_own:
        fields = {**own.fields, **fields}
        for name in _PLAYS:
            if name in own.fields:
                fields[name] = own.fields[name]
        identifiers = _both(planned.musicbrainz, own.musicbrainz)
        cover, chapters = cover or own.cover, chapters or own.chapters
    return replace(planned, fields=fields, musicbrainz=identifiers, cover=cover, chapters=chapters)


def _both(first: MusicBrainzTags | None, second: MusicBrainzTags | None) -> MusicBrainzTags | None:
    if first is None or second is None:
        return first or second
    found = {name: second.value(name) for name in second.managed_fields()}
    found |= {name: first.value(name) for name in first.managed_fields()}
    return MusicBrainzTags.from_changes(
        {name: tuple(values) for name, values in found.items() if values}
    )


def _same_picture(own: EmbeddedArtworkPreview, other: EmbeddedArtworkPreview | None) -> bool:
    """Whether the copy's cover is the original's, only smaller or in another picture format."""

    if other is None or own.data == other.data:
        return False
    with Image.open(BytesIO(own.data)) as small, Image.open(BytesIO(other.data)) as large:
        if small.width > large.width or small.height > large.height:
            return False
        shapes = small.width * large.height, large.width * small.height
        if abs(shapes[0] - shapes[1]) > 0.02 * max(shapes):
            return False
        first, second = (
            picture.convert("RGB").resize(_COMPARED, Image.Resampling.BOX)
            for picture in (small, large)
        )
    apart = ImageStat.Stat(ImageChops.difference(first, second)).mean
    return max(apart) <= _SAME_COLOR


def _take_fields(
    media: Any,
    system: str,
    planned: ConversionTags,
    *,
    chapters: bool,
) -> None:
    tags = media.tags
    for key in [str(key) for key in dict.fromkeys(tags.keys())]:
        if _field_name(key, system) is not None or field_of_key(key) is not None:
            del tags[key]
    if system == "id3":
        _write_id3(tags, planned.fields)
    else:
        _write_keyed(tags, _MP4 if system == "mp4" else _VORBIS, planned.fields, system)
    if planned.musicbrainz is not None:
        apply: dict[str, Callable[[Any, MusicBrainzTags], None]] = {
            "id3": apply_id3_musicbrainz,
            "mp4": apply_mp4_musicbrainz,
            "vorbis": apply_vorbis_musicbrainz,
        }
        apply[system](tags, planned.musicbrainz)
    if planned.cover is not None:
        _write_cover(media, tags, system, planned.cover)
    elif system == "id3":
        tags.delall("APIC")
    elif system == "mp4":
        tags.pop("covr", None)
    elif isinstance(media, FLAC):
        cast(Any, media).clear_pictures()
    elif _PICTURE in tags:
        del tags[_PICTURE]
    if chapters and system != "mp4" and UNREADABLE not in planned.unmapped:
        put_in_tags(tags, planned.chapters, length_ms=round(media.info.length * 1000))


def _field_name(key: str, system: str) -> str | None:
    """The field a key of the copy holds, by the names conversion knows."""

    name = _free_name(key, system)
    if name in _USER:
        return _USER[name]
    if system == "id3":
        if name is not None:
            return _ID3.get(f"TXXX:{name}") or _ALSO["id3"].get(f"TXXX:{name}")
        frame, _, rest = key.partition(":")
        if frame == "COMM" and rest.casefold().startswith("itun"):
            return None
        return _ID3.get(frame) or _USER_FRAMES.get(frame)
    if system == "mp4":
        return _MP4.get(key) or _MP4_FREE.get(key.casefold())
    flat = key.upper().replace(" ", "")
    if flat in _TOTALS:
        return "track" if flat in {"TRACKTOTAL", "TOTALTRACKS"} else "disc"
    return _VORBIS.get(flat) or _ALSO["vorbis"].get(flat)


# -- what changed ----------------------------------------------------------------------------------


def _state(media: Any, system: str) -> dict[str, tuple[str, str]]:
    """Each value of the tags by its key: its plain name and what it holds. Pictures by what they
    show: their description is the program's that wrote them."""

    found: dict[str, tuple[str, str]] = {}
    pictures: list[Any] = list(media.pictures) if isinstance(media, FLAC) else []
    for key, value in _all(media.tags).items():
        if system == "id3" and key.startswith("APIC"):
            pictures.append(value)
            continue
        if system == "vorbis" and _flat(key) == _PICTURE:
            pictures += [_stored_picture(text) for text in value]
            continue
        if system == "mp4" and key.startswith("----:"):
            value = [(bytes(it), int(getattr(it, "dataformat", 1))) for it in value]
        found[_flat(key)] = (_plain_name(key, system), _digest(repr(value).encode()))
    for picture in pictures:
        shown = picture if isinstance(picture, str) else _digest(picture.data)
        found[f"picture {getattr(picture, 'type', '')} {shown}"] = ("cover", shown)
    return found


def _stored_picture(text: str) -> Any:
    """A picture in Ogg's tags, or its text when it can't be read."""

    try:
        return cast(Any, Picture)(base64.b64decode(text))
    except (MutagenError, ValueError, TypeError):
        return text


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _plain_name(key: str, system: str) -> str:
    if (name := _field_name(key, system)) is not None:
        return name
    if (identifier := field_of_key(key)) is not None:
        return f"MusicBrainz {identifier.replace('_', ' ')}"
    lowered = key.casefold()
    if lowered.startswith("apic") or lowered in {"covr", _PICTURE}:
        return "cover"
    if lowered.startswith(("chap:", "ctoc:")) or VORBIS_CHAPTER.fullmatch(key.upper()):
        return "chapters"
    return _free_name(key, system) or key.partition(":")[0]


def _names(
    before: dict[str, tuple[str, str]], after: dict[str, tuple[str, str]]
) -> tuple[str, ...]:
    changed = {key for key in {*before, *after} if before.get(key) != after.get(key)}
    return tuple(sorted({(after.get(key) or before[key])[0] for key in changed}))


__all__ = ["Followed", "TagsNotFollowed", "can_follow", "follow_tags"]
