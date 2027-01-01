"""Evidence for one explicitly selected candidate album, not a decision to join releases.

Only the caller can identify the selection and supply exact server matches. File tags alone
cannot tell us whether a player split these songs, let alone why. No lookup or repair is done.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from beatneat.domain.album_details import MAX_ALBUM_DETAIL_SONGS
from beatneat.domain.release_identity import MusicBrainzIdentifiers, canonical_uuid
from beatneat.domain.tag_editor import TagValue

type AlbumField = Literal["album", "album_artist", "date", "album_id"]
_FIELDS: tuple[AlbumField, ...] = ("album", "album_artist", "date", "album_id")


@dataclass(frozen=True, slots=True)
class ServerAlbum:
    """A matched album from one snapshot. The opaque scope identifies server instance + library."""

    server: Literal["jellyfin", "navidrome"]
    scope: str
    album_id: str

    def __post_init__(self) -> None:
        if self.server not in ("jellyfin", "navidrome"):
            raise ValueError("Choose Jellyfin or Navidrome.")
        for key in (self.scope, self.album_id):
            if not key or key != key.strip() or not key.isprintable():
                raise ValueError("Supply an exact server scope and album ID.")


@dataclass(frozen=True, slots=True)
class AlbumSplitTrack:
    """Inventory evidence for one song. None means unavailable; a successful read can be empty."""

    inventory_id: int
    tags: Mapping[str, TagValue] | None
    identifiers: MusicBrainzIdentifiers | None
    server_album: ServerAlbum | None = None


@dataclass(frozen=True, slots=True)
class AlbumGroup[T]:
    value: T
    inventory_ids: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class AlbumFieldEvidence:
    name: AlbumField
    groups: tuple[AlbumGroup[TagValue], ...]
    missing: tuple[int, ...]
    unreadable: tuple[int, ...]
    matches_server_groups: bool

    @property
    def conflicting(self) -> bool:
        """At least two different values, not a gap or an unsuccessful read."""
        return len(self.groups) > 1


@dataclass(frozen=True, slots=True)
class AlbumSplitEvidence:
    server_groups: tuple[AlbumGroup[ServerAlbum], ...]
    unobserved: tuple[int, ...]
    fields: tuple[AlbumFieldEvidence, ...]

    @property
    def multiple_server_albums(self) -> bool:
        """Whether at least two albums were observed, even if some songs are unobserved."""
        return len(self.server_groups) > 1


def _groups[T](by_value: dict[T, list[int]]) -> tuple[AlbumGroup[T], ...]:
    # Insertion order is the first inventory ID in each group, regardless of tag spelling.
    return tuple(AlbumGroup(value, tuple(ids)) for value, ids in by_value.items())


def _release(identifiers: MusicBrainzIdentifiers | None) -> TagValue | None:
    """Do not choose between multiple releases on a single song."""
    if identifiers is None or len(identifiers.album_id) > 1:
        return None
    if not identifiers.album_id:
        return ()
    release_id = canonical_uuid(identifiers.album_id[0])
    return None if release_id is None else (release_id,)


def _compare(
    name: AlbumField,
    tracks: Sequence[AlbumSplitTrack],
    server_partition: tuple[tuple[int, ...], ...],
) -> AlbumFieldEvidence:
    values: dict[TagValue, list[int]] = {}
    missing: list[int] = []
    unreadable: list[int] = []
    for track in tracks:
        if name == "album_id":
            value = _release(track.identifiers)
        else:
            value = None if track.tags is None else track.tags.get(name, ())
        if value is None:
            unreadable.append(track.inventory_id)
        elif not any(part.strip() for part in value):
            missing.append(track.inventory_id)
        else:
            values.setdefault(value, []).append(track.inventory_id)

    groups = _groups(values)
    # Agreement of complete partitions is a correlation, never evidence of causation.
    matches = (
        len(server_partition) > 1
        and not missing
        and not unreadable
        and tuple(group.inventory_ids for group in groups) == server_partition
    )
    return AlbumFieldEvidence(name, groups, tuple(missing), tuple(unreadable), matches)


def explain_album_split(tracks: Sequence[AlbumSplitTrack]) -> AlbumSplitEvidence:
    """Compare album tags exactly, preserving editions and ordered multi-value credits.

    The MusicBrainz album ID names a release. Neither a release group nor a track or recording
    ID substitutes for it. Different releases may be intentional. Ignore per-song fields even
    when the album artist is missing: a compilation can have many different track artists.
    """
    if not 2 <= len(tracks) <= MAX_ALBUM_DETAIL_SONGS:
        raise ValueError(f"Choose between 2 and {MAX_ALBUM_DETAIL_SONGS} songs.")
    ids = [track.inventory_id for track in tracks]
    if any(type(i) is not int or not 1 <= i <= 2**63 - 1 for i in ids):
        raise ValueError("Choose songs with valid inventory IDs.")
    if len(set(ids)) != len(ids):
        raise ValueError("Choose each song only once.")

    ordered = sorted(tracks, key=lambda track: track.inventory_id)
    observed: dict[ServerAlbum, list[int]] = {}
    unobserved: list[int] = []
    for track in ordered:
        if track.server_album is None:
            unobserved.append(track.inventory_id)
        else:
            observed.setdefault(track.server_album, []).append(track.inventory_id)
    if len({(album.server, album.scope) for album in observed}) > 1:
        raise ValueError("Compare albums within one library on one server.")

    groups = _groups(observed)
    partition = () if unobserved else tuple(group.inventory_ids for group in groups)
    fields = tuple(_compare(name, ordered, partition) for name in _FIELDS)
    return AlbumSplitEvidence(groups, tuple(unobserved), fields)
