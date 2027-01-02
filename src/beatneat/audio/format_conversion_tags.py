"""Map the tag data conversion can carry across ID3, Vorbis and MP4."""

from __future__ import annotations

import base64
from collections.abc import Mapping
from dataclasses import dataclass, replace
from io import BytesIO
from pathlib import Path
from typing import Any, Final, cast

from mutagen import File as MutagenFile
from mutagen.apev2 import APENoHeaderError, APETextValue, APEv2
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, COMM, ID3, TXXX, USLT, Frames, ID3NoHeaderError
from mutagen.mp4 import MP4, MP4Cover, MP4FreeForm
from PIL import Image

from beatneat.audio.chapters import (
    VORBIS_CHAPTER,
    chapters_in,
    put_in_tags,
)
from beatneat.audio.id3_reader import EmbeddedArtworkPreview
from beatneat.audio.lossless_codec import read_wav_info_tags
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.audio.mp4_chapters import write_mp4_chapters
from beatneat.audio.release_identity import (
    apply_id3_musicbrainz,
    apply_mp4_musicbrainz,
    apply_vorbis_musicbrainz,
    field_of_key,
    musicbrainz_identifiers_from_tags,
    musicbrainz_values_written,
)
from beatneat.audio.user_frames import id3_frames, mp4_frames, vorbis_frames
from beatneat.domain.chapters import (
    UNREADABLE,
    Chapter,
    ChapterForm,
    ChapterPreview,
    as_held,
    mp4_picture_bytes,
    not_kept,
    preview_chapters,
    same_marks,
)
from beatneat.domain.format_conversion import ConversionAudioPlan, ConversionTarget
from beatneat.domain.loudness import managed_name
from beatneat.domain.metadata import normalize_position
from beatneat.domain.release_identity import MusicBrainzTags
from beatneat.domain.sound_note import NOTE_FIELD
from beatneat.domain.tag_editor import validate_tag_date
from beatneat.domain.user_frames import MP4_FREEFORM_PREFIX, fmps_text

type Fields = dict[str, tuple[str, ...]]

_ID3: Final = {
    "TIT2": "title",
    "TPE1": "artist",
    "TPE2": "album artist",
    "TALB": "album",
    "TCON": "genre",
    "TDRC": "date",
    "TRCK": "track",
    "TPOS": "disc",
    "TCOM": "composer",
    "TPUB": "publisher",
    "MVNM": "movement name",
    "MVIN": "movement number",
    "TXXX:WORK": "work",
    "TXXX:PRODUCER": "producer",
    f"TXXX:{NOTE_FIELD}": "sound note",
    "COMM": "comment",
    "USLT": "lyrics",
    "TBPM": "bpm",
    "TKEY": "key",
    "TMOO": "mood",
    "TSRC": "isrc",
    "TCMP": "compilation",
    "TSOT": "title sort",
    "TSOP": "artist sort",
    "TSOA": "album sort",
    "TSO2": "album artist sort",
    "TSOC": "composer sort",
    "TIT1": "grouping",
    "TIT3": "subtitle",
    "TPE3": "conductor",
    "TPE4": "remixer",
    "TEXT": "lyricist",
    "TCOP": "copyright",
    "TLAN": "language",
    "TDOR": "original date",
    "TSST": "disc subtitle",
}
_VORBIS: Final = {
    "TITLE": "title",
    "ARTIST": "artist",
    "ALBUMARTIST": "album artist",
    "ALBUM": "album",
    "GENRE": "genre",
    "DATE": "date",
    "TRACKNUMBER": "track",
    "DISCNUMBER": "disc",
    "COMPOSER": "composer",
    "PUBLISHER": "publisher",
    "PRODUCER": "producer",
    NOTE_FIELD: "sound note",
    "WORK": "work",
    "MOVEMENTNAME": "movement name",
    "MOVEMENT": "movement number",
    "COMMENT": "comment",
    "LYRICS": "lyrics",
    "BPM": "bpm",
    "KEY": "key",
    "MOOD": "mood",
    "ISRC": "isrc",
    "COMPILATION": "compilation",
    "TITLESORT": "title sort",
    "ARTISTSORT": "artist sort",
    "ALBUMSORT": "album sort",
    "ALBUMARTISTSORT": "album artist sort",
    "COMPOSERSORT": "composer sort",
    "GROUPING": "grouping",
    "SUBTITLE": "subtitle",
    "CONDUCTOR": "conductor",
    "REMIXER": "remixer",
    "LYRICIST": "lyricist",
    "COPYRIGHT": "copyright",
    "LANGUAGE": "language",
    "ORIGINALDATE": "original date",
    "DISCSUBTITLE": "disc subtitle",
}
_MP4: Final = {
    "\N{COPYRIGHT SIGN}nam": "title",
    "\N{COPYRIGHT SIGN}ART": "artist",
    "aART": "album artist",
    "\N{COPYRIGHT SIGN}alb": "album",
    "\N{COPYRIGHT SIGN}gen": "genre",
    "\N{COPYRIGHT SIGN}day": "date",
    "trkn": "track",
    "disk": "disc",
    "\N{COPYRIGHT SIGN}wrt": "composer",
    f"{MP4_FREEFORM_PREFIX}PUBLISHER": "publisher",
    f"{MP4_FREEFORM_PREFIX}PRODUCER": "producer",
    f"{MP4_FREEFORM_PREFIX}{NOTE_FIELD}": "sound note",
    "\N{COPYRIGHT SIGN}wrk": "work",
    "\N{COPYRIGHT SIGN}mvn": "movement name",
    "\N{COPYRIGHT SIGN}mvi": "movement number",
    "\N{COPYRIGHT SIGN}cmt": "comment",
    "\N{COPYRIGHT SIGN}lyr": "lyrics",
    "tmpo": "bpm",
    f"{MP4_FREEFORM_PREFIX}initialkey": "key",
    f"{MP4_FREEFORM_PREFIX}MOOD": "mood",
    f"{MP4_FREEFORM_PREFIX}ISRC": "isrc",
    "cpil": "compilation",
    "sonm": "title sort",
    "soar": "artist sort",
    "soal": "album sort",
    "soaa": "album artist sort",
    "soco": "composer sort",
    "\N{COPYRIGHT SIGN}grp": "grouping",
    f"{MP4_FREEFORM_PREFIX}SUBTITLE": "subtitle",
    f"{MP4_FREEFORM_PREFIX}CONDUCTOR": "conductor",
    f"{MP4_FREEFORM_PREFIX}REMIXER": "remixer",
    f"{MP4_FREEFORM_PREFIX}LYRICIST": "lyricist",
    "cprt": "copyright",
    f"{MP4_FREEFORM_PREFIX}LANGUAGE": "language",
    f"{MP4_FREEFORM_PREFIX}ORIGINALDATE": "original date",
    f"{MP4_FREEFORM_PREFIX}DISCSUBTITLE": "disc subtitle",
}
# Other names that programs use. They count where the usual one isn't there.
_ALSO: Final[dict[str, dict[str, str]]] = {
    "id3": {"TXXX:MOOD": "mood", "TXXX:INITIALKEY": "key"},
    "vorbis": {"INITIALKEY": "key"},
    "mp4": {},
}
_MP4_FREE: Final = {
    key.casefold(): name for key, name in _MP4.items() if key.startswith(MP4_FREEFORM_PREFIX)
}
# What a field that stays behind is called, where its own name says nothing.
_LEFT: Final = {
    "itunnorm": "iTunes Sound Check value",
    "itunsmpb": "iTunes gapless playback value",
    "itunpgap": "iTunes gapless playback value",
    "pgap": "Gapless playback mark",
    "stik": "Kind of media",
    "rtng": "Explicit or clean mark",
    "desc": "Description",
    "tenc": "Encoded by",
    "tlen": "Length",
    "tmed": "Kind of medium",
    "tope": "Original artist",
    "tdrl": "Release date",
    "tipl": "People involved",
    "tmcl": "Musicians",
    "rva2": "Volume change",
    "mcdi": "CD table of contents",
    "geob": "Attached object",
    "priv": "Private data of a program",
    "ufid": "Identifier of a program",
    "wxxx": "Link",
}
_MAX_COVER: Final = 25_000_000
_IGNORED_KEYS: Final = frozenset(
    {
        "encoder",
        "tsse",
        "\N{COPYRIGHT SIGN}too",
        "metadata_block_picture",
        "covr",
        "fmps_rating",
        "fmps_playcount",
        "tracktotal",
        "totaltracks",
        "disctotal",
        "totaldiscs",
    }
)
_SINGLE_ID3: Final = {"comment", "lyrics"}
# How each format says its chapters. WAV and AIFF have no way that players know.
_CHAPTER_FORMS: Final = {
    ConversionTarget.MP3: ChapterForm.ID3,
    ConversionTarget.FLAC: ChapterForm.COMMENTS,
    ConversionTarget.OGG_VORBIS: ChapterForm.COMMENTS,
    ConversionTarget.OPUS: ChapterForm.COMMENTS,
    ConversionTarget.ALAC: ChapterForm.MP4,
    ConversionTarget.AAC: ChapterForm.MP4,
}
_NUMERIC_MP4: Final = {"movement number", "track", "disc"}
_MP4_MOST: Final = 65535
_DATES: Final = {"date": "Invalid date", "original date": "Invalid original date"}


@dataclass(frozen=True, slots=True)
class ConversionTags:
    fields: Fields
    musicbrainz: MusicBrainzTags | None
    cover: EmbeddedArtworkPreview | None
    unmapped: tuple[str, ...]
    loudness: Fields
    # 0.9.11: as the target can hold them.
    chapters: tuple[Chapter, ...] = ()
    source_picture_bytes: int = 0
    length_ms: int = 0

    def chapter_preview(
        self, path: Path, audio: ConversionAudioPlan, *, length_ms: int | None = None
    ) -> ChapterPreview:
        return preview_chapters(
            self.chapters,
            _CHAPTER_FORMS.get(audio.target),
            rate=audio.sample_rate_hz,
            length_ms=self.length_ms if length_ms is None else length_ms,
            from_mp3=path.suffix.casefold() == ".mp3",
            source_picture_bytes=self.source_picture_bytes,
        )

    def names(self) -> tuple[str, ...]:
        names = set(self.fields) | set(self.loudness)
        if self.chapters:
            names.add("chapters")
        if self.musicbrainz:
            names.update(
                f"MusicBrainz {key.replace('_', ' ')}" for key in self.musicbrainz.managed_fields()
            )
        if self.cover:
            names.add("front cover")
        return tuple(sorted(names))


def _shorten_tags(path: Path) -> Any:
    # Shorten itself has no tags. Read only a tag attached to this exact stream.
    try:
        return cast(Any, APEv2)(path)
    except APENoHeaderError:
        try:
            return cast(Any, ID3)(path)
        except ID3NoHeaderError:
            return None


def read_conversion_tags(
    path: Path, target: ConversionTarget, *, wav_info: Mapping[str, str] | None = None
) -> ConversionTags:
    """Read transferable values and the names of fields the chosen target will leave out."""
    shorten = path.suffix.casefold() == ".shn"
    media = None if shorten else MutagenFile(path)
    tags = _shorten_tags(path) if shorten else getattr(media, "tags", None)
    if media is None and path.suffix.casefold() in {".mka", ".mkv", ".webm"}:
        # 0.8.62: Matroska and WebM tags, read by BeatNeat's own reader as Vorbis comments.
        from beatneat.audio.matroska_media import conversion_comments

        tags = conversion_comments(path)
    system = "id3" if isinstance(tags, ID3) else _tag_system(path, media)
    fields: Fields = {}
    unmapped: set[str] = set()
    loudness: Fields = {}
    identifiers = None
    if tags is not None:
        identifiers = MusicBrainzTags.from_changes(
            {
                key: tuple(values)
                for key, values in musicbrainz_identifiers_from_tags(tags).document().items()
                if values
            }
        )
        _read_tag_fields(tags, system, fields, loudness, unmapped)
        _read_user_values(tags, system, fields, unmapped)
    if path.suffix.casefold() in {".wav", ".wave"}:
        info = read_wav_info_tags(path) if wav_info is None else wav_info
        _fill_from_info(info, fields, unmapped)
    for name, invalid in _DATES.items():
        try:
            for date in fields.get(name, ()):
                validate_tag_date(date)
        except ValueError:
            unmapped.add(f"{invalid} " + ", ".join(fields.pop(name)))
    for name in ("track", "disc"):
        if name not in fields:
            continue
        raw = fields[name][0]
        position, total = _parse_position(raw)
        if position is None:
            fields.pop(name)
            unmapped.add(f"{name.capitalize()} position {raw}")
        else:
            if "/" in raw and total is None:
                unmapped.add(f"{name.capitalize()} total in {raw}")
            fields[name] = (_position_text(position, total),)
    if target in {ConversionTarget.WAV, ConversionTarget.AIFF, ConversionTarget.MP3}:
        for name in _SINGLE_ID3:
            if len(fields.get(name, ())) > 1:
                unmapped.add(f"Additional {name}")
                fields[name] = fields[name][:1]
    if target in {ConversionTarget.ALAC, ConversionTarget.AAC} and "movement number" in fields:
        position, total = _parse_position(fields["movement number"][0])
        if total is not None:
            unmapped.add("Movement total")
        if position is None or position > _MP4_MOST:
            fields.pop("movement number")
            unmapped.add("Movement number")
        else:
            fields["movement number"] = (str(position),)
    if target in {ConversionTarget.ALAC, ConversionTarget.AAC} and "bpm" in fields:
        # MP4 stores one whole number.
        text = fields.pop("bpm")[0]
        try:
            bpm = float(text)
        except ValueError:
            bpm = 0.0
        if not 0.5 < bpm <= _MP4_MOST:
            unmapped.add(f"BPM {text}")
        else:
            fields["bpm"] = (str(round(bpm)),)
            if bpm != round(bpm):
                unmapped.add("Decimals of the BPM")
    chapters, source_pictures, length = _chapters(path, media, tags, target, unmapped)
    cover = _cover(path, tags)
    return ConversionTags(
        fields,
        identifiers,
        cover,
        tuple(sorted(unmapped)),
        loudness,
        chapters,
        source_pictures,
        length,
    )


def _chapters(
    path: Path, media: Any, tags: Any, target: ConversionTarget, unmapped: set[str]
) -> tuple[tuple[Chapter, ...], int, int]:
    """0.9.11: a file's chapters for ``target``, with what stays behind named in ``unmapped``."""

    if getattr(media, "cuesheet", None) is not None:
        unmapped.add("Cue sheet inside the file")
    try:
        in_file = chapters_in(path, media, tags)
    except ValueError:
        unmapped.add(UNREADABLE)
        return (), 0, 0
    if getattr(tags, "has_chapters", False):
        unmapped.add("Chapters (BeatNeat doesn't read them in this format)")
    if not (found := in_file.chapters):
        return (), 0, 0
    # An estimate based on the original ALAC file already includes its picture track.
    source_pictures = mp4_picture_bytes(found) if path.suffix.casefold() == ".m4a" else 0
    if (form := _CHAPTER_FORMS.get(target)) is None:
        unmapped.add(not_kept(len(found)))
        return (), source_pictures, 0
    info = getattr(media, "info", None)
    length = None if info is None else round(info.length * 1000)
    kept, left = as_held(found, form, length)
    unmapped.update((*in_file.more, *left))
    return kept, source_pictures, length or 0


def _fill_from_info(info: Mapping[str, str], fields: Fields, unmapped: set[str]) -> None:
    """ID3 takes precedence over the corresponding RIFF field, including comments."""
    keys = {
        "INAM": "title",
        "IART": "artist",
        "IPRD": "album",
        "IGNR": "genre",
        "ICRD": "date",
        "ICMT": "comment",
        "ITRK": "track",
        "IPRT": "track",
    }
    id3 = set(fields)
    for key, value in info.items():
        field = keys.get(key)
        if field is None:
            unmapped.add(f"WAV INFO {key} = {value}")
        elif field not in fields:
            fields[field] = (value,)
        elif fields[field] != (value,):
            preferred = "ID3" if field in id3 else "first WAV INFO"
            unmapped.add(
                f"WAV INFO {field} = {value} (using {preferred} {', '.join(fields[field])})"
            )


def write_conversion_tags(
    stage: Path,
    planned: ConversionTags,
    target: ConversionTarget,
    *,
    cover_max_dimension: int | None = None,
    loudness: Mapping[str, tuple[str, ...]] | None = None,
) -> None:
    """Write only a transaction-owned stage; read back all mapped fields and the cover."""
    media = MutagenFile(stage)
    if media is None:
        raise ValueError("The converted file uses an unsupported tag container.")
    if media.tags is None:
        media.add_tags()
    tags = media.tags
    if tags is None:
        raise ValueError("The converted file could not create tags.")
    system = _tag_system(stage, media)
    if system == "id3":
        _write_id3(tags, planned.fields)
    else:
        _write_keyed(tags, _MP4 if system == "mp4" else _VORBIS, planned.fields, system)
    if planned.musicbrainz is not None:
        {
            "id3": apply_id3_musicbrainz,
            "mp4": apply_mp4_musicbrainz,
            "vorbis": apply_vorbis_musicbrainz,
        }[system](tags, planned.musicbrainz)
    replaygain = planned.loudness if loudness is None else loudness
    for key, values in replaygain.items():
        _set_free_text(tags, system, key, values)
    cover = _sized_cover(planned.cover, system, cover_max_dimension)
    if cover is not None:
        _write_cover(media, tags, system, cover)
    if planned.chapters and system != "mp4":
        put_in_tags(tags, planned.chapters, length_ms=round(media.info.length * 1000))
    media.save()
    if planned.chapters and system == "mp4":
        # A cut can bring the end of the last one near to that of the song.
        length = round(media.info.length * 1000)
        held, _left = as_held(planned.chapters, ChapterForm.MP4, length)
        planned = replace(planned, chapters=write_mp4_chapters(stage, held))
    _verify_tags(stage, planned, target, replaygain, cover)


def verify_flac_tags(stage: Path, planned: ConversionTags) -> None:
    """Check every planned field again at the preset's final verification boundary."""
    _verify_tags(
        stage,
        planned,
        ConversionTarget.FLAC,
        planned.loudness,
        _sized_cover(planned.cover, "vorbis", None),
    )


def _verify_tags(
    stage: Path,
    planned: ConversionTags,
    target: ConversionTarget,
    replaygain: Mapping[str, tuple[str, ...]],
    cover: EmbeddedArtworkPreview | None,
) -> None:
    observed = read_conversion_tags(stage, target)
    tags = MutagenFile(stage).tags
    # A split can explicitly plan song zero. The regular reader treats zero as unknown.
    # Verify both raw Vorbis fields exactly without changing ordinary position handling.
    track = planned.fields.get("track")
    if target == ConversionTarget.FLAC and track and len(track) == 1 and track[0].startswith("0/"):
        total = track[0][2:]
        if (
            len(total) <= 2
            and total.isascii()
            and total.isdigit()
            and 0 < int(total) <= 99
            and tags.get("tracknumber") == ["0"]
            and tags.get("tracktotal") == [total]
        ):
            observed.fields["track"] = track
    if any(observed.fields.get(key) != values for key, values in planned.fields.items()):
        raise ValueError("The converted tags did not read back as planned.")
    if not musicbrainz_values_written(tags, planned.musicbrainz):
        raise ValueError("The converted MusicBrainz identifiers did not read back.")
    if not same_marks(observed.chapters, planned.chapters):
        raise ValueError("The converted chapters did not read back.")
    if observed.loudness != replaygain:
        raise ValueError("The converted loudness tags did not read back.")
    if cover is not None and (observed.cover is None or observed.cover.data != cover.data):
        raise ValueError("The converted front cover did not read back.")


def _tag_system(path: Path, media: Any) -> str:
    if isinstance(media, MP4):
        return "mp4"
    if isinstance(getattr(media, "tags", None), ID3) or path.suffix.casefold() in {
        ".wav",
        ".wave",
        ".aif",
        ".aiff",
        ".mp3",
        ".mp2",
    }:
        return "id3"
    return "vorbis"


def _read_tag_fields(
    tags: Any, system: str, fields: Fields, loudness: Fields, unmapped: set[str]
) -> None:
    keys = {"id3": _ID3, "mp4": _MP4, "vorbis": _VORBIS}[system]
    also: list[tuple[str, str, tuple[str, ...]]] = []
    for raw_key, value in tags.items():
        key = str(raw_key)
        if key.casefold() == "cover art (front)" and isinstance(tags, APEv2):
            continue
        if key.casefold() in _IGNORED_KEYS or field_of_key(key) is not None:
            continue
        if VORBIS_CHAPTER.fullmatch(key.upper()):
            continue
        if system == "id3":
            frame = str(value.FrameID)
            if frame in {"CHAP", "CTOC"}:
                continue
            if frame == "SYLT":
                unmapped.add("Timed lyrics (in an ID3 frame of their own)")
                continue
            if frame in {"APIC", "POPM", "PCNT"}:
                if frame == "APIC" and value.type != 3:
                    unmapped.add("Additional embedded picture")
                continue
            label = str(value.desc) if frame == "TXXX" else frame
            if frame == "COMM" and value.desc.casefold().startswith("itun"):
                # iTunes keeps its own values in comments. They are none.
                unmapped.add(_LEFT.get(value.desc.casefold(), f"iTunes value {value.desc}"))
                continue
            name = f"TXXX:{label.upper()}" if frame == "TXXX" else frame
            if frame in {"COMM", "USLT"} and (value.desc or value.lang != "eng"):
                unmapped.add("Comment or lyrics description and language")
            texts = _texts(getattr(value, "text", ()))
        else:
            free = key[len(MP4_FREEFORM_PREFIX) :] if key.startswith(MP4_FREEFORM_PREFIX) else key
            label = free
            name = key if system == "mp4" else key.upper().replace(" ", "")
            try:
                texts = _texts(value)
            except UnicodeDecodeError:
                unmapped.add(f"Unreadable {keys.get(name, 'tag value')}")
                continue
            if name in {"trkn", "disk"} and value:
                number, total = value[0]
                texts = (_position_text(number, total or None),) if number else ()
            if name == "tmpo":
                texts = tuple(text for text in texts if text != "0")
        gain = managed_name(label)
        if gain is not None:
            if texts and (gain not in loudness or label.upper() == gain):
                loudness[gain] = texts
            continue
        if label.casefold() in _IGNORED_KEYS:
            continue
        field = keys.get(name)
        if field is None and system == "mp4":
            field = _MP4_FREE.get(name.casefold())
        if field == "compilation":
            # Off is the same as not there.
            texts = ("1",) if texts and texts[0].casefold() in {"1", "true"} else ()
        if field and texts:
            if field in _SINGLE_ID3:
                fields[field] = (*fields.get(field, ()), *texts)
            else:
                fields[field] = texts
        elif field is None and name in _ALSO[system]:
            also.append((_ALSO[system][name], label, texts))
        elif field is None:
            plain = _LEFT.get(label.casefold())
            if plain is None and system == "id3" and not name.startswith("TXXX:"):
                plain = f"ID3 field {frame}"
            unmapped.add(plain or label)
    for field, label, texts in also:
        if texts and fields.setdefault(field, texts) != texts:
            unmapped.add(label)
    if system == "vorbis":
        for name in ("track", "disc"):
            total = tags.get(f"{name}total") or tags.get(f"total{name}s")
            if name in fields and total and "/" not in fields[name][0]:
                fields[name] = (f"{fields[name][0]}/{total[0]}",)


def _read_user_values(tags: Any, system: str, fields: Fields, unmapped: set[str]) -> None:
    read = {"id3": id3_frames, "mp4": mp4_frames, "vorbis": vorbis_frames}[system]
    frames = read(tags)
    ratings = {rating for frame in frames if (rating := frame.normalized) is not None}
    counts = {count for frame in frames if (count := frame.play_count) is not None}
    if len(ratings) == 1:
        # 0.9.11: a tag named RATING goes along as the usual one, so it doesn't stay behind.
        went = {
            frame.key.removeprefix(MP4_FREEFORM_PREFIX).removeprefix("TXXX:").casefold()
            for frame in frames
            if frame.normalized is not None and _holds_one(tags, frame.key)
        }
        unmapped.difference_update([name for name in unmapped if name.casefold() in went])
    if len(ratings) > 1:
        unmapped.add("Multiple distinct ratings")
    elif ratings:
        fields["rating"] = (fmps_text(next(iter(ratings))),)
    if len(counts) > 1:
        unmapped.add("Multiple distinct play counts")
    elif counts:
        fields["play count"] = (str(next(iter(counts))),)


def _holds_one(tags: Any, key: str) -> bool:
    """Whether a tag has one value only. Of several ratings in one tag, the first goes along."""

    value = tags.get(key)
    return len(set(_texts(getattr(value, "text", value)))) <= 1


def _texts(value: Any) -> tuple[str, ...]:
    if isinstance(value, APETextValue):
        value = list(cast(Any, value))
    items = value if isinstance(value, (tuple, list)) else (value,)
    return tuple(
        item.decode("utf-8") if isinstance(item, bytes) else str(item)
        for item in items
        if isinstance(item, (str, bytes, int)) or type(item).__name__ == "ID3TimeStamp"
    )


def _parse_position(value: str) -> tuple[int | None, int | None]:
    number, _, total = value.partition("/")
    try:
        return normalize_position(int(number.strip()), int(total.strip()) if total else None)
    except ValueError:
        return None, None


def _position_text(number: int, total: int | None) -> str:
    return f"{number}/{total}" if total is not None else str(number)


def _write_id3(tags: Any, fields: Fields) -> None:
    for key, name in _ID3.items():
        values = fields.get(name)
        if not values:
            continue
        if key.startswith("TXXX:"):
            _set_free_text(tags, "id3", key[5:], values)
        elif key == "COMM":
            tags.add(cast(Any, COMM)(encoding=3, lang="eng", desc="", text=list(values)))
        elif key == "USLT":
            tags.add(cast(Any, USLT)(encoding=3, lang="eng", desc="", text=values[0]))
        else:
            tags.add(Frames[key](encoding=3, text=list(values)))
    _write_user_values(tags, fields, "id3")


def _write_keyed(tags: Any, keys: Mapping[str, str], fields: Fields, system: str) -> None:
    for key, name in keys.items():
        values = fields.get(name)
        if not values:
            continue
        if system == "mp4" and name in _NUMERIC_MP4:
            number, total = _parse_position(values[0])
            if number is None:
                raise ValueError(f"The {name} cannot be carried to this file.")
            tags[key] = [number] if name == "movement number" else [(number, total or 0)]
        elif system == "mp4" and name in {"bpm", "compilation"}:
            tags[key] = [int(values[0])] if name == "bpm" else True
        elif system == "vorbis" and name in {"track", "disc"}:
            number_text, _, total_text = values[0].partition("/")
            tags[key] = [number_text]
            if total_text:
                tags[f"{name.upper()}TOTAL"] = [total_text]
        elif key.startswith(MP4_FREEFORM_PREFIX):
            _set_free_text(tags, system, key[len(MP4_FREEFORM_PREFIX) :], values)
        else:
            tags[key] = list(values)
    _write_user_values(tags, fields, system)


def _write_user_values(tags: Any, fields: Fields, system: str) -> None:
    for name, key in (("rating", "FMPS_Rating"), ("play count", "FMPS_Playcount")):
        if name in fields:
            _set_free_text(tags, system, key, fields[name])


def _set_free_text(tags: Any, system: str, name: str, values: tuple[str, ...]) -> None:
    if system == "id3":
        tags.add(cast(Any, TXXX)(encoding=3, desc=name, text=list(values)))
    elif system == "mp4":
        tags[f"{MP4_FREEFORM_PREFIX}{name}"] = [
            cast(Any, MP4FreeForm)(value.encode("utf-8")) for value in values
        ]
    else:
        tags[name] = list(values)


def _cover(path: Path, tags: Any) -> EmbeddedArtworkPreview | None:
    if isinstance(tags, ID3):
        covers = [frame for frame in cast(Any, tags).getall("APIC") if frame.type == 3]
        if not covers:
            return None
        front = covers[0]
        if len(front.data) > _MAX_COVER:
            raise ValueError("The embedded cover is too large to carry safely.")
        return EmbeddedArtworkPreview(front.data, front.mime, front.desc)
    if path.suffix.casefold() == ".shn":
        if tags is None or "Cover Art (Front)" not in tags:
            return None
        from beatneat.audio.ape_media import _split_cover
        from beatneat.audio.tag_support import verified_image_type

        description, data = _split_cover(tags["Cover Art (Front)"])
        return EmbeddedArtworkPreview(
            data, verified_image_type(data, None, maximum_bytes=_MAX_COVER), description
        )
    try:
        return read_media_embedded_front_cover(path)
    except ID3NoHeaderError:
        return None


def _sized_cover(
    cover: EmbeddedArtworkPreview | None, system: str, limit: int | None
) -> EmbeddedArtworkPreview | None:
    if cover is None:
        return None
    with Image.open(BytesIO(cover.data)) as image:
        width, height = image.size
        if min(width, height) < 1 or max(width, height) > 16_384 or width * height > 40_000_000:
            raise ValueError("The embedded cover exceeds the safe decoded size.")
        image.load()
        supported = image.format in {"PNG", "JPEG"} or (image.format == "WEBP" and system != "mp4")
        if supported and (limit is None or max(image.size) <= limit):
            mime = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}[
                str(image.format)
            ]
            return EmbeddedArtworkPreview(cover.data, mime, cover.description)
        if limit is not None:
            image.thumbnail((limit, limit), Image.Resampling.LANCZOS)
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        if buffer.tell() > _MAX_COVER:
            raise ValueError("The converted cover is too large to embed safely.")
        return EmbeddedArtworkPreview(buffer.getvalue(), "image/png", cover.description)


def _write_cover(media: Any, tags: Any, system: str, cover: EmbeddedArtworkPreview) -> None:
    if system == "id3":
        tags.delall("APIC")
        tags.add(
            cast(Any, APIC)(
                encoding=3, mime=cover.mime_type, type=3, desc=cover.description, data=cover.data
            )
        )
    elif system == "mp4":
        kind = MP4Cover.FORMAT_PNG if cover.mime_type == "image/png" else MP4Cover.FORMAT_JPEG
        tags["covr"] = [cast(Any, MP4Cover)(cover.data, imageformat=kind)]
    else:
        picture = cast(Any, Picture)()
        picture.type = 3
        picture.mime = cover.mime_type
        picture.desc = cover.description
        picture.data = cover.data
        with Image.open(BytesIO(cover.data)) as image:
            picture.width, picture.height = image.size
        if isinstance(media, FLAC):
            cast(Any, media).clear_pictures()
            cast(Any, media).add_picture(picture)
        else:
            tags["metadata_block_picture"] = [base64.b64encode(picture.write()).decode("ascii")]
