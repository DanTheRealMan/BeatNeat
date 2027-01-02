"""Verified copy-on-stage MP4/M4A metadata and artwork writing."""

from __future__ import annotations

import hashlib
import shutil
import struct
from pathlib import Path
from typing import Any, BinaryIO, cast

from mutagen.mp4 import MP4, MP4Cover

from beatneat.audio import classical_credits, conductor, disc_titles, song_artists, tag_preservation
from beatneat.audio.album_frames import apply_mp4_album_frames, mp4_album_frames_written
from beatneat.audio.classical_tags import mp4_values as classical_mp4_values
from beatneat.audio.credit_values import credit_entries, credit_unchanged
from beatneat.audio.formats import MediaBackend
from beatneat.audio.id3_writer import (
    CodecMismatchError,
    EmbeddedArtwork,
    ID3WriteError,
    ManagedID3Values,
    discard_partial_copy,
    file_system_error,
    several_genres_read_back,
    staging_os_error,
)
from beatneat.audio.mp4_chapters import CHAPTER_BOX_MARK
from beatneat.audio.mp4_reader import (
    inspect_mp4,
    metadata_from_mp4_tags,
    mp4_cover_format,
    read_mp4_compilation_flag,
    read_mp4_embedded_front_cover,
)
from beatneat.audio.release_identity import apply_mp4_musicbrainz, musicbrainz_values_written
from beatneat.audio.sort_names import (
    apply_sort_names,
    prepare_sort_targets,
    verify_planned_sorts,
)
from beatneat.domain.genre_values import stored_genre_values, value_form
from beatneat.domain.lyrics import MP4_LYRICS_KEY
from beatneat.media_reads import read_slot

_TEXT_KEYS = {
    "title": "\N{COPYRIGHT SIGN}nam",
    "artist": "\N{COPYRIGHT SIGN}ART",
    "album_artist": "aART",
    "album": "\N{COPYRIGHT SIGN}alb",
    "date": "\N{COPYRIGHT SIGN}day",
    "genre": "\N{COPYRIGHT SIGN}gen",
    "composer": "\N{COPYRIGHT SIGN}wrt",
}
_PRODUCER = "----:com.apple.iTunes:PRODUCER"
_PUBLISHER = "----:com.apple.iTunes:PUBLISHER"
_COPY_CHUNK_SIZE = 1024 * 1024


def stage_mp4_metadata_copy(source: Path, destination: Path, values: ManagedID3Values) -> Path:
    """Create a verified staged MP4 copy while preserving every ``mdat`` payload byte."""

    _validate_paths(source, destination)
    try:
        source_digest = mp4_media_payload_digest(source)
        artist_check = song_artists.prepare_song_artists(source, values)
        conductor_check = conductor.prepare_planned_conductor(source, values.conductor)
        credit_checks = classical_credits.prepare_planned_credits(source, values)
        # 0.7.54: every atom this write does not manage must come back exactly.
        preservation = tag_preservation.PreservationCheck.start(
            source,
            ".m4a",
            tag_preservation.metadata_scope(values, inspect_mp4(source).metadata),
        )
        with read_slot():
            shutil.copy2(source, destination)
        audio = _load_writable_mp4(destination)
        if audio.tags is None:
            audio.add_tags()
        tags = audio.tags
        if tags is None:
            raise ID3WriteError("The staged MP4 copy could not create a metadata container.")
        if values.tag_patch is not None:
            from beatneat.audio.tag_editor import apply_mp4_patch

            apply_mp4_patch(tags, values.tag_patch)
            audio.save()
            song_artists.verify_song_artists(artist_check, destination, suffix=source.suffix)
            conductor.verify_conductor(conductor_check, destination, suffix=source.suffix)
            classical_credits.verify_credits(credit_checks, destination, suffix=source.suffix)
            _verify_payload_and_metadata(destination, source_digest, values)
            preservation.finish(destination, "MP4")
            return destination
        if values.lyrics is not None:
            tags[MP4_LYRICS_KEY] = [values.lyrics]
            audio.save()
            _verify_payload_and_metadata(destination, source_digest, values)
            preservation.finish(destination, "MP4", lyrics=values.lyrics)
            return destination
        current = metadata_from_mp4_tags(tags)
        song_artists.apply_song_artists(tags, values, kind="mp4")
        if values.tag_patch is None and values.conductor and values.conductor.value:
            conductor.apply_conductor(tags, values.conductor.value, kind="mp4")
        classical_credits.apply_planned_credits(tags, values, kind="mp4")
        if values.sort_names is not None and values.sort_names.changes():
            prepare_sort_targets(tags, values.sort_names, kind="mp4")
        exact = values.exact_credits
        for field, key in _TEXT_KEYS.items():
            value = getattr(values, field)
            if field == "composer" and exact is not None and exact.composer is not None:
                # 0.7.54: a credits repair writes the exact values its evidence holds.
                tags[key] = list(exact.composer)
                continue
            if field == "composer" and (value is None or credit_unchanged(current.composer, value)):
                # 0.7.51: an unchanged composer keeps every value of the atom.
                continue
            if field == "genre" and values.genres is not None:
                # 0.8.36 part LM: one ©gen value joined with ";" by default (Plex splits it;
                # several values were read only from Plex Media Server 1.43.2).
                form = value_form(values.genre_format, "mp4")
                tags[key] = list(stored_genre_values(values.genres, form))
                continue
            if field == "genre" and value is not None and current.genre == value:
                # An unchanged first genre keeps every value of the atom.
                continue
            if value is None:
                tags.pop(key, None)
            else:
                tags[key] = [value]
        _set_position(tags, "trkn", values.track_number, values.track_total)
        _set_position(tags, "disk", values.disc_number, values.disc_total)
        # 0.7.51: a producer or publisher set to what the file already reads keeps its atom
        # exactly; a changed producer is one value per person.
        if exact is not None and exact.producer is not None:
            _set_freeform(tags, _PRODUCER, exact.producer)
        elif values.producer is not None and not credit_unchanged(
            current.producer, values.producer
        ):
            _set_freeform(tags, _PRODUCER, credit_entries(values.producer))
        if exact is not None and exact.publisher is not None:
            _set_freeform(tags, _PUBLISHER, exact.publisher)
        elif values.publisher is not None and not credit_unchanged(
            current.publisher, values.publisher
        ):
            _set_freeform(tags, _PUBLISHER, (values.publisher,))
        if values.musicbrainz is not None:
            apply_mp4_musicbrainz(tags, values.musicbrainz)
        if values.album_frames is not None:
            # 0.7.95 (ruling cl): the frames a compilation rip left, aligned with the album.
            apply_mp4_album_frames(tags, values.album_frames)
        if values.planned_sorts is not None:
            apply_sort_names(tags, values.planned_sorts, kind="mp4")
        if values.user_frames is not None:
            # 0.7.98 part A: a removed duplicate's ratings and play counts.
            if values.user_frames.tag_system != "mp4":
                raise ID3WriteError("The planned rating frames are not MP4 atoms.")
            from beatneat.audio.user_frames import apply_mp4_user_frames

            apply_mp4_user_frames(tags, values.user_frames)
        disc_titles.add_planned_title(tags, values.disc_title, preservation.before, kind="mp4")
        classical = values.classical_tags
        if classical is not None:
            tags.update(classical_mp4_values(classical))
        audio.save()
        _verify_payload_and_metadata(destination, source_digest, values)
        if values.disc_title is not None and values.disc_title.changes:
            disc_titles.verify_planned_title(
                _load_writable_mp4(destination).tags, values.disc_title, kind="mp4"
            )
        if classical is not None:
            saved_classical_tags = _load_writable_mp4(destination).tags or {}
            if any(
                saved_classical_tags.get(key) != expected
                for key, expected in classical_mp4_values(classical).items()
            ):
                raise ID3WriteError("The staged MP4 copy failed classical tag verification.")
        if values.sort_names is not None and values.sort_names.changes():
            verify_planned_sorts(
                _load_writable_mp4(destination).tags, values.sort_names, kind="mp4"
            )
        if values.album_frames is not None:
            from mutagen.mp4 import MP4

            saved = cast(Any, MP4)(destination).tags
            if saved is not None and not mp4_album_frames_written(saved, values.album_frames):
                raise ID3WriteError("The staged MP4 copy failed album-frame verification.")
        if values.user_frames is not None:
            from mutagen.mp4 import MP4

            from beatneat.audio.user_frames import mp4_user_frames_written

            saved = cast(Any, MP4)(destination).tags
            if saved is None or not mp4_user_frames_written(saved, values.user_frames):
                raise ID3WriteError("The staged MP4 copy failed rating-frame verification.")
        song_artists.verify_song_artists(artist_check, destination, suffix=source.suffix)
        conductor.verify_conductor(conductor_check, destination, suffix=source.suffix)
        classical_credits.verify_credits(credit_checks, destination, suffix=source.suffix)
        tag_preservation.require_exact_credits(
            destination, ".m4a", values.exact_credits, label="MP4"
        )
        preservation.finish(destination, "MP4")
    except Exception as exc:
        discard_partial_copy(destination)
        if isinstance(exc, ID3WriteError):
            raise
        if (os_error := file_system_error(exc)) is not None:
            raise staging_os_error(os_error, "MP4") from exc
        raise ID3WriteError(
            "The staged MP4 metadata copy could not be written and verified safely."
        ) from exc
    return destination


def apply_front_cover(audio: Any, artwork: EmbeddedArtwork) -> None:
    audio.tags["covr"] = [
        cast(Any, MP4Cover)(artwork.data, imageformat=mp4_cover_format(artwork.mime_type))
    ]


def verify_front_cover(audio: Any, artwork: EmbeddedArtwork) -> None:
    written = tuple((audio.tags or {}).get("covr", ()))
    if len(written) != 1 or bytes(written[0]) != artwork.data:
        raise ID3WriteError("The staged MP4 copy failed embedded-artwork verification.")


def replace_mp4_artwork_in_staged_copy(staged: Path, artwork: EmbeddedArtwork) -> Path:
    """Replace MP4 ``covr`` metadata in a controlled staged copy and verify it."""

    if not staged.is_file():
        raise ID3WriteError("The staged artwork copy is unavailable or is not a regular file.")
    if artwork.mime_type == "image/webp":
        raise ID3WriteError("MP4 cover art must be JPEG or PNG; WebP is not safely portable.")
    try:
        source_digest = mp4_media_payload_digest(staged)
        # 0.7.54: a cover write manages ``covr`` (MP4 covers carry no picture type, so every
        # ``covr`` image is the cover) and nothing else.
        preservation = tag_preservation.PreservationCheck.start(
            staged, ".m4a", tag_preservation.cover_scope()
        )
        audio = _load_writable_mp4(staged)
        if audio.tags is None:
            audio.add_tags()
        tags = audio.tags
        if tags is None:
            raise ID3WriteError("The staged MP4 copy could not create a metadata container.")
        apply_front_cover(audio, artwork)
        audio.save()
        if mp4_media_payload_digest(staged) != source_digest:
            raise ID3WriteError("The staged MP4 artwork copy changed the media payload.")
        verify_front_cover(_load_writable_mp4(staged), artwork)
        preservation.finish(staged, "MP4")
    except Exception as exc:
        if isinstance(exc, ID3WriteError):
            raise
        raise ID3WriteError("The staged MP4 artwork copy could not be verified safely.") from exc
    return staged


def require_mp4_writable(path: Path) -> None:
    """The MP4 writer's source preconditions, read-only and bounded (0.7.48).

    An ISO-BMFF container (an ``ftyp`` box first), a top-level box walk that stays inside the file
    and finds a media-data (``mdat``) box (seeking past every payload, never hashing it), and AAC
    or ALAC audio (the codec ``_load_writable_mp4`` requires). Raises ``CodecMismatchError`` for
    another container or codec and ``ID3WriteError`` for a damaged structure.
    """

    try:
        file_size = path.stat().st_size
        with path.open("rb") as stream:
            head = stream.read(12)
            if len(head) < 12 or head[4:8] != b"ftyp":
                raise CodecMismatchError(
                    "The file is not an MP4 container (no ftyp box); another codec stored under "
                    "an .m4a or .mp4 filename cannot be modified safely."
                )
            position = 0
            media_boxes = 0
            while position < file_size:
                size, box_type, _header_size = _read_box_header(stream, position, file_size)
                media_boxes += box_type == b"mdat"
                position += size
    except (OSError, struct.error) as exc:
        raise ID3WriteError("The MP4 container structure could not be verified.") from exc
    if media_boxes == 0:
        raise ID3WriteError("The MP4 container has no verifiable media-data payload.")
    try:
        _load_writable_mp4(path)
    except ID3WriteError:
        raise
    except Exception as exc:
        raise ID3WriteError("The MP4 metadata could not be read.") from exc


@read_slot()
def mp4_media_payload_digest(path: Path) -> bytes:
    """Hash every top-level ISO-BMFF ``mdat`` payload, excluding mutable metadata boxes.

    0.9.12: the names and pictures of chapters are metadata too. BeatNeat keeps those it writes in
    a box of their own, which begins with ``CHAPTER_BOX_MARK`` and holds no sound."""

    digest = hashlib.sha256()
    boxes = 0
    try:
        file_size = path.stat().st_size
        with path.open("rb") as stream:
            position = 0
            while position < file_size:
                size, box_type, header_size = _read_box_header(stream, position, file_size)
                payload_size = size - header_size
                if box_type == b"mdat" and stream.read(len(CHAPTER_BOX_MARK)) != CHAPTER_BOX_MARK:
                    stream.seek(position + header_size)
                    boxes += 1
                    digest.update(struct.pack(">Q", payload_size))
                    _hash_bytes(stream, digest, payload_size)
                else:
                    stream.seek(payload_size, 1)
                position += size
    except (OSError, struct.error) as exc:
        raise ID3WriteError("The MP4 container structure could not be verified.") from exc
    if boxes == 0:
        raise ID3WriteError("The MP4 container has no verifiable media-data payload.")
    return digest.digest()


def _read_box_header(stream: BinaryIO, position: int, file_size: int) -> tuple[int, bytes, int]:
    stream.seek(position)
    header = stream.read(8)
    if len(header) != 8:
        raise ID3WriteError("The MP4 container has a truncated box header.")
    size32, box_type = struct.unpack(">I4s", header)
    header_size = 8
    if size32 == 1:
        extended = stream.read(8)
        if len(extended) != 8:
            raise ID3WriteError("The MP4 container has a truncated extended box header.")
        size = struct.unpack(">Q", extended)[0]
        header_size = 16
    elif size32 == 0:
        size = file_size - position
    else:
        size = size32
    if size < header_size or position + size > file_size:
        raise ID3WriteError("The MP4 container has invalid box bounds.")
    return int(size), box_type, header_size


def _hash_bytes(stream: BinaryIO, digest: Any, remaining: int) -> None:
    while remaining:
        chunk = stream.read(min(_COPY_CHUNK_SIZE, remaining))
        if not chunk:
            raise ID3WriteError("The MP4 media payload ended unexpectedly.")
        digest.update(chunk)
        remaining -= len(chunk)


def _load_writable_mp4(path: Path) -> Any:
    audio = cast(Any, MP4)(path)
    codec = str(getattr(audio.info, "codec", "")).casefold()
    if not (codec.startswith("mp4a") or codec.startswith("alac")):
        raise CodecMismatchError("The MP4 container does not contain supported AAC or ALAC audio.")
    return audio


def _validate_paths(source: Path, destination: Path) -> None:
    if source.resolve(strict=False) == destination.resolve(strict=False):
        raise ID3WriteError("The staged destination must be different from the source path.")
    if not source.is_file():
        raise ID3WriteError("The source media file is unavailable or is not a regular file.")
    if destination.exists():
        raise ID3WriteError("The staged destination already exists.")
    if not destination.parent.is_dir():
        raise ID3WriteError("The staged destination directory does not exist.")


def _set_position(tags: Any, key: str, number: int | None, total: int | None) -> None:
    if number is None:
        tags.pop(key, None)
    else:
        tags[key] = [(number, total or 0)]


def _set_freeform(tags: Any, key: str, entries: tuple[str, ...]) -> None:
    tags[key] = [entry.encode("utf-8") for entry in entries]


def _verify_payload_and_metadata(
    path: Path, expected_payload_digest: bytes, expected: ManagedID3Values
) -> None:
    if mp4_media_payload_digest(path) != expected_payload_digest:
        raise ID3WriteError("The staged MP4 copy changed the media payload.")
    inspected = inspect_mp4(path)
    if inspected.status == "error":
        raise ID3WriteError("The staged MP4 copy could not be parsed after writing.")
    if expected.tag_patch is not None:
        from beatneat.audio.tag_editor import require_tag_patch_written

        require_tag_patch_written(path, expected.tag_patch, suffix=".m4a")
        return
    if expected.lyrics is not None:
        return
    actual = inspected.metadata
    expected_artist = () if expected.artist is None else (expected.artist,)
    comparisons: tuple[tuple[object, object], ...] = (
        (actual.title, expected.title),
        (actual.artists, expected_artist),
        (actual.album_artist, expected.album_artist),
        (actual.album, expected.album),
        (actual.track_number, expected.track_number),
        (actual.track_total, expected.track_total),
        (actual.disc_number, expected.disc_number),
        (actual.disc_total, expected.disc_total),
        (actual.date, expected.date),
    )
    if expected.genres is None:
        comparisons += ((actual.genre, expected.genre),)
    elif not several_genres_read_back(actual.genres, expected):
        raise ID3WriteError("The staged MP4 copy failed genre verification.")
    if expected.composer is not None:
        comparisons += ((actual.composer, expected.composer),)
    if expected.producer is not None:
        comparisons += ((actual.producer, expected.producer),)
    if expected.publisher is not None:
        comparisons += ((actual.publisher, expected.publisher),)
    if any(actual_value != expected_value for actual_value, expected_value in comparisons):
        raise ID3WriteError("The staged MP4 copy failed managed-tag verification.")
    if not musicbrainz_values_written(_load_writable_mp4(path).tags, expected.musicbrainz):
        raise ID3WriteError("The staged MP4 copy failed MusicBrainz identifier verification.")


# 0.7.41: the MP4/M4A entry of the format registry. Its integrity structure (box walk, video
# tracks) stays in the audit itself (``application/audio_integrity.py``, 0.7.40).
BACKEND = MediaBackend(
    inspect=inspect_mp4,
    read_front_cover=read_mp4_embedded_front_cover,
    read_compilation_flag=read_mp4_compilation_flag,
    stage_metadata_copy=stage_mp4_metadata_copy,
    replace_artwork_in_staged_copy=replace_mp4_artwork_in_staged_copy,
    audio_payload_digest=mp4_media_payload_digest,
    require_writable=require_mp4_writable,
)
