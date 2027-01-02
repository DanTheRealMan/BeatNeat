"""Write the exact Inbox choices into a single new copy and check the complete result."""

from __future__ import annotations

import shutil
from collections.abc import Collection
from pathlib import Path
from typing import TYPE_CHECKING

from beatneat.audio import id3_writer as id3
from beatneat.audio import loudness_tags as gain
from beatneat.audio import song_artists
from beatneat.audio import tag_editor as editor
from beatneat.audio import tag_preservation as proof
from beatneat.audio.formats import MediaFormat, media_backend, media_format_for_path
from beatneat.audio.id3_writer import EmbeddedArtwork, ID3WriteError, ManagedID3Values
from beatneat.audio.media import media_audio_payload_digest
from beatneat.audio.musical_tags import mood_tag_is_empty
from beatneat.domain.inbox_write import InboxParts
from beatneat.domain.loudness import ALBUM_MEMBERSHIP, LEGACY_MEMBERSHIP, R128_TAGS
from beatneat.domain.tag_editor import TagPatch
from beatneat.media_reads import read_slot
from beatneat.ui import messages_inbox_write as messages

if TYPE_CHECKING:
    from beatneat.application.mutation_plan import ManifestArtwork


_MUSIC = {
    "asf": {"bpm": "WM/BeatsPerMinute", "initial_key": "WM/InitialKey", "mood": "WM/Mood"},
    "apev2": {"bpm": "BPM", "initial_key": "INITIALKEY", "mood": "MOOD"},
    "matroska": {"bpm": "BPM", "initial_key": "INITIAL_KEY", "mood": "MOOD"},
}
_CLASSICAL = {"work", "movement_number", "movement_name"}


def unsupported_parts(
    path: Path, parts: InboxParts, cover: ManifestArtwork | None
) -> tuple[str, ...]:
    """The same format limits govern the preview and a reloaded execution snapshot."""
    fmt = media_format_for_path(path)
    if fmt is None:
        raise ValueError("This format has no verified tag editor writer.")
    missing = []
    if parts.tags:
        editor.validate_tag_patch(parts.tags)
        for name, entries in parts.tags.fields:
            if (fmt.tag_system in {"asf", "matroska"} and name in _CLASSICAL) or (
                fmt.tag_system == "asf" and name == "artist" and len(entries) > 1
            ):
                missing.append(name)
    if parts.loudness and any(
        # The album mark goes beside either kind of gain.
        name != ALBUM_MEMBERSHIP and (name in R128_TAGS) != (fmt.key == "opus")
        for name, _ in parts.loudness.items
    ):
        missing.append("loudness")
    if cover is not None and (
        not fmt.accepts_artwork(cover.mime_type)
        or (
            fmt.key == "flac"
            and cover.byte_count + 32 + len(cover.mime_type) + len(cover.description.encode())
            >= 1 << 24
        )
    ):
        missing.append("cover")
    return tuple(missing)


def _split(
    parts: InboxParts, fmt: MediaFormat
) -> tuple[TagPatch | None, dict[str, tuple[str, ...]]]:
    """Separate native fields the ordinary tag editor does not write."""
    tags = dict(parts.tags.fields) if parts.tags else {}
    native = {
        key: tags.pop(name) for name, key in _MUSIC.get(fmt.tag_system, {}).items() if name in tags
    }
    return TagPatch.from_mapping(tags) if tags else None, native


def _own_name(key: str, system: str, names: Collection[str]) -> str | None:
    """Which of the format's own ``names`` a stored key holds, in any case and Matroska level."""
    prefix, _, name = key.partition(":")
    if system == "matroska":
        level, _, name = name.partition(":")
        if not level.isdecimal():
            return None
    elif prefix != {"asf": "ASF", "apev2": "APE"}.get(system):
        return None
    return next((own for own in names if own.casefold() == name.casefold()), None)


def _mood_is_empty(before: proof.TagSnapshot, system: str) -> bool:
    """The rule of the mood tool, also for the formats that only an Inbox write gives a mood."""
    own = _MUSIC.get(system, {}).get("mood")
    if own is None:
        return mood_tag_is_empty(before)
    if any(_own_name(item.key, system, (own,)) for item in before.unreadable):
        return False
    for item in before.items:
        if _own_name(item.key, system, (own,)):
            texts = proof.item_texts(item.value)
            if not texts or any(text.strip() for text in texts):
                return False
    return True


def occupied_musical_fields(path: Path) -> set[str]:
    """Unknown or unreadable values are never permission to replace a musical tag."""
    from beatneat.audio.musical_tags import read_musical_tags

    fmt = media_format_for_path(path)
    if fmt is None:
        return {"bpm", "initial_key", "mood"}
    snapshot = proof.capture(path)
    occupied = set(read_musical_tags(path, snapshot))
    if not _mood_is_empty(snapshot, fmt.tag_system):
        occupied.add("mood")
    for name, key in _MUSIC.get(fmt.tag_system, {}).items():
        if any(
            _own_name(item.key, fmt.tag_system, (key,))
            for item in (*snapshot.items, *snapshot.unreadable)
        ):
            occupied.add(name)
    return occupied


def _legacy_tags(path: Path, fmt: MediaFormat) -> object:
    """The older tags around an APEv2 file's sound, which no snapshot of its tags lists."""
    from beatneat.audio import ape_media

    if fmt.tag_system != "apev2":
        return None
    if ape := media_backend(fmt).ape_tagged:
        return ape._digests(path, for_write=True)
    return ape_media._layout_of(path).id3v1


def _scope(
    before: proof.TagSnapshot,
    parts: InboxParts,
    fmt: MediaFormat,
    native: dict[str, tuple[str, ...]],
    names: frozenset[str],
) -> proof.WriteScope:
    fields = set(editor.tag_patch_scope(parts.tags).fields) if parts.tags else set()
    if parts.cover:
        fields.add(proof.COVER)
    if "mood" in fields and not _mood_is_empty(before, fmt.tag_system):
        raise ID3WriteError("The file already has a mood or the existing mood is unreadable.")
    own = {*names, *native} if fmt.tag_system == "matroska" else set(native)
    fields.update(
        f"key:{item.key}" for item in before.items if _own_name(item.key, fmt.tag_system, own)
    )
    if fmt.tag_system == "matroska":
        # A new one goes to the level of the file's layout (FFmpeg stores no level: 50).
        fields.update(f"key:MKV:{level}:{name}" for level in (30, 50) for name in own)
    else:
        fields.update(f"key:{prefix}{name}" for prefix in gain._SNAPSHOT_PREFIXES for name in names)
        fields.update(
            f"key:{item.key}" for item in before.items if gain._name_from_key(item.key) in names
        )
        if native:
            prefix = "ASF:" if fmt.tag_system == "asf" else "APE:"
            fields.update(f"key:{prefix}{name}" for name in native)
    return proof.WriteScope(frozenset(fields), "metadata", keep_malformed=True)


def _write_id3(
    path: Path,
    fmt: MediaFormat,
    values: ManagedID3Values,
    patch: TagPatch | None,
    levels: dict[str, str],
    names: frozenset[str],
    artwork: EmbeddedArtwork | None,
    scope: proof.WriteScope,
) -> None:
    backend = None if fmt.mpeg_layers else media_backend(fmt).embedded_id3
    if backend is None:
        tags = id3._load_tags_for_rewrite(path)
        stored = id3._stored_tag_bytes(path)
        id3.keep_unparsed_frames(tags, stored, scope)
        id3.keep_empty_text_frames(tags, stored, scope)
    else:
        tags = backend.writable_tag(path, scope)
    song_artists.keep_id3_version(tags, values.keep_artist_list_version)
    if patch:
        editor.apply_id3_patch(tags, patch)
    gain.apply_id3_levels(tags, levels, names)
    if artwork:
        id3._replace_front_cover(tags, artwork)
    if backend is None:
        id3._save_rewritten_tags(tags, path, values, None)
    else:
        previous = backend.inspect(path)
        if previous.status == "error":
            raise ID3WriteError(previous.error_message or "The file's tags could not be read.")
        backend.save_tag(tags, path, values)
        backend.after_tag_saved(path, scope, values, previous.metadata)
    if artwork:
        id3.verify_id3_front_cover(editor._read_tag_data(path, path.suffix)[1], artwork)


def _write_matroska(
    path: Path,
    values: ManagedID3Values,
    patch: TagPatch | None,
    extras: dict[str, tuple[str, ...]],
    artwork: EmbeddedArtwork | None,
) -> None:
    from beatneat.audio import matroska_layout
    from beatneat.audio import matroska_media as mk

    file = mk.read_file(path)
    mk._require_file_writable(file)
    before = mk._state(path)
    edit = mk._Editor(file, ffmpeg_names=values.matroska_ffmpeg_names)
    if patch:
        mk._apply_patch(edit, patch)
    for name, entries in extras.items():
        # One value in the whole file, at the level where the file has it or its layout wants it.
        edit.text(name, entries)
    tags = edit.tags_bytes()
    change = mk._change(
        file,
        tags=tags,
        info=edit.info_bytes(),
        attachments=mk._attachments_with_cover(file, artwork) if artwork else None,
    )
    mk._write_in_place(path, file, change)
    removed = frozenset({matroska_layout.TAGS}) if tags == b"" else frozenset()
    mk._verify(path, before, file.label, removed=removed)
    if artwork:
        mk.verify_front_cover(mk.read_file(path), artwork, file.label)


def _write_container(
    path: Path,
    fmt: MediaFormat,
    patch: TagPatch | None,
    native: dict[str, tuple[str, ...]],
    levels: dict[str, str],
    names: frozenset[str],
    artwork: EmbeddedArtwork | None,
) -> None:
    from beatneat.audio import ape_media, asf_media, flac_media, mp4_writer, ogg_media

    ape = media_backend(fmt).ape_tagged
    audio = ape.load_audio(path) if ape else gain._load_audio(path, fmt.key)
    if audio.tags is None:
        audio.add_tags()
    tags = audio.tags
    if patch:
        {
            "vorbis": editor.apply_vorbis_patch,
            "mp4": editor.apply_mp4_patch,
            "asf": editor.apply_asf_patch,
            "apev2": editor.apply_ape_patch,
        }[fmt.tag_system](tags, patch)
    for key, entries in native.items():
        if fmt.tag_system == "apev2":
            editor._set_ape_text(tags, (key,), entries)
        else:
            asf_media._set(tags, key, entries or None)
    gain.apply_container_levels(tags, "ape" if ape else fmt.key, levels, names)
    covers = {
        "flac": flac_media,
        "ogg": ogg_media,
        "opus": ogg_media,
        "mp4": mp4_writer,
        "wma": asf_media,
        "ape": ape_media,
    }
    handler = covers["ape" if ape else fmt.key]
    if artwork:
        handler.apply_front_cover(audio, artwork)
    if fmt.tag_system == "apev2":
        ape_media._save_keeping_id3v1(audio, path)
    elif fmt.key == "flac":
        audio.save(deleteid3=False)
    else:
        audio.save()
    if artwork:
        written = ape.load_audio(path) if ape else gain._load_audio(path, fmt.key)
        handler.verify_front_cover(written, artwork)


def _verify_extras(
    after: proof.TagSnapshot,
    native: dict[str, tuple[str, ...]],
    levels: dict[str, str],
    names: frozenset[str],
) -> None:
    system = after.tag_system
    expected: dict[str, tuple[str, ...]] = {
        name: (levels[name],) if name in levels else () for name in names
    }
    expected.update(native)
    found: dict[str, list[str]] = {}
    for item in after.items:
        name = _own_name(item.key, system, expected if system == "matroska" else native)
        if name is None and system != "matroska":
            name = gain._name_from_key(item.key)
        if name in expected:
            found.setdefault(name, []).extend(proof.item_texts(item.value) or [""])
    if any(tuple(found.get(name, ())) != texts for name, texts in expected.items()):
        raise ID3WriteError(messages.INBOX_WRITE_MISMATCH())


def stage_inbox_copy(
    source: Path,
    destination: Path,
    values: ManagedID3Values,
    parts: InboxParts,
    artwork: EmbeddedArtwork | None,
) -> Path:
    fmt = media_format_for_path(source)
    if (
        parts != values.inbox
        or fmt is None
        or source.suffix.casefold() != destination.suffix.casefold()
        or parts.cover != (artwork is not None)
        or (artwork and not fmt.accepts_artwork(artwork.mime_type))
        or unsupported_parts(source, parts, None)
    ):
        raise ID3WriteError(messages.INBOX_WRITE_SCOPE())
    created = False
    try:
        if fmt.mpeg_layers:
            id3.require_id3_writable(source)
        elif check := media_backend(fmt).require_writable:
            check(source)
        patch, native = _split(parts, fmt)
        levels = parts.loudness.document() if parts.loudness else {}
        names = frozenset(levels) | parts.clear
        if ALBUM_MEMBERSHIP in names:
            names |= {LEGACY_MEMBERSHIP}
        sound = media_audio_payload_digest(source)
        legacy = _legacy_tags(source, fmt)
        before = proof.capture(source)
        with read_slot(), source.open("rb") as reader, destination.open("xb") as writer:
            created = True
            shutil.copyfileobj(reader, writer)
        shutil.copystat(source, destination)
        if proof.capture(destination) != before:
            raise ID3WriteError(messages.INBOX_WRITE_MISMATCH())
        scope = _scope(before, parts, fmt, native, names)
        if fmt.tag_system == "id3":
            _write_id3(destination, fmt, values, patch, levels, names, artwork, scope)
        elif fmt.tag_system == "matroska":
            extras = {name: (levels[name],) if name in levels else () for name in names}
            _write_matroska(destination, values, patch, extras | native, artwork)
        else:
            _write_container(destination, fmt, patch, native, levels, names, artwork)
        if media_audio_payload_digest(destination) != sound or (
            _legacy_tags(destination, fmt) != legacy
        ):
            raise ID3WriteError("The staged copy did not preserve the source audio payload.")
        if patch:
            editor.require_tag_patch_written(destination, patch, suffix=source.suffix)
        after = proof.capture(destination)
        _verify_extras(after, native, levels, names)
        if (
            fmt.key == "mp4"
            and not any(item.key == gain._MP4_HANDLER for item in before.items)
            and [item.value for item in after.items if item.key == gain._MP4_HANDLER]
            == [gain._MP4_DEFAULT_HANDLER]
        ):
            scope = proof.WriteScope(
                scope.fields | {f"key:{gain._MP4_HANDLER}"}, keep_malformed=True
            )
        proof.require_preserved(before, after, scope, label=fmt.label)
    except Exception as exc:
        if created:
            id3.discard_partial_copy(destination)
        if isinstance(exc, ID3WriteError):
            raise
        if (os_error := id3.file_system_error(exc)) is not None:
            raise id3.staging_os_error(os_error, fmt.label) from exc
        raise ID3WriteError(messages.INBOX_WRITE_MISMATCH()) from exc
    return destination
