"""Give a newly encoded file every tag of the song it was made from, in the same format (0.9.11).

A song that keeps its format keeps all of its tags, also those that another format has no place
for. Only values that describe the old encoding go: its length, seek tables, gapless and loudness
values. ``format_conversion_tags`` does this for a new format, field by field.
"""

from __future__ import annotations

import os
import shutil
import struct
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any, BinaryIO, Final, cast

from mutagen import File as MutagenFile
from mutagen.mp4 import MP4
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis

from beatneat.audio import tag_preservation
from beatneat.audio.backup_audio import build_replacement_mp3
from beatneat.audio.flac_rebuild import carry_flac_metadata, read_flac_blocks
from beatneat.audio.format_conversion_tags import _set_free_text, _tag_system
from beatneat.audio.pcm_trim import _copy
from beatneat.audio.trim_tags import apply_changes, plan_changes, scope_of, stale_value
from beatneat.domain.loudness import TAG_NAMES
from beatneat.media_reads import read_song_bytes

_OGG: Final[Mapping[str, Any]] = {".ogg": OggVorbis, ".opus": OggOpus}
_ID3_AND_FLAC: Final = frozenset({".mp3", ".flac", ".wav", ".wave", ".aif", ".aiff"})
# What describes the samples of a WAV or AIFF: the new file has its own, or needs none.
_OWN_CHUNKS: Final = frozenset({b"fmt ", b"fact", b"data", b"COMM", b"SSND", b"FVER"})
_OLD_CHUNKS: Final = frozenset({b"JUNK", b"junk", b"PAD ", b"FLLR", b"PEAK", b"levl"})
_PLACES: Final = frozenset({b"cue ", b"smpl", b"plst", b"MARK", b"INST"})
_NOT_TAGS: Final = ("MP4:udta/", "MP4:meta/", "FLAC:SEEKTABLE")
_CUE_SHEET_BLOCK: Final = 5
_LARGEST: Final = 0xFFFF_FFFF
CARRIED_SUFFIXES: Final = frozenset({*_ID3_AND_FLAC, *_OGG, ".m4a"})


def places_inside(source: Path) -> str | None:
    """What inside the file names places in its samples, in plain words. None: nothing does."""

    suffix = source.suffix.casefold()
    if suffix == ".flac":
        found = any(code == _CUE_SHEET_BLOCK for code, _content in read_flac_blocks(source))
        return "cue sheet" if found else None
    if suffix in {".wav", ".wave", ".aif", ".aiff"}:
        with source.open("rb") as stream:
            names = {name for name, _start, _size in _parts(stream, _order(suffix))}
        return "markers" if names & _PLACES else None
    return None


def carry_whole_tags(source: Path, stage: Path, *, milliseconds: int) -> None:
    """Write every tag, picture and note of ``source`` into ``stage``, read them back, and leave
    out what was true for the old encoding only. ``milliseconds``: the length of the new file."""

    suffix = source.suffix.casefold()
    if suffix not in CARRIED_SUFFIXES or stage.suffix.casefold() != suffix:
        raise ValueError("Only a file of the same format can take over all tags.")
    before = tag_preservation.capture(source)
    changes = plan_changes(before.items, milliseconds)
    scope = scope_of(changes)
    if suffix == ".mp3":
        stage.write_bytes(build_replacement_mp3(read_song_bytes(source), read_song_bytes(stage)))
    elif suffix == ".flac":
        carry_flac_metadata(source, stage)
    elif suffix == ".m4a":
        scope = _without(_carry_mp4(source, stage))
    elif suffix in _OGG:
        scope = _without(_carry_ogg(source, stage, _OGG[suffix]))
    else:
        _carry_chunks(source, stage, suffix)
    if suffix in _ID3_AND_FLAC:
        apply_changes(stage, suffix, changes, milliseconds)
    after = tag_preservation.capture(stage)
    tag_preservation.require_preserved(
        _comparable(before), _comparable(after), scope, label="new file"
    )


def set_loudness(stage: Path, values: Mapping[str, str]) -> None:
    """Exactly these loudness tags, whatever was there before."""

    media = MutagenFile(stage)
    if media is None:
        raise ValueError("The new file uses an unsupported tag container.")
    if media.tags is None:
        if not values:
            return
        media.add_tags()
    tags, system = media.tags, _tag_system(stage, media)
    old = [key for key in _keys(tags) if _loudness_name(str(key), system) is not None]
    for key in old:
        del tags[key]
    for name, value in values.items():
        _set_free_text(tags, system, name, (value,))
    if old or values:
        media.save()
    if loudness_of(stage) != dict(values):
        raise ValueError("The loudness tags of the new file did not read back.")


def loudness_of(path: Path) -> dict[str, str]:
    """The loudness tags of a file by their plain names."""

    media = MutagenFile(path)
    tags = getattr(media, "tags", None)
    if tags is None:
        return {}
    system, found = _tag_system(path, media), dict[str, str]()
    for key in _keys(tags):
        name = _loudness_name(str(key), system)
        if name is not None:
            found[name] = _first_text(tags[key])
    return found


def _keys(tags: Any) -> list[str]:
    return list(dict.fromkeys(str(key) for key in tags.keys()))  # noqa: SIM118 (Vorbis is a list)


def _loudness_name(key: str, system: str) -> str | None:
    if system == "id3":
        name = key.removeprefix("TXXX:") if key.startswith("TXXX:") else ""
    elif system == "mp4":
        name = key.rpartition(":")[2] if key.startswith("----:") else ""
    else:
        name = key
    return name.upper() if name.upper() in TAG_NAMES else None


def _first_text(value: Any) -> str:
    first = value.text[0] if hasattr(value, "text") else value[0]
    return bytes(first).decode("utf-8") if isinstance(first, bytes) else str(first)


def _carry_mp4(source: Path, stage: Path) -> list[str]:
    tags = cast(Any, MP4)(source).tags
    if tags is None:
        return []
    old = [key for key in tags if _is_old(key.rpartition(":")[2])]
    for key in old:
        del tags[key]
    media = cast(Any, MP4)(stage)
    media.tags = tags
    media.save()
    return [f"MP4:{key}" for key in old]


def _carry_ogg(source: Path, stage: Path, kind: Any) -> list[str]:
    media, found = kind(stage), list(kind(source).tags)
    prefix = "OGG:OPUS" if kind is OggOpus else "OGG:VORBIS"
    media.tags.clear()
    media.tags.extend((key, value) for key, value in found if not _is_old(key))
    media.save()
    return [f"{prefix}:{key}" for key, _value in found if _is_old(key)]


def _is_old(name: str) -> bool:
    """Whether a value of this name was measured over the old encoding."""

    return stale_value(f"APE:{name}") is not None


def _without(keys: Iterable[str]) -> tag_preservation.WriteScope:
    return tag_preservation.WriteScope(
        frozenset(f"key:{key}" for key in keys), "new file", keep_malformed=True
    )


def joined_file(stage: Path) -> Path:
    """Where the parts of a new WAV or AIFF and of its original come together. The file takes the
    place of ``stage`` when it is whole; a program that stops before leaves it."""

    return stage.with_name(f"{stage.stem}.joined{stage.suffix}")


def _carry_chunks(source: Path, stage: Path, suffix: str) -> None:
    """The samples of the new WAV or AIFF with every other part of the song's file."""

    order, joined = _order(suffix), joined_file(stage)
    try:
        with stage.open("rb") as own, source.open("rb") as other, joined.open("xb") as writer:
            writer.write(own.read(12))
            for reader, own_parts in ((own, True), (other, False)):
                for name, start, length in list(_parts(reader, order)):
                    if name in _OLD_CHUNKS or (name in _OWN_CHUNKS) != own_parts:
                        continue
                    _copy(reader, writer, start, 8 + length)
                    writer.write(b"\0" * (length & 1))
            size = writer.tell() - 8
            if size > _LARGEST:
                raise ValueError("The new file is too large for its format.")
            writer.seek(4)
            writer.write(struct.pack(f"{order}I", size))
        shutil.copystat(stage, joined)
        os.replace(joined, stage)
    finally:
        joined.unlink(missing_ok=True)


def _parts(stream: BinaryIO, order: str) -> Iterator[tuple[bytes, int, int]]:
    """Each part of a WAV or AIFF: its name, where it starts and how much it holds. What stands
    after a part that is said to be larger than the file can't be told, as in a player."""

    size, position = os.fstat(stream.fileno()).st_size, 12
    while position + 8 <= size:
        stream.seek(position)
        name, length = struct.unpack(f"{order}4sI", stream.read(8))
        if position + 8 + length > size:
            return
        yield name, position, length
        position += 8 + length + (length & 1)


def _order(suffix: str) -> str:
    return "<" if suffix in {".wav", ".wave"} else ">"


def _comparable(found: tag_preservation.TagSnapshot) -> tag_preservation.TagSnapshot:
    """The tags without the name of the program that wrote the file, its seek table, and what an
    MP4 says beside its tags: chapters are told apart, and not carried here."""

    items = tuple(
        item
        for item in found.items
        if not item.key.endswith(":vendor") and not item.key.startswith(_NOT_TAGS)
    )
    return tag_preservation.TagSnapshot(found.tag_system, items, found.unreadable)


__all__ = [
    "CARRIED_SUFFIXES",
    "carry_whole_tags",
    "loudness_of",
    "places_inside",
    "set_loudness",
]
