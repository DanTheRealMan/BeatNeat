"""The Plex artist merges a person confirms with Artist names, bound exactly (0.9.9).

Plex can't undo an artist merge. Until 0.9.8 the confirmation covered the files and the spellings
only, and the merges were worked out after the write: an artist that appeared in Plex after the
preview joined the others although the question didn't name it.

The preview now binds each merge: the artist Plex keeps, the artists that join it, and the songs
every one of them holds. Just before each merge the same artists are read again and compared with
that, because the merges before it can take long. What differs is left out, with the reason. Two
differences are the run's own and never count: a song that left an artist, and a song whose file
this run wrote (Plex lists a renamed file as a new song).
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Container, Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from threading import Lock
from typing import Any, Final

from beatneat.application.batch_reads import ordered_reads
from beatneat.application.plex_integration import (
    PlexAlbum,
    PlexClient,
    PlexIntegrationError,
    PlexTrack,
    PlexUnavailableError,
)
from beatneat.db.repositories import normalize_path
from beatneat.domain.artist_names import PlexArtistItem, identity_id

NOT_CONFIRMED: Final = "not_confirmed"
CHANGED: Final = "changed_since_preview"
KEPT_CHANGED: Final = "kept_artist_changed"
NO_KEPT_ARTIST: Final = "no_canonical_plex_artist"
UNREADABLE: Final = "unreadable"
ALREADY_GONE: Final = "already_gone"

NOT_CONFIRMED_MESSAGE: Final = (
    "This Plex artist wasn't among the merges you confirmed, so it stays as it is. Preview again "
    "to merge it."
)
# The words of the Plex artist items tool for the same two cases.
CHANGED_MESSAGE: Final = "Plex lists other items, titles or tracks than were confirmed; not merged."
UNREAD_MESSAGE: Final = (
    "Plex did not list the artist's items just before the merge, so nothing was merged: {message}"
)


@dataclass(frozen=True, slots=True)
class PlannedMerge:
    """One artist's merge as the last read of Plex's artists shows it."""

    key: str
    canonical: str
    kept: PlexArtistItem | None
    joining: tuple[PlexArtistItem, ...]


@dataclass(frozen=True, slots=True)
class BoundItem:
    """One Plex artist and the songs (Plex's IDs) it holds."""

    item: PlexArtistItem
    tracks: frozenset[str]

    def authority(self) -> dict[str, object]:
        return {
            "rating_key": self.item.rating_key,
            "title": self.item.title,
            "guid": self.item.agent_guid,
            "tracks": sorted(self.tracks),
        }

    def document(self) -> dict[str, object]:
        return {**self.item.document(), "track_count": len(self.tracks)}

    def is_same(self, item: PlexArtistItem) -> bool:
        """The same entry under the same name with the same online match."""

        return (self.item.rating_key, self.item.title, self.item.agent_guid) == (
            item.rating_key,
            item.title,
            item.agent_guid,
        )


@dataclass(frozen=True, slots=True)
class BoundMerge:
    """One confirmed merge: exactly these artists join exactly this one."""

    key: str
    canonical: str
    kept: BoundItem
    joining: tuple[BoundItem, ...]

    def authority(self) -> dict[str, object]:
        return {
            "identity": identity_id(self.key),
            "canonical": self.canonical,
            "kept": self.kept.authority(),
            "joining": [item.authority() for item in self.joining],
        }

    def document(self) -> dict[str, object]:
        return {
            "identity_id": identity_id(self.key),
            "canonical": self.canonical,
            "canonical_item": self.kept.document(),
            "duplicate_items": [item.document() for item in self.joining],
        }

    @property
    def rating_keys(self) -> tuple[str, ...]:
        """The entry to keep and those that join it."""

        return tuple(item.item.rating_key for item in (self.kept, *self.joining))

    @property
    def tracks(self) -> frozenset[str]:
        """Every song of the merge: the run's Plex update moves some between its artists."""

        return self.kept.tracks.union(*(item.tracks for item in self.joining))


@dataclass(frozen=True, slots=True)
class BoundMerges:
    """The merges a preview binds, and those it leaves out, each with the reason."""

    merges: tuple[BoundMerge, ...] = ()
    left_out: tuple[dict[str, object], ...] = ()


def _left_out(
    merge: PlannedMerge, reason: str, message: str, item: PlexArtistItem | None = None
) -> dict[str, object]:
    return {
        "identity_id": identity_id(merge.key),
        "canonical": merge.canonical,
        **({} if item is None else {"rating_key": item.rating_key, "title": item.title}),
        "reason": reason,
        "message": message,
    }


def bind_merges(
    planned: Iterable[PlannedMerge],
    list_tracks: Callable[[str], Sequence[PlexTrack]],
    *,
    limit: int,
    workers: int,
) -> BoundMerges:
    """The planned merges with every song of their artists, read from Plex now (read-only).

    An artist Plex can't list whole is left out, as is a merge without an artist to keep and one
    beyond ``limit``. Once Plex doesn't answer, it isn't asked about the other artists.
    """

    left_out: list[dict[str, object]] = []
    wanted: list[tuple[PlannedMerge, PlexArtistItem]] = []
    for merge in planned:
        if merge.kept is None:
            left_out.append(
                _left_out(
                    merge,
                    NO_KEPT_ARTIST,
                    f"Plex has no artist named {merge.canonical!r} yet. Preview again after this "
                    "run to merge the others into it.",
                )
            )
        elif len(wanted) >= limit:
            left_out.append(
                _left_out(
                    merge,
                    "merge_limit",
                    f"One run merges at most {limit} artists in Plex. Preview again after this "
                    "run to merge this one.",
                )
            )
        else:
            wanted.append((merge, merge.kept))
    silent: list[str] = []

    def read(rating_key: str) -> frozenset[str] | str:
        if silent:
            return silent[0]
        try:
            return frozenset(track.rating_key for track in list_tracks(rating_key))
        except (PlexIntegrationError, ValueError) as exc:
            message = str(exc) or type(exc).__name__
            if isinstance(exc, PlexUnavailableError):
                silent.append(message)
            return message

    keys = list(
        dict.fromkeys(item.rating_key for merge, kept in wanted for item in (kept, *merge.joining))
    )
    found = dict(
        zip(
            keys,
            ordered_reads(read, keys, workers=workers, thread_name_prefix="plex-merges"),
            strict=True,
        )
    )
    merges: list[BoundMerge] = []
    for merge, kept in wanted:
        items: list[BoundItem] = []
        for item in (kept, *merge.joining):
            tracks = found[item.rating_key]
            if isinstance(tracks, str):
                left_out.append(_left_out(merge, UNREADABLE, tracks, item))
                if item is kept:
                    break
            else:
                items.append(BoundItem(item, tracks))
        if len(items) > 1:
            merges.append(BoundMerge(merge.key, merge.canonical, items[0], tuple(items[1:])))
    return BoundMerges(tuple(merges), tuple(left_out))


@dataclass(frozen=True, slots=True)
class PlexNow:
    """The artists of one confirmed merge as Plex lists them just before it.

    An entry Plex no longer lists has no item. A string stands for a list that Plex didn't give,
    with the reason; the songs of an entry that is gone don't matter.
    """

    items: Mapping[str, PlexArtistItem]
    tracks: Mapping[str, Sequence[PlexTrack] | str]
    albums: Mapping[str, Sequence[PlexAlbum] | str]


def read_merge_now(
    client: PlexClient, library_key: str, merge: BoundMerge, *, workers: int
) -> PlexNow:
    """Read exactly the artists of ``merge`` again: small requests, sent together (read-only).

    Raises when Plex doesn't list the artists themselves.
    """

    keys, joining = merge.rating_keys, merge.rating_keys[1:]
    reads: list[Callable[[], Sequence[Any]]] = [
        partial(client.read_artists, keys),
        *(partial(client.list_artist_tracks, key) for key in keys),
        *(partial(client.list_albums_of_artist, library_key, key) for key in joining),
    ]

    def answer(read: Callable[[], Sequence[Any]]) -> Sequence[Any] | PlexIntegrationError:
        try:
            return read()
        except (PlexIntegrationError, ValueError) as exc:
            if isinstance(exc, PlexIntegrationError):
                return exc
            return PlexIntegrationError(str(exc) or type(exc).__name__)

    artists, *lists = ordered_reads(
        answer, reads, workers=min(workers, len(reads)), thread_name_prefix="plex-merge-now"
    )
    if isinstance(artists, PlexIntegrationError):
        raise artists
    found: list[Sequence[Any] | str] = [
        str(item) or type(item).__name__ if isinstance(item, PlexIntegrationError) else item
        for item in lists
    ]
    return PlexNow(
        items={
            artist.rating_key: PlexArtistItem(
                rating_key=artist.rating_key, title=artist.title or "", guid=artist.guid
            )
            for artist in artists
        },
        tracks=dict(zip(keys, found, strict=False)),
        albums=dict(zip(joining, found[len(keys) :], strict=True)),
    )


@dataclass(frozen=True, slots=True)
class ConfirmedMerges:
    """Compares Plex, just before a merge, with what was confirmed.

    ``written`` holds the normalized paths of the files this run wrote, ``to_local`` maps a path of
    Plex to one of this PC.
    """

    merges: Mapping[str, BoundMerge]
    written: Container[str]
    to_local: Callable[[str], object | None]

    def merge(self, key: str) -> BoundMerge | None:
        return self.merges.get(key)

    def kept_difference(
        self,
        merge: BoundMerge,
        item: PlexArtistItem | None,
        tracks: Sequence[PlexTrack] = (),
    ) -> str | None:
        """Why the artist to keep isn't the one that was confirmed, or None."""

        if item is None or not merge.kept.is_same(item):
            return (
                f"Plex no longer keeps {merge.canonical!r} as the artist you confirmed, so "
                "nothing was merged into it. Preview again."
            )
        if count := self._new_songs(merge, tracks):
            return (
                f"{_songs(count)} came to the Plex artist to keep after the preview, so nothing "
                "was merged into it. Preview again."
            )
        return None

    def joining_difference(
        self,
        merge: BoundMerge,
        confirmed: BoundItem,
        item: PlexArtistItem,
        tracks: Sequence[PlexTrack],
    ) -> str | None:
        """Why this artist isn't the one that was confirmed to join, or None."""

        if not confirmed.is_same(item):
            return (
                f"This Plex artist was {confirmed.item.title!r} when you confirmed and has "
                "another name or online match now, so it wasn't merged. Preview again."
            )
        if count := self._new_songs(merge, tracks):
            return (
                f"{_songs(count)} came to this Plex artist after the preview, so it wasn't "
                "merged. Preview again."
            )
        return None

    def _new_songs(self, merge: BoundMerge, tracks: Sequence[PlexTrack]) -> int:
        known = merge.tracks
        return sum(
            track.rating_key not in known and not self._is_written(track.file_path)
            for track in tracks
        )

    def _is_written(self, plex_path: str) -> bool:
        local = self.to_local(plex_path)
        return local is not None and normalize_path(Path(str(local))) in self.written


def _songs(count: int) -> str:
    return "1 song" if count == 1 else f"{count:,} songs"


class RememberedMerges:
    """The merges of the last previews by confirmation ID, for the write that follows.

    An execute that finds its ID here compares Plex with exactly what was confirmed and can leave
    out one merge. The entry proves nothing alone: the ID is worked out from it again, and any
    other result refuses. Another process has no entry and reads Plex again instead.
    """

    def __init__(self, most: int = 32) -> None:
        self._most = most
        self._found: OrderedDict[str, BoundMerges] = OrderedDict()
        self._lock = Lock()

    def remember(self, confirmation_id: str, merges: BoundMerges) -> None:
        with self._lock:
            self._found[confirmation_id] = merges
            self._found.move_to_end(confirmation_id)
            while len(self._found) > self._most:
                self._found.popitem(last=False)

    def get(self, confirmation_id: str) -> BoundMerges | None:
        with self._lock:
            return self._found.get(confirmation_id)

    def clear(self) -> None:
        with self._lock:
            self._found.clear()


def refused_item(item: PlexArtistItem, reason: str, message: str) -> dict[str, Any]:
    return {
        "rating_key": item.rating_key,
        "title": item.title,
        "reason": reason,
        "message": message,
    }


__all__ = [
    "ALREADY_GONE",
    "CHANGED",
    "CHANGED_MESSAGE",
    "KEPT_CHANGED",
    "NOT_CONFIRMED",
    "NOT_CONFIRMED_MESSAGE",
    "NO_KEPT_ARTIST",
    "UNREADABLE",
    "UNREAD_MESSAGE",
    "BoundItem",
    "BoundMerge",
    "BoundMerges",
    "ConfirmedMerges",
    "PlannedMerge",
    "PlexNow",
    "RememberedMerges",
    "bind_merges",
    "read_merge_now",
    "refused_item",
]
