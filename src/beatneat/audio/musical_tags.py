"""Read native musical tags and write them only to a verified exclusive stage."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Callable, Mapping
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
    mp3_audio_payload_digest,
    require_id3_writable,
    staging_os_error,
    store_values_exactly,
)
from beatneat.audio.tag_preservation import TagSnapshot, WriteScope
from beatneat.domain.musical_tag_values import Mood, MusicalTagValues
from beatneat.media_reads import read_slot

_MP4_INITIAL_KEY = "----:com.apple.iTunes:initialkey"
_MP4_MOOD = "----:com.apple.iTunes:MOOD"
_NATIVE_TAG_KEYS = {
    "mp3": {"bpm": "ID3:TBPM", "initial_key": "ID3:TKEY", "mood": "ID3:TMOO"},
    "mp4": {
        "bpm": "MP4:tmpo",
        "initial_key": f"MP4:{_MP4_INITIAL_KEY}",
        "mood": f"MP4:{_MP4_MOOD}",
    },
    "flac": {
        "bpm": "FLAC:VORBIS:BPM",
        "initial_key": "FLAC:VORBIS:KEY",
        "mood": "FLAC:VORBIS:MOOD",
    },
    "ogg": {"bpm": "OGG:VORBIS:BPM", "initial_key": "OGG:VORBIS:KEY", "mood": "OGG:VORBIS:MOOD"},
    "opus": {"bpm": "OGG:OPUS:BPM", "initial_key": "OGG:OPUS:KEY", "mood": "OGG:OPUS:MOOD"},
}
_FIELDS_BY_KEY = {
    key: field for format_keys in _NATIVE_TAG_KEYS.values() for field, key in format_keys.items()
}
_VORBIS_PREFIXES = ("FLAC:VORBIS:", "OGG:VORBIS:", "OGG:OPUS:")
_UNPARSED_PREFIXES = ("MP4:unparsed:", "ID3:unknown:")
_MP4_HANDLER = "MP4:meta/hdlr"
_MP4_HANDLER_PAYLOAD = b"\x00" * 8 + b"mdirappl" + b"\x00" * 9
_MP4_DEFAULT_HANDLER = json.dumps(
    {"sha256": hashlib.sha256(_MP4_HANDLER_PAYLOAD).hexdigest(), "size": len(_MP4_HANDLER_PAYLOAD)},
    separators=(",", ":"),
)


def musical_tag_write_format(path: Path) -> MediaFormat | None:
    """Return the supported format named by the suffix. Writing also verifies its contents."""

    media_format = media_format_for_path(path)
    return (
        media_format if media_format is not None and media_format.key in _NATIVE_TAG_KEYS else None
    )


def _snapshot_field(key: str) -> str | None:
    if key.startswith(_VORBIS_PREFIXES):
        prefix, _, name = key.rpartition(":")
        key = f"{prefix}:{name.upper()}"
    if key.startswith(_UNPARSED_PREFIXES):
        system, _, name = key.split(":", 2)
        key = f"{system}:{name}"
    if key.casefold() in {
        "id3:txxx:mood",
        f"mp4:{_MP4_MOOD.casefold()}",
    } or key.casefold().startswith("id3:priv:wm/mood:"):
        return "mood"
    return _FIELDS_BY_KEY.get(key)


def read_musical_tags(
    path: Path, snapshot: TagSnapshot | None = None, *, include_mood: bool = False
) -> dict[str, tuple[str, ...]]:
    """Read native tempo and key, plus mood when requested, retaining unusable entries."""

    if snapshot is None:
        if musical_tag_write_format(path) is None:
            raise ID3WriteError("The file format has no supported musical tag reader.")
        snapshot = tag_preservation.capture(path)
    found: dict[str, list[str]] = {}
    for item in snapshot.items:
        field = _snapshot_field(item.key)
        if field is None or (field == "mood" and not include_mood):
            continue
        if item.key == "MP4:tmpo":
            decoded = json.loads(item.value)
            texts = [str(decoded)] if type(decoded) is int else []
        else:
            texts = tag_preservation.item_texts(item.value)
        found.setdefault(field, []).extend(texts or [""])
    for item in snapshot.unreadable:
        field = _snapshot_field(item.key)
        if field is not None and (field != "mood" or include_mood):
            found.setdefault(field, []).append("")
    return {field: tuple(values) for field, values in found.items()}


def mood_tag_is_empty(snapshot: TagSnapshot) -> bool:
    """Require known text or true absence, without mistaking malformed data for a blank tag."""

    def could_hide_mood(key: str) -> bool:
        frame = key.removeprefix("ID3:unknown:").removeprefix("ID3:")
        return _snapshot_field(key) == "mood" or frame in {"TXX", "TXXX", "PRIV"}

    if any(could_hide_mood(item.key) for item in snapshot.unreadable):
        return False
    for item in snapshot.items:
        if item.key.startswith(_UNPARSED_PREFIXES) and could_hide_mood(item.key):
            return False
        if _snapshot_field(item.key) == "mood":
            values = tag_preservation.item_texts(item.value)
            if not values or any(value.strip() for value in values):
                return False
    return True


def _write_id3(
    path: Path,
    values: Mapping[str, str],
    scope: WriteScope,
    trailer: bytes | None,
    keep_artist_list_version: bool,
) -> None:
    from mutagen.id3 import TBPM, TKEY, TMOO, TXXX

    tags = _load_tags_for_rewrite(path)
    song_artists.keep_id3_version(tags, keep_artist_list_version)
    stored = _stored_tag_bytes(path)
    keep_unparsed_frames(tags, stored, scope)
    keep_empty_text_frames(tags, stored, scope)
    for field, frame in (("bpm", TBPM), ("initial_key", TKEY)):
        if field in values:
            tags.add(cast(Any, frame)(encoding=0, text=[values[field]]))
    version = _safe_output_version(tags)
    if "mood" in values:
        if tags.version[1] == 4 and not tags.unknown_frames:
            version = 4
        for key in tuple(tags):
            if _snapshot_field(f"ID3:{key}") == "mood":
                del tags[key]
        if version == 4:
            tags.add(cast(Any, TMOO)(encoding=0, text=[values["mood"]]))
        else:
            tags.add(cast(Any, TXXX)(encoding=0, desc="MOOD", text=[values["mood"]]))
    store_values_exactly(tags, version)
    tags.save(path, v1=0, v2_version=version, v23_sep=None)
    if trailer is not None:
        with path.open("ab") as stream:
            stream.write(trailer)


def _write_container(path: Path, format_key: str, values: Mapping[str, str]) -> None:
    from mutagen.flac import FLAC
    from mutagen.mp4 import MP4, MP4FreeForm
    from mutagen.oggopus import OggOpus
    from mutagen.oggvorbis import OggVorbis

    factory = {"flac": FLAC, "ogg": OggVorbis, "opus": OggOpus, "mp4": MP4}[format_key]
    audio = cast(Any, factory)(path)
    if audio.tags is None:
        audio.add_tags()
    tags = audio.tags
    if tags is None:
        raise ID3WriteError("The staged file could not create a musical tag container.")
    if format_key == "mp4":
        if "bpm" in values:
            tags["tmpo"] = [int(values["bpm"])]
        if "initial_key" in values:
            tags[_MP4_INITIAL_KEY] = [cast(Any, MP4FreeForm)(values["initial_key"].encode("ascii"))]
        if "mood" in values:
            for key in tuple(tags):
                if _snapshot_field(f"MP4:{key}") == "mood":
                    del tags[key]
            tags[_MP4_MOOD] = [cast(Any, MP4FreeForm)(values["mood"].encode("ascii"))]
    else:
        for field, comment in (("bpm", "BPM"), ("initial_key", "KEY"), ("mood", "MOOD")):
            if field in values:
                tags[comment] = [values[field]]
    audio.save()


def _musical_scope(before: TagSnapshot, format_key: str, values: Mapping[str, str]) -> WriteScope:
    keys = {f"key:{_NATIVE_TAG_KEYS[format_key][field]}" for field in values}
    if "mood" in values:
        if not mood_tag_is_empty(before):
            raise ID3WriteError("The file already has a mood or the existing mood is unreadable.")
        if format_key == "mp3":
            keys.add("key:ID3:TXXX:MOOD")
    for item in before.items:
        if _snapshot_field(item.key) in values:
            if item.key.startswith(_UNPARSED_PREFIXES):
                raise ID3WriteError("An existing musical tag could not be read safely.")
            keys.add(f"key:{item.key}")
    if any(_snapshot_field(item.key) in values for item in before.unreadable):
        raise ID3WriteError("An existing musical tag could not be read safely.")
    return WriteScope(frozenset(keys), kind="musical tags", keep_malformed=True)


def stage_musical_tag_copy(
    source: Path,
    destination: Path,
    *,
    bpm: int | None = None,
    initial_key: str | None = None,
    mood: Mood | None = None,
    source_snapshot: TagSnapshot | None = None,
    keep_artist_list_version: bool = False,
) -> Path:
    """Copy and verify musical tags for the supplied fields, leaving the source untouched."""

    try:
        values = {
            field: str(value)
            for field, value in MusicalTagValues(bpm=bpm, initial_key=initial_key, mood=mood)
            .document()
            .items()
        }
    except ValueError as error:
        raise ID3WriteError(str(error)) from error
    media_format = musical_tag_write_format(source)
    if media_format is None:
        raise ID3WriteError("The file format does not support musical tag writes.")
    created = False
    try:
        id3 = media_format.key == "mp3"
        payload_digest: Callable[[Path], bytes]
        if id3:
            require_id3_writable(source)
            payload_digest = mp3_audio_payload_digest
        else:
            backend = media_backend(media_format)
            if backend.require_writable is None:
                raise ID3WriteError("The file format has no verified musical tag writer.")
            backend.require_writable(source)
            payload_digest = backend.audio_payload_digest
        before = source_snapshot or tag_preservation.capture(source)
        if before.tag_system != media_format.tag_system:
            raise ID3WriteError("The musical tag snapshot does not match the file format.")
        scope = _musical_scope(before, media_format.key, values)
        digest = payload_digest(source)
        trailer = tag_preservation.id3v1_trailer(source, strict=True) if id3 else None
        with read_slot(), source.open("rb") as reader, destination.open("xb") as writer:
            created = True
            shutil.copyfileobj(reader, writer)
        shutil.copystat(source, destination)
        if "mood" in values and not mood_tag_is_empty(
            tag_preservation.capture(destination, source.suffix)
        ):
            raise ID3WriteError("The file already has a mood or the existing mood is unreadable.")
        if id3:
            _write_id3(destination, values, scope, trailer, keep_artist_list_version)
        else:
            _write_container(destination, media_format.key, values)
        if payload_digest(destination) != digest:
            raise ID3WriteError("The staged musical tag write changed the audio payload.")
        if id3 and tag_preservation.id3v1_trailer(destination, strict=True) != trailer:
            raise ID3WriteError("The staged musical tag write changed the ID3v1 trailer.")
        after = tag_preservation.capture(destination, source.suffix)
        # Mutagen adds this standard handler only when it creates the MP4 tag list.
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
        actual = read_musical_tags(destination, after, include_mood="mood" in values)
        if any(actual.get(name) != (value,) for name, value in values.items()):
            raise ID3WriteError("The staged musical tags do not match the planned values.")
    except Exception as error:
        if created:
            discard_partial_copy(destination)
        if isinstance(error, ID3WriteError):
            raise
        if isinstance(error, OSError) and not isinstance(error, MutagenError):
            raise staging_os_error(error, media_format.label) from error
        raise ID3WriteError("The musical tags could not be staged and verified.") from error
    return destination
