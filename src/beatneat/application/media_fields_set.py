"""Which tag fields a write set in each file, in names no media server owns (0.8.64, bus 0120).

A media server that reads a rewritten file again (JRiver's single-file import, and later Plex or
any other) may only let the file's value replace one it holds where BeatNeat's write set that
field; everything else the server holds is put back. So every writer records, **at commit time
and in its own journal**, which fields it set in each file it wrote: never reconstructed later,
so it can't drift from what was written.

The contract:

* A writer records ``document(fields)`` under ``FIELDS_SET_KEY`` in the payload of the journal
  events that commit the write (for a metadata write: ``file_transaction_events``, every event
  from PREPARED on, carried to COMMITTED). An Undo records the fields of the write it undoes:
  it puts each of them back.
* ``fields`` are the names below. ``OTHER`` says the write also set fields that have no name
  here (MusicBrainz identifiers, ReplayGain, work and movement, mood, involved people, a
  compilation flag, ...): a server must treat any field of its own it can't map to a name here
  as possibly set.
* ``db/media_server_receipts.media_fields_set_for_operation`` reads it back for each library path
  of a receipt. A path the receipt names without a record is **unknown**: a server reports that
  change in plain words and never reads the file again or puts anything back. That is the
  default for every writer that doesn't record yet (artwork, conversions, repairs and
  leveling in 0.8.64), and for any writer added later. 0.9.11: the update of a copy from the
  Sound workshop records its fields in its start entry. Renames and managed restores record
  the empty set: a rename moves the bytes unchanged, a restore puts the original back byte
  for byte. A conversion's extension change is a conversion, never a rename.

``fields_set_by`` derives the fields of a metadata write from its ``ManagedID3Values``: a lyrics-
only write sets the lyrics, a loudness-only or musical-tag one only ``OTHER`` (ReplayGain, BPM,
key and mood), a tag patch the
fields it binds; a full write always sets title, artist, album artist, album, track, disc, date
and genre (written or removed), plus composer and publisher when it names them, the rating and
play count its user frames carry, and the comment ``remove_copied_v1_comment`` takes away.
Pure; no I/O.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any, Final

from beatneat.domain.user_frames import kind_of

if TYPE_CHECKING:
    from beatneat.audio.id3_writer import ManagedID3Values

FIELDS_SET_KEY: Final = "media_fields_set"
VERSION: Final = 1
TITLE: Final = "title"
ARTIST: Final = "artist"
ALBUM_ARTIST: Final = "album_artist"
ALBUM: Final = "album"
TRACK: Final = "track"
DISC: Final = "disc"
DATE: Final = "date"
GENRE: Final = "genre"
COMPOSER: Final = "composer"
PUBLISHER: Final = "publisher"
COMMENT: Final = "comment"
LYRICS: Final = "lyrics"
RATING: Final = "rating"
PLAY_COUNT: Final = "play_count"
OTHER: Final = "other"
NAMES: Final = frozenset(
    {
        TITLE,
        ARTIST,
        ALBUM_ARTIST,
        ALBUM,
        TRACK,
        DISC,
        DATE,
        GENRE,
        COMPOSER,
        PUBLISHER,
        COMMENT,
        LYRICS,
        RATING,
        PLAY_COUNT,
        OTHER,
    }
)
_CORE: Final = frozenset({TITLE, ARTIST, ALBUM_ARTIST, ALBUM, TRACK, DISC, DATE, GENRE})
# A tag patch's field (domain/tag_editor.TagField) as a name here; any other is OTHER.
_PATCH_NAMES: Final = {
    "title": TITLE,
    "artist": ARTIST,
    "album_artist": ALBUM_ARTIST,
    "album": ALBUM,
    "track_number": TRACK,
    "track_total": TRACK,
    "disc_number": DISC,
    "disc_total": DISC,
    "date": DATE,
    "genre": GENRE,
    "composer": COMPOSER,
    "publisher": PUBLISHER,
    "lyrics": LYRICS,
}


# A write of these parts names the song in its title and artist. The journal shows its other
# ordinary values as unset, and that asks for nothing: the song keeps them.
_PARTS: Final = ("inbox", "tag_patch", "loudness_tags", "musical_tags", "lyrics")


def only_labels(managed: Mapping[str, object]) -> bool:
    """Whether a manifest's ordinary values only label the song (its ``managed_values``)."""

    return any(managed.get(name) is not None for name in _PARTS)


def fields_set_by(values: ManagedID3Values) -> frozenset[str]:
    """The fields a metadata write with these values sets in the file (see the module)."""

    if values.inbox is not None:
        parts = values.inbox
        selected = (
            {_PATCH_NAMES.get(name, OTHER) for name, _ in parts.tags.fields}
            if parts.tags
            else set()
        )
        if parts.loudness or parts.cover:
            selected.add(OTHER)
        return frozenset(selected)
    if values.tag_patch is not None:
        return frozenset(_PATCH_NAMES.get(name, OTHER) for name, _value in values.tag_patch.fields)
    if values.lyrics is not None:
        return frozenset({LYRICS})
    if values.loudness_tags is not None or values.musical_tags is not None:
        # Scoped writes: ReplayGain, or BPM, initial key and mood (title and artist are labels).
        return frozenset({OTHER})
    found = set(_CORE)
    exact = values.exact_credits
    if values.composer is not None or (exact is not None and exact.composer is not None):
        found.add(COMPOSER)
    if values.publisher is not None or (exact is not None and exact.publisher is not None):
        found.add(PUBLISHER)
    if values.remove_copied_v1_comment is not None or (
        exact is not None and exact.id3v1_comment is not None
    ):
        found.add(COMMENT)
    if (
        values.producer is not None
        or values.involved_people is not None
        or values.musicbrainz is not None
        or values.album_frames is not None
        or (values.disc_title is not None and values.disc_title.changes)
        or values.classical_tags is not None
        or (values.conductor is not None and values.conductor.value is not None)
        or any(plan is not None and plan.values for plan in (values.orchestra, values.soloists))
        or values.changes_sorts
        or values.musical_tags is not None
        or (exact is not None and (exact.producer is not None or exact.id3_frames))
    ):
        found.add(OTHER)
    if values.user_frames is not None:
        for frame in values.user_frames.frames:
            kind = kind_of(frame.identity)
            if kind in {"popm", "rating"}:
                found.add(RATING)
            if kind in {"popm", "play_count"}:
                found.add(PLAY_COUNT)
    return frozenset(found)


def fields_of_names(names: Iterable[str]) -> frozenset[str]:
    """0.9.11: the fields a copy of the Sound workshop took over from its original, by the plain
    names of ``audio/followed_tags``."""

    found = {name.replace(" ", "_") for name in names}
    return frozenset(name if name in NAMES else OTHER for name in found)


def document(fields: Iterable[str]) -> dict[str, Any]:
    """The journal form of a write's fields."""

    names = sorted(set(fields))
    if any(name not in NAMES for name in names):
        raise ValueError("A write's fields are named from media_fields_set.NAMES.")
    return {"version": VERSION, "fields": names}


def from_document(value: object) -> frozenset[str] | None:
    """The fields a journal records, or ``None`` (unknown) for anything else."""

    if not isinstance(value, dict) or value.get("version") != VERSION:
        return None
    fields = value.get("fields")
    if not isinstance(fields, list) or any(
        not isinstance(name, str) or name not in NAMES for name in fields
    ):
        return None
    return frozenset(fields)


__all__ = [
    "FIELDS_SET_KEY",
    "NAMES",
    "OTHER",
    "document",
    "fields_of_names",
    "fields_set_by",
    "from_document",
    "only_labels",
]
