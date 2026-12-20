"""Vorbis comment fields shared by FLAC and Ogg Vorbis (0.7.41).

Field names follow the Vorbis comment conventions Plex, MusicBrainz Picard and foobar2000 use:
TITLE, ARTIST, ALBUMARTIST, ALBUM, TRACKNUMBER/TRACKTOTAL, DISCNUMBER/DISCTOTAL, DATE, GENRE,
COMPOSER, PRODUCER and LABEL. Keys are case-insensitive. Taggers also write aliases of some fields
(Picard writes TOTALTRACKS and TOTALDISCS next to TRACKTOTAL and DISCTOTAL; others write
"ALBUM ARTIST", YEAR or ORGANIZATION). A write keeps every alias the file already has in step with
the managed value instead of leaving a stale second value behind, and never touches any other
field (ReplayGain, comments, lyrics ...). Since 0.7.50 a write that manages the MusicBrainz release
identity (``ManagedID3Values.musicbrainz``) also writes those fields (MUSICBRAINZ_ALBUMID,
RELEASETYPE ..., ``audio/release_identity``); otherwise they are kept too.
"""

from __future__ import annotations

import base64
from typing import Any

from mutagen.flac import Picture as _MutagenPicture

from beatneat.audio.classical_tags import comment_values as classical_comment_values
from beatneat.audio.credit_values import credit_entries, credit_unchanged
from beatneat.audio.id3_reader import EmbeddedArtworkPreview, ID3Metadata
from beatneat.audio.id3_writer import EmbeddedArtwork, ManagedID3Values
from beatneat.audio.release_identity import apply_vorbis_musicbrainz
from beatneat.audio.tag_support import (
    FRONT_COVER,
    first_text,
    image_geometry,
    joined_text,
    leading_year,
    position,
    validate_preview_limit,
    verified_image_type,
)
from beatneat.domain.classical_tags import ClassicalTags
from beatneat.domain.genre_values import split_genre_values, stored_genre_values, value_form
from beatneat.domain.lyrics import VORBIS_LYRICS_KEY

# Mutagen's FLAC picture structure (untyped), shared with the Ogg backend.
Picture: Any = _MutagenPicture

TITLE = "TITLE"
ARTIST = "ARTIST"
ALBUM_ARTIST = "ALBUMARTIST"
ALBUM = "ALBUM"
TRACK_NUMBER = "TRACKNUMBER"
TRACK_TOTAL = "TRACKTOTAL"
DISC_NUMBER = "DISCNUMBER"
DISC_TOTAL = "DISCTOTAL"
DATE = "DATE"
YEAR = "YEAR"
GENRE = "GENRE"
COMPOSER = "COMPOSER"
PRODUCER = "PRODUCER"
LABEL = "LABEL"
COMPILATION = "COMPILATION"
PICTURE = "METADATA_BLOCK_PICTURE"
LEGACY_COVER = "COVERART"
LEGACY_COVER_MIME = "COVERARTMIME"

# Read in this order; a write updates every alias the file already carries.
_ALBUM_ARTIST_KEYS = (ALBUM_ARTIST, "ALBUM ARTIST", "ALBUM_ARTIST")
_TRACK_TOTAL_KEYS = (TRACK_TOTAL, "TOTALTRACKS")
_DISC_TOTAL_KEYS = (DISC_TOTAL, "TOTALDISCS")
_PUBLISHER_KEYS = (LABEL, "ORGANIZATION", "PUBLISHER")


def values(tags: Any, key: str) -> list[Any]:
    """Every value of a case-insensitive key ([] when absent)."""

    if tags is None:
        return []
    try:
        return list(tags[key])
    except (KeyError, ValueError):
        return []


def _first_of(tags: Any, keys: tuple[str, ...]) -> str | None:
    for key in keys:
        text = first_text(values(tags, key))
        if text is not None:
            return text
    return None


def metadata_from_comments(tags: Any, *, artwork_count: int) -> ID3Metadata:
    """Normalize a Vorbis comment block into the application's metadata record."""

    track_number, track_total = position(
        first_text(values(tags, TRACK_NUMBER)), _first_of(tags, _TRACK_TOTAL_KEYS)
    )
    disc_number, disc_total = position(
        first_text(values(tags, DISC_NUMBER)), _first_of(tags, _DISC_TOTAL_KEYS)
    )
    date = first_text(values(tags, DATE)) or first_text(values(tags, YEAR))
    return ID3Metadata(
        title=first_text(values(tags, TITLE)),
        artists=tuple(
            dict.fromkeys(clean for value in values(tags, ARTIST) if (clean := str(value).strip()))
        ),
        album_artist=_first_of(tags, _ALBUM_ARTIST_KEYS),
        album=first_text(values(tags, ALBUM)),
        track_number=track_number,
        track_total=track_total,
        disc_number=disc_number,
        disc_total=disc_total,
        year=leading_year(date),
        date=date,
        genre=first_text(values(tags, GENRE)),
        genres=split_genre_values(values(tags, GENRE)),
        artwork_count=artwork_count,
        composer=first_text(values(tags, COMPOSER)),
        producer=joined_text(values(tags, PRODUCER)),
        publisher=_first_of(tags, _PUBLISHER_KEYS),
        work=first_text(values(tags, "WORK")),
        movement_name=first_text(values(tags, "MOVEMENTNAME")),
        movement_number=first_text(values(tags, "MOVEMENT")),
    )


def comment_artwork_count(tags: Any) -> int:
    """Covers stored inside the comments (METADATA_BLOCK_PICTURE and legacy COVERART)."""

    return len(values(tags, PICTURE)) + len(values(tags, LEGACY_COVER))


def classical_values_written(tags: Any, wanted: ClassicalTags) -> bool:
    return all(
        values(tags, key) == [value] for key, value in classical_comment_values(wanted).items()
    )


def apply_managed_values(tags: Any, managed: ManagedID3Values) -> None:
    """Write the managed values; ``None`` removes a field (composer/producer/publisher: kept).

    A composer, producer or publisher set to the value the file already reads is left exactly as
    it is (0.7.51, ``audio/credit_values``).
    """

    if managed.tag_patch is not None:
        from beatneat.audio.tag_editor import apply_vorbis_patch

        apply_vorbis_patch(tags, managed.tag_patch)
        return
    if managed.lyrics is not None:
        tags[VORBIS_LYRICS_KEY] = [managed.lyrics]
        return
    if managed.classical_tags is not None:
        for key, value in classical_comment_values(managed.classical_tags).items():
            _replace(tags, (key,), value)
    if managed.sort_names is not None and managed.sort_names.changes():
        from beatneat.audio.sort_names import prepare_sort_targets

        prepare_sort_targets(tags, managed.sort_names, kind="vorbis")
    _replace(tags, (TITLE,), managed.title)
    _replace(tags, (ARTIST,), managed.artist)
    _replace(tags, _ALBUM_ARTIST_KEYS, managed.album_artist)
    _replace(tags, (ALBUM,), managed.album)
    _replace(tags, (TRACK_NUMBER,), _number(managed.track_number))
    _replace(tags, _TRACK_TOTAL_KEYS, _number(managed.track_total))
    _replace(tags, (DISC_NUMBER,), _number(managed.disc_number))
    _replace(tags, _DISC_TOTAL_KEYS, _number(managed.disc_total))
    _replace(tags, (DATE,), managed.date)
    if values(tags, YEAR):
        _replace(tags, ("YEAR",), managed.date[:4] if managed.date else None, aliases=False)
    several = managed.genres
    if several is not None:
        # 0.8.36 part LM: one GENRE field per genre by default.
        form = value_form(managed.genre_format, "vorbis")
        _replace(tags, (GENRE,), stored_genre_values(several, form))
    elif managed.genre is None or first_text(values(tags, GENRE)) != managed.genre:
        # An unchanged first genre keeps every GENRE field (as ID3 has since 0.7.56).
        _replace(tags, (GENRE,), managed.genre)
    # 0.7.51: a credit set to what the file already reads keeps every one of its fields (several
    # COMPOSER/PRODUCER values, LABEL beside ORGANIZATION); a changed producer is written as one
    # PRODUCER field per person.
    exact = managed.exact_credits
    if exact is not None and exact.composer is not None:
        # 0.7.54: a credits repair writes the exact values its evidence holds.
        _replace(tags, (COMPOSER,), exact.composer)
    elif managed.composer is not None and not credit_unchanged(
        first_text(values(tags, COMPOSER)), managed.composer
    ):
        _replace(tags, (COMPOSER,), managed.composer)
    if exact is not None and exact.producer is not None:
        _replace(tags, (PRODUCER,), exact.producer)
    elif managed.producer is not None and not credit_unchanged(
        joined_text(values(tags, PRODUCER)), managed.producer
    ):
        _replace(tags, (PRODUCER,), credit_entries(managed.producer))
    if exact is not None and exact.publisher is not None:
        _replace(tags, _PUBLISHER_KEYS, exact.publisher)
    elif managed.publisher is not None and not credit_unchanged(
        _first_of(tags, _PUBLISHER_KEYS), managed.publisher
    ):
        _replace(tags, _PUBLISHER_KEYS, managed.publisher)
    if managed.musicbrainz is not None:
        apply_vorbis_musicbrainz(tags, managed.musicbrainz)
    if managed.album_frames is not None:
        # 0.7.95 (ruling cl): the frames a compilation rip left, aligned with the album.
        from beatneat.audio.album_frames import apply_vorbis_album_frames

        apply_vorbis_album_frames(tags, managed.album_frames)
    if managed.planned_sorts is not None:
        from beatneat.audio.sort_names import apply_sort_names

        apply_sort_names(tags, managed.planned_sorts, kind="vorbis")
    if managed.user_frames is not None:
        # 0.7.98 part A: a removed duplicate's ratings and play counts.
        from beatneat.audio.user_frames import apply_vorbis_user_frames

        if managed.user_frames.tag_system != "vorbis":
            raise ValueError("The planned rating frames are not Vorbis comments.")
        apply_vorbis_user_frames(tags, managed.user_frames)


def compilation_flag(tags: Any) -> bool:
    return any(
        str(value).strip().casefold() in {"1", "true", "yes"}
        for key in (COMPILATION, "ITUNESCOMPILATION")
        for value in values(tags, key)
    )


def front_cover_from_pictures(
    pictures: list[Any], *, maximum_bytes: int
) -> EmbeddedArtworkPreview | None:
    """The front cover (else the first picture) of FLAC picture blocks, verified and bounded."""

    validate_preview_limit(maximum_bytes)
    if not pictures:
        return None
    picture = next((item for item in pictures if int(item.type) == FRONT_COVER), pictures[0])
    data = bytes(picture.data)
    mime_type = verified_image_type(data, str(picture.mime or ""), maximum_bytes=maximum_bytes)
    return EmbeddedArtworkPreview(
        data=data,
        mime_type=mime_type,
        description=str(picture.desc or "").strip() or "Embedded cover",
    )


def comment_pictures(tags: Any) -> list[Any]:
    """The METADATA_BLOCK_PICTURE covers of a comment block, decoded (malformed ones skipped)."""

    decoded = (_decode_picture(str(value)) for value in values(tags, PICTURE))
    return [picture for picture in decoded if picture is not None]


def _decode_picture(text: str) -> Any | None:
    """One base64 METADATA_BLOCK_PICTURE, or None when it is not a valid picture structure."""

    try:
        return Picture(base64.b64decode(text, validate=True))
    except Exception:
        # An undecodable picture is not a cover.
        return None


# 0.7.54: a cover write replaces the front cover (type 3) and type 0 ("other", where older
# taggers store the cover); every other picture is kept.
FRONT_COVER_TYPES = frozenset({0, FRONT_COVER})


def is_front_cover_type(picture: Any) -> bool:
    return int(getattr(picture, "type", 0)) in FRONT_COVER_TYPES


def remove_front_cover_comments(tags: Any) -> None:
    """Remove the front-cover pictures stored in comments, keeping every other picture (0.7.54).

    METADATA_BLOCK_PICTURE values of a front-cover type and the legacy COVERART/COVERARTMIME
    fields (which carry no picture type) are removed; a picture of another type, or a value that
    is no valid picture structure, is kept in its order.
    """

    def front_cover(key: str, value: object) -> bool:
        name = key.upper()
        if name in {LEGACY_COVER, LEGACY_COVER_MIME}:
            return True
        if name != PICTURE:
            return False
        picture = _decode_picture(str(value))
        return picture is not None and is_front_cover_type(picture)

    # A Vorbis comment block is a list of (key, value) pairs: filtering it keeps every other
    # field's spelling and position exactly.
    tags[:] = [(key, value) for key, value in list(tags) if not front_cover(str(key), value)]


def comment_front_cover_count(tags: Any) -> int:
    """Front covers stored inside the comments (front-type pictures and legacy COVERART)."""

    return sum(1 for picture in comment_pictures(tags) if is_front_cover_type(picture)) + len(
        values(tags, LEGACY_COVER)
    )


def front_cover_picture(artwork: EmbeddedArtwork) -> Any:
    """A FLAC/Vorbis picture structure holding exactly the validated front cover."""

    picture = Picture()
    picture.type = FRONT_COVER
    picture.mime = artwork.mime_type
    picture.desc = artwork.description
    picture.width, picture.height, picture.depth = image_geometry(artwork.data)
    picture.data = artwork.data
    return picture


def is_exact_front_cover(picture: Any, artwork: EmbeddedArtwork) -> bool:
    return bool(
        int(picture.type) == FRONT_COVER
        and picture.mime == artwork.mime_type
        and picture.desc == artwork.description
        and bytes(picture.data) == artwork.data
    )


def _number(value: int | None) -> str | None:
    return None if value is None else str(value)


def _replace(
    tags: Any,
    keys: tuple[str, ...],
    value: str | tuple[str, ...] | None,
    *,
    aliases: bool = True,
) -> None:
    """Set the canonical key (``keys[0]``) and every alias already present, or delete them all.

    A tuple value (0.7.51, a changed producer) writes one field per entry.
    """

    canonical, *alias_keys = keys
    present_aliases = [key for key in alias_keys if values(tags, key)] if aliases else []
    for key in (canonical, *alias_keys):
        if values(tags, key):
            del tags[key]
    if value is None:
        return
    entries = list(value) if isinstance(value, tuple) else [value]
    tags[canonical] = entries
    for key in present_aliases:
        tags[key] = list(entries)
