"""Which tag writes can change Navidrome's identity for a moved song."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from beatneat.audio.release_identity import read_musicbrainz_identifiers
from beatneat.audio.tag_editor import read_editable_tags
from beatneat.domain.tag_editor import TagPatch, custom_tag_name

if TYPE_CHECKING:
    from beatneat.audio.id3_writer import ManagedID3Values

_CORE = ("album_artist", "artist", "album", "date", "disc_number", "track_number", "title")


def _version(field: str) -> bool:
    name = custom_tag_name(field) or ""
    return "".join(c for c in name.casefold() if c.isalnum()) == "albumversion"


def _patch(values: ManagedID3Values) -> TagPatch | None:
    return values.tag_patch if values.inbox is None else values.inbox.tags


def may_change_song_identity(values: ManagedID3Values) -> bool:
    """Rule out isolated edits without opening a song or a backup during confirmation."""
    if values.inbox is not None and values.inbox.tags is None:
        return False
    if (
        values.lyrics is not None
        or values.loudness_tags is not None
        or values.musical_tags is not None
    ):
        return False
    patch = _patch(values)
    return patch is None or any(name in _CORE or _version(name) for name, _ in patch.fields)


def changes_song_identity(path: Path, values: ManagedID3Values) -> bool:
    """Compare the old file and the exact proposed fields, only for a move awaiting proof.

    A release-track ID takes precedence over the album and track tags. The recording
    and release-group IDs never substitute for it. An unreadable identity stays protected.
    """
    if not may_change_song_identity(values):
        return False
    patch = _patch(values)
    updates = {} if patch is None else dict(patch.fields)
    versions = tuple(name for name in updates if _version(name))
    if values.exact_credits is not None:
        for key, _ in values.exact_credits.id3_frames:
            # A credit repair can restore multiple native TXXX values from one joined text.
            native = "".join(c for c in key.casefold() if c.isalnum())
            if native in {
                "txxxmusicbrainzreleasetrackid",
                "txxxmusicbrainzalbumid",
                "txxxalbumversion",
            }:
                return True
    current_ids = read_musicbrainz_identifiers(path)
    if current_ids is None:
        return True
    wanted = values.musicbrainz
    new_ids = current_ids if wanted is None else wanted.applied_to(current_ids)
    if current_ids.release_track_id or new_ids.release_track_id:
        return current_ids.release_track_id != new_ids.release_track_id
    if current_ids.album_id != new_ids.album_id:
        return True
    if patch is None:
        for name in _CORE:
            value = getattr(values, name)
            updates[name] = () if value is None else (str(value),)
    try:
        old = read_editable_tags(path, custom_fields=versions)
    except (OSError, ValueError):
        return True
    after = {**old, **updates}
    if any(
        old.get(key, ()) != after.get(key, ()) for key in ("title", "disc_number", "track_number")
    ):
        return True
    if current_ids.album_id:
        return False
    old_artist = old.get("album_artist") or old.get("artist", ())
    new_artist = after.get("album_artist") or after.get("artist", ())
    return old_artist != new_artist or any(
        old.get(key, ()) != after.get(key, ()) for key in ("album", "date", *versions)
    )
