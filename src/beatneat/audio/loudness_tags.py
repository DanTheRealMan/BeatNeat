"""Read or stage the managed loudness tags while preserving other values."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

from mutagen import MutagenError

from beatneat.audio import song_artists, tag_preservation
from beatneat.audio.formats import MediaFormat, media_backend, media_format_for_path
from beatneat.audio.id3_writer import (
    ID3WriteError,
    _load_tags_for_rewrite,
    _safe_output_version,
    _stored_tag_bytes,
    discard_partial_copy,
    keep_empty_text_frames,
    keep_unparsed_frames,
    require_id3_writable,
    staging_os_error,
    store_values_exactly,
)
from beatneat.audio.media import media_audio_payload_digest
from beatneat.audio.tag_preservation import TagSnapshot, WriteScope
from beatneat.domain.loudness import (
    ALBUM_MEMBERSHIP,
    LEGACY_MEMBERSHIP,
    R128_TAGS,
    TAG_NAMES,
    LoudnessTags,
    managed_name,
)
from beatneat.media_reads import read_slot

_MP4_PREFIX = "----:com.apple.iTunes:"
_MP4_HANDLER = "MP4:meta/hdlr"
_MP4_HANDLER_DATA = b"\x00" * 8 + b"mdirappl" + b"\x00" * 9
_MP4_DEFAULT_HANDLER = json.dumps(
    {"sha256": hashlib.sha256(_MP4_HANDLER_DATA).hexdigest(), "size": len(_MP4_HANDLER_DATA)},
    separators=(",", ":"),
)
_SNAPSHOT_PREFIXES = (
    "ID3:TXXX:",
    "FLAC:VORBIS:",
    "OGG:VORBIS:",
    "OGG:OPUS:",
    f"MP4:{_MP4_PREFIX}",
    "APE:",
    "ASF:",
)
_WRITABLE_FORMATS = frozenset({"mp3", "mp2", "mp4", "flac", "ogg", "opus", "ape", "wma"})


def replaygain_write_format(path: Path) -> MediaFormat | None:
    """Return the format only when the narrow ReplayGain writer supports it."""
    media_format = media_format_for_path(path)
    return (
        media_format if media_format is not None and media_format.key in _WRITABLE_FORMATS else None
    )


def _name_from_key(key: str) -> str | None:
    for prefix in _SNAPSHOT_PREFIXES:
        if key.startswith(prefix):
            return managed_name(key[len(prefix) :])
    return None


def read_loudness_tags(
    path: Path, snapshot: TagSnapshot | None = None, *, include_r128: bool = False
) -> dict[str, tuple[str, ...]]:
    """Read ReplayGain and optionally R128, retaining duplicates and malformed values."""
    if snapshot is None:
        snapshot = tag_preservation.capture(path)
    found: dict[str, list[str]] = {}
    for item in snapshot.items:
        name = _name_from_key(item.key)
        if name is not None and (include_r128 or name not in R128_TAGS):
            found.setdefault(name, []).extend(tag_preservation.item_texts(item.value) or [""])
    return {name: tuple(values) for name, values in found.items()}


def apply_id3_levels(tags: Any, values: Mapping[str, str], names: frozenset[str]) -> None:
    from mutagen.id3 import TXXX

    for key in list(tags):
        if key.startswith("TXXX:") and key[5:].upper() in names:
            del tags[key]
    for name, value in values.items():
        tags.add(cast(Any, TXXX)(encoding=0, desc=name, text=[value]))


def apply_container_levels(
    tags: Any, format_key: str, values: Mapping[str, str], names: frozenset[str]
) -> None:
    if format_key == "mp4":
        from mutagen.mp4 import MP4FreeForm

        for key in list(tags.keys()):
            if key.startswith(_MP4_PREFIX) and key[len(_MP4_PREFIX) :].upper() in names:
                del tags[key]
        for name, value in values.items():
            tags[f"{_MP4_PREFIX}{name}"] = [cast(Any, MP4FreeForm)(value.encode("utf-8"))]
    else:
        for key in list(tags.keys()):
            if key.upper() in names:
                del tags[key]
        for name, value in values.items():
            tags[name] = value if format_key == "ape" else [value]


def _write_id3(
    path: Path,
    values: Mapping[str, str],
    names: frozenset[str],
    scope: WriteScope,
    keep_artist_list_version: bool,
) -> None:
    tags = _load_tags_for_rewrite(path)
    song_artists.keep_id3_version(tags, keep_artist_list_version)
    stored = _stored_tag_bytes(path)
    keep_unparsed_frames(tags, stored, scope)
    keep_empty_text_frames(tags, stored, scope)
    apply_id3_levels(tags, values, names)
    version = _safe_output_version(tags)
    store_values_exactly(tags, version)
    trailer = tag_preservation.id3v1_trailer(path, strict=True)
    tags.save(path, v1=0, v2_version=version, v23_sep=None)
    if trailer is not None:
        with path.open("ab") as stream:
            stream.write(trailer)


def _load_audio(path: Path, format_key: str) -> Any:
    from mutagen.asf import ASF
    from mutagen.flac import FLAC
    from mutagen.monkeysaudio import MonkeysAudio
    from mutagen.mp4 import MP4
    from mutagen.oggopus import OggOpus
    from mutagen.oggvorbis import OggVorbis

    factory = {
        "flac": FLAC,
        "ogg": OggVorbis,
        "opus": OggOpus,
        "mp4": MP4,
        "wma": ASF,
        "ape": MonkeysAudio,
    }[format_key]
    return cast(Any, factory)(path)


def _write_container(
    path: Path, format_key: str, values: Mapping[str, str], names: frozenset[str]
) -> None:
    audio = _load_audio(path, format_key)
    if audio.tags is None:
        audio.add_tags()
    tags = audio.tags
    apply_container_levels(tags, format_key, values, names)

    if format_key == "ape":
        from beatneat.audio.ape_media import _save_keeping_id3v1

        _save_keeping_id3v1(audio, path)
    else:
        audio.save(path)


def stage_loudness_copy(
    source: Path,
    destination: Path,
    tags: LoudnessTags | None,
    *,
    clear: frozenset[str] = frozenset(),
    source_snapshot: TagSnapshot | None = None,
    keep_artist_list_version: bool = False,
) -> Path:
    """Stage verified loudness changes. A supplied value replaces a clear of the same name."""
    if not isinstance(clear, frozenset) or not clear <= TAG_NAMES:
        raise ID3WriteError("Only managed loudness fields can be cleared.")
    values = {} if tags is None else tags.document()
    names = frozenset(values) | clear
    if ALBUM_MEMBERSHIP in names:
        names = names | {LEGACY_MEMBERSHIP}
    if not names:
        raise ID3WriteError("Choose managed loudness fields to write or clear.")
    media_format = replaygain_write_format(source)
    if media_format is None:
        raise ID3WriteError("The file format does not support ReplayGain tags.")
    if media_format.key != "opus" and any(name in values for name in R128_TAGS):
        raise ID3WriteError("R128 gain tags can be written to Ogg Opus audio.")
    created = False
    try:
        id3 = media_format.tag_system == "id3"
        if id3:
            require_id3_writable(source)
        elif (require_writable := media_backend(media_format).require_writable) is not None:
            require_writable(source)

        before = source_snapshot or tag_preservation.capture(source)
        touched = {f"key:{item.key}" for item in before.items if _name_from_key(item.key) in names}
        allowed = set(touched)
        # Include the canonical keys the stage may add; aliases are recognized above.
        allowed.update(f"key:{prefix}{name}" for prefix in _SNAPSHOT_PREFIXES for name in values)
        scope = WriteScope(frozenset(allowed), kind="loudness tags", keep_malformed=True)
        digest = media_audio_payload_digest(source)
        keeps_id3v1 = id3 or media_format.key == "ape"
        trailer = tag_preservation.id3v1_trailer(source, strict=True) if keeps_id3v1 else None
        with read_slot(), source.open("rb") as reader, destination.open("xb") as writer:
            created = True
            shutil.copyfileobj(reader, writer)
        shutil.copystat(source, destination)
        if touched or values:
            if id3:
                _write_id3(destination, values, names, scope, keep_artist_list_version)
            else:
                _write_container(destination, media_format.key, values, names)
        if media_audio_payload_digest(destination) != digest:
            raise ID3WriteError("The staged loudness write changed the audio payload.")
        if keeps_id3v1 and tag_preservation.id3v1_trailer(destination, strict=True) != trailer:
            raise ID3WriteError("The staged loudness write changed the ID3v1 trailer.")
        after = tag_preservation.capture(destination)
        # Mutagen creates one standard handler when adding the first MP4 metadata list.
        # This permits its addition, never the replacement of an existing handler.
        if (
            media_format.key == "mp4"
            and not any(item.key == _MP4_HANDLER for item in before.items)
            and [item.value for item in after.items if item.key == _MP4_HANDLER]
            == [_MP4_DEFAULT_HANDLER]
        ):
            scope = WriteScope(
                scope.fields | {f"key:{_MP4_HANDLER}"}, scope.kind, keep_malformed=True
            )
        tag_preservation.require_preserved(before, after, scope, label=media_format.label)
        actual = read_loudness_tags(destination, after, include_r128=True)
        if any(actual.get(name) != (value,) for name, value in values.items()) or any(
            name in actual for name in clear if name not in values
        ):
            raise ID3WriteError(
                "The staged loudness write did not preserve the exact planned values."
            )
    except Exception as exc:
        if created:
            discard_partial_copy(destination)
        if isinstance(exc, ID3WriteError):
            raise
        if isinstance(exc, OSError) and not isinstance(exc, MutagenError):
            raise staging_os_error(exc, media_format.label) from exc
        raise ID3WriteError("The loudness tags could not be staged and verified.") from exc
    return destination
