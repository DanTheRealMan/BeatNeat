"""Album containers a Plex sync split itself, merged right after the sync (0.7.49).

Example: a ``plex.sync`` run by the artist-name unification: the album-identity repair sent one
reparenting edit per track (``artist.title.value`` "Blink", ``album.title.value`` "Buddha"), one
after another. Plex Media Server created one new artist item and a new ``local://`` album container
for every edit (eleven containers of one track each, all in one ``Blink 182/Buddha`` folder, created
within two seconds). PMS finds the artist of a reparenting edit by name, but it never files the
track into an album that already exists: a second edit to the same album creates a second container.
Plex documents no track edit that moves a track into an existing album, so a sync merges such
containers right after its edits, with the merge Plex documents
(``PUT /library/metadata/{primary}/merge?ids=...``, the request
``plex.album_duplicates.consolidate`` has used and verified since 0.7.44).

Three passes, all journaled in ``plex_album_merge_events`` (migration 0061; the ``STARTED``
details name the ``origin`` and the ``cause``) before the merge request, and all verified:

- ``exact_release_cohort`` (the in-sync consolidation since 0.6.x): the operation's tracks of one
  album artist, album and date under one Plex artist whose album containers hold exactly those
  tracks;
- ``own_pieces`` (0.9.10): the containers that a confirmed sync's own edits made of one album, or
  that the confirmed rows let join an album already in Plex (``plex_moved_albums``);
- ``same_folder_split`` (0.7.49): the album containers of one Plex artist with one album-title
  identity that hold tracks of one folder. The artist's containers are the library catalog's
  (``PlexClient.list_albums_of_artist``, 0.7.69): the artist's ``/children`` leaves out the
  albums Plex files as compilations or live albums, so a split of one went unseen; an artist
  whose albums Plex does not return is reported (``albums_unreadable``). Only this operation's
  artifacts are merged: a container that is not an online agent match, holds only tracks the
  operation reparented, was not the album of any of its tracks before the edits and, when the
  start was read, has a rating key greater than the library's highest album rating key at the
  start. Any other container of the group is reported, never merged.

The v0.7.44 keep-separate rules (``domain.plex_album_duplicates.decide_group``: different agent
releases, album-artist conflict, edition, release-group or year conflicts, placeholder titles,
Various Artists without proof) decide every group before anything is merged.

0.7.89 (``plex_various_artists_tag_authority`` enforce): a sync that files a Various Artists
album's tracks back under Various Artists proves the folder's containers one album by its tags
(``one_folder_various_artists_tags``, the auditor's ``various_artists_folder_proof``), and
``merge_leftovers`` merges the album containers the tracks left (under their track artists),
once empty, into the album they joined (cause ``various_artists_leftover``), journaled and
verified like every merge here. A container Plex already removed is reported ``gone``; one that
still holds tracks, carries an agent match or another title is left and reported.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Container, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePath, PurePosixPath
from typing import Any, ClassVar, Final, Literal, cast
from uuid import uuid4

from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.home_overview import plural
from beatneat.application.plex_album_duplicates import (
    CandidateGroup,
    GroupAnalysis,
    PlexAlbumDuplicateAuditor,
    TagReadBudget,
    group_id_for,
)
from beatneat.application.plex_integration import (
    PlexAlbum,
    PlexClient,
    PlexIntegrationError,
    PlexTrack,
    normalize_plex_path,
)
from beatneat.application.tool_run_activity import record_summary
from beatneat.db.plex_album_merge_repository import PlexAlbumMergeEventStore
from beatneat.domain.plex_album_duplicates import (
    ContainerFacts,
    agent_album_guid,
    album_title_identity,
    artist_identity_key,
    choose_primary,
    rating_key_order,
    unify_punctuation,
)

# One sync checks at most this many cohorts and merges at most this many groups.
MAX_SPLIT_COHORTS: Final = 256
TAG_READ_BUDGET: Final = 2_000
_HELD_PER_ROW: Final = 20
EXACT_RELEASE_COHORT: Final = "exact_release_cohort"
SAME_FOLDER_SPLIT: Final = "same_folder_split"
OWN_PIECES: Final = "own_pieces"
_MOST_DUPLICATES: Final = 255  # of one merge request
# 0.7.89: an album container a Various Artists album's track left, merged once empty.
VARIOUS_ARTISTS_LEFTOVER: Final = "various_artists_leftover"
LEFTOVER_REASONS: Final[Mapping[str, str]] = {
    "holds_tracks": "The container still holds other tracks; it is left as it is.",
    "agent_match": (
        "The container carries an online agent match; it is left for plex.album_duplicates."
    ),
    "other_title": "The container has another album title than the album the tracks joined.",
    "unreadable": "Plex did not return the container or its tracks.",
    "target_missing": "Plex did not return the album the tracks joined.",
    "cancelled": "The operation was cancelled before this container was merged.",
}
REMAINING_REASONS: Final[Mapping[str, str]] = {
    "keep_separate": "The v0.7.44 keep-separate rules keep these containers apart.",
    "not_this_operation": (
        "Another container of this folder and title predates this operation. Review it in "
        "the Plex duplicate-album check before consolidating."
    ),
    "merge_disabled": "Merging was not requested; the split is reported only.",
    "start_unknown": (
        "The library's highest album rating key at the start could not be read, so no "
        "container is proven to be this operation's own."
    ),
    "unreadable": "Plex did not return a container's complete track list.",
    "albums_unreadable": (
        "Plex did not return the artist's albums, so this folder and title were not "
        "checked. Run the Plex duplicate-album check when Plex answers."
    ),
    "cancelled": "The operation was cancelled before this group was merged.",
    "limit": f"Only {MAX_SPLIT_COHORTS} cohorts are checked per operation.",
}


class AlbumsChanged(PlexIntegrationError):
    """The albums are not as they were when the merge was decided: no request is sent."""


SleepFunction = Callable[[float], None]
MutationRunner = Callable[..., Any]


@dataclass(frozen=True, slots=True)
class SplitTrack:
    """One track of the operation, as a fresh Plex comparison reported it."""

    rating_key: str
    parent_rating_key: str
    artist_rating_key: str
    plex_path: str
    source_path: str
    album_artist: str
    album: str
    date: str | None

    @property
    def folder_key(self) -> str:
        return folder_key(self.plex_path)

    @classmethod
    def from_comparison(cls, item: Mapping[str, Any]) -> SplitTrack | None:
        """A comparison item whose album identity is final (``None`` otherwise).

        A track still differing in Album Artist or Album has not settled into its album yet and
        is not part of any cohort.
        """

        if item.get("status") not in {"synchronized", "different"}:
            return None
        differences = item.get("differences")
        if item.get("status") == "different" and (
            not isinstance(differences, dict) or {"album_artist", "album"} & set(differences)
        ):
            return None
        expected = item.get("effective_expected") or item.get("expected")
        if not isinstance(expected, dict):
            return None
        values = [
            item.get("rating_key"),
            item.get("artwork_rating_key"),
            item.get("artist_rating_key"),
            item.get("plex_path"),
        ]
        if not all(isinstance(value, str) and value for value in values):
            return None
        album_artist = expected.get("album_artist")
        album = expected.get("album")
        if not (isinstance(album_artist, str) and album_artist.strip()):
            return None
        if not (isinstance(album, str) and album.strip()):
            return None
        date = expected.get("date")
        return cls(
            rating_key=cast(str, values[0]),
            parent_rating_key=cast(str, values[1]),
            artist_rating_key=cast(str, values[2]),
            plex_path=cast(str, values[3]),
            source_path=str(item.get("source_path", "")),
            album_artist=album_artist,
            album=album,
            date=date if isinstance(date, str) and date.strip() else None,
        )


def folder_key(plex_path: str) -> str:
    """The folder of a Plex file path, compared without letter case."""

    return str(PurePosixPath(normalize_plex_path(plex_path)).parent).casefold()


def _track_folders(track: PlexTrack) -> frozenset[str]:
    return frozenset(folder_key(path) for path in (track.file_paths or (track.file_path,)))


def album_watermark(client: object, library_key: str) -> str | None:
    """The library's highest album rating key now, or ``None`` when Plex cannot say."""

    reader = getattr(client, "latest_album_rating_key", None)
    if not callable(reader) or not library_key:
        return None
    try:
        value = reader(library_key)
    except (PlexIntegrationError, ValueError, TypeError):
        return None
    return value if isinstance(value, str) and value.isdigit() else None


def rating_keys_in(items: Iterable[Mapping[str, Any]]) -> tuple[set[str], set[str]]:
    """The track and album (parent) rating keys of comparison items."""

    tracks: set[str] = set()
    parents: set[str] = set()
    for item in items:
        track = item.get("rating_key")
        parent = item.get("artwork_rating_key")
        if isinstance(track, str) and track:
            tracks.add(track)
        if isinstance(parent, str) and parent:
            parents.add(parent)
    return tracks, parents


@dataclass(frozen=True, slots=True)
class MergeableSplits:
    """0.9.9: the split albums a sync may merge. A merge has no Undo in Plex.

    ``confirmed`` holds the album containers of every split album that the confirmed comparison
    listed; one that Plex made since is not in it. It is ``None`` for every sync without that
    confirmation: an automatic update, or the sync of a job after its writes. Such a sync follows
    the owner's rule: it merges a split inside one folder and holds one across folders. Only an
    album that was one in Plex before the sync, and that its own edits took apart, comes together
    again whatever its folders. A disc folder ("CD1") is a folder of its own.
    """

    confirmed: frozenset[frozenset[tuple[str, str]]] | None
    together: Mapping[str, str]

    @staticmethod
    def members(items: Sequence[dict[str, Any]]) -> frozenset[tuple[str, str]]:
        return frozenset((item["rating_key"], item["artwork_rating_key"]) for item in items)

    def decide(
        self, items: Sequence[dict[str, Any]]
    ) -> tuple[list[list[dict[str, Any]]], Literal["", "unconfirmed", "other_folders"]]:
        """The parts of one split album (its comparison ``items``) to merge, each into one
        container, and why anything stays apart ("": nothing does)."""

        if self.confirmed is None:
            parts = self._linked(items)
            several = [
                part for part in parts if len({item["artwork_rating_key"] for item in part}) > 1
            ]
            return several, "other_folders" if len(parts) > 1 else ""
        here = self.members(items)
        if here in self.confirmed:
            return [list(items)], ""
        # A song that this sync moved can land beside a confirmed split: that one stays confirmed.
        listed = [split for split in self.confirmed if split < here]
        return [
            [item for item in items if (item["rating_key"], item["artwork_rating_key"]) in split]
            for split in listed
        ], "unconfirmed"

    def _linked(self, items: Sequence[dict[str, Any]]) -> list[list[dict[str, Any]]]:
        """The items in parts: containers that share a folder, or that were one album before the
        sync, are in one part."""

        parts: dict[int, list[dict[str, Any]]] = {}
        part_of: dict[tuple[str, str], int] = {}
        for number, item in enumerate(items):
            marks = {
                ("now", str(item["artwork_rating_key"])),
                ("folder", folder_key(str(item["plex_path"]))),
                ("before", self.together.get(str(item["rating_key"]), f"none: {number}")),
            }
            found = {part_of[mark] for mark in marks if mark in part_of}
            home = min(found, default=number)
            members = parts.setdefault(home, [])
            for other in found - {home}:
                members += parts.pop(other)
                marks |= {mark for mark, part in part_of.items() if part == other}
            members.append(item)
            part_of.update(dict.fromkeys(marks, home))
        return list(parts.values())


HELD_IN_FOLDERS: Final = (
    "Held: the files are in different folders. To merge, open Tools > Plex > Duplicate albums."
)


def held_splits(
    skipped: Iterable[Mapping[str, Any]], now: Iterable[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """The split albums a sync held because their files are in different folders, for its result
    (``held_split_albums``), with the tool that merges them. ``now``: the comparison after the
    sync, which has merged the splits inside each folder since."""

    albums = {str(item.get("source_path")): item.get("artwork_rating_key") for item in now}
    held: list[dict[str, Any]] = []
    for item in skipped:
        if item.get("reason") != "other_folders":
            continue
        paths = item["source_paths"]
        count = len({album for path in paths if (album := albums.get(path))})
        if count > 1:
            held.append(
                {
                    **{key: item["release"][key] for key in ("album_artist", "album", "date")},
                    "plex_album_count": count,
                    "folders": sorted({str(PurePath(path).parent) for path in paths}),
                    "message": item["message"],
                    "next_step": {"operation": "plex.album_duplicates.audit"},
                }
            )
    return held


def record_held_splits(
    session_factory: sessionmaker[Session], held: Sequence[Mapping[str, Any]]
) -> None:
    """Activity names every split album a sync held (a row for each 20)."""

    for start in range(0, len(held), _HELD_PER_ROW):
        albums = held[start : start + _HELD_PER_ROW]
        noun = "album" if len(albums) == 1 else "albums"
        record_summary(
            session_factory,
            tool="Plex sync",
            title=f"Plex sync held {len(albums)} split {noun}",
            summary=HELD_IN_FOLDERS.rstrip("."),
            entries=[
                (
                    f"{album['album_artist']} · {album['album']}"[:120],
                    f"{album['plex_album_count']} albums in Plex",
                )
                for album in albums
            ],
        )


@dataclass(slots=True)
class _Container:
    album: PlexAlbum
    tracks: tuple[PlexTrack, ...]
    artifact: bool
    not_artifact_reason: str | None

    @property
    def track_keys(self) -> list[str]:
        return sorted((track.rating_key for track in self.tracks), key=rating_key_order)

    def journal(self, role: str) -> dict[str, Any]:
        folders = sorted(
            {
                str(PurePosixPath(normalize_plex_path(path)).parent)
                for track in self.tracks
                for path in (track.file_paths or (track.file_path,))
            }
        )
        return {
            "role": role,
            "rating_key": self.album.rating_key,
            "title": self.album.title,
            "year": self.album.year,
            "guid": self.album.guid,
            "added_at": self.album.added_at,
            "view_count": self.album.view_count,
            "user_rating": self.album.user_rating,
            "folders": folders,
            "track_rating_keys": self.track_keys,
            "artifact": self.artifact,
        }


class PlexAlbumSplitRepair:
    """Find, decide, journal, merge and verify the album splits of one operation."""

    verify_delays_seconds: ClassVar[tuple[float, ...]] = (0.0, 0.25, 0.5, 1.0, 2.0, 4.0)

    def __init__(
        self,
        client: PlexClient,
        *,
        store: PlexAlbumMergeEventStore,
        run_mutation: MutationRunner,
        auditor: PlexAlbumDuplicateAuditor,
        library_key: str,
        origin: str,
        batch_id: str,
        is_cancelled: Callable[[], bool] | None = None,
        sleep: SleepFunction = time.sleep,
        progress: Callable[[str], None] | None = None,
    ) -> None:
        self._client = client
        self._store = store
        self._run_mutation = run_mutation
        self._auditor = auditor
        self._library_key = library_key
        self._origin = origin
        self._batch_id = batch_id
        self._is_cancelled = is_cancelled
        self._sleep = sleep
        self._progress = progress
        self._budget = TagReadBudget(TAG_READ_BUDGET)
        self._artist_albums: dict[str, tuple[PlexAlbum, ...] | None] = {}
        self._members: dict[str, tuple[PlexTrack, ...] | None] = {}
        self._apart_tracks: set[str] = set()
        self._apart_albums: set[str] = set()

    def leave_apart(self, items: Iterable[Mapping[str, Any]]) -> None:
        """Keep a declined split out of every merge, including post-edit repairs."""
        tracks, parents = rating_keys_in(items)
        self._apart_tracks.update(tracks)
        self._apart_albums.update(parents)

    def left_out(self, tracks: Iterable[str], parents: Iterable[str]) -> bool:
        return not self._apart_tracks.isdisjoint(tracks) or not self._apart_albums.isdisjoint(
            parents
        )

    # -- shared --------------------------------------------------------------------------------

    def supported(self) -> bool:
        """Whether the client reads albums and merges them (every ``PlexClient`` does) and the
        library whose catalog lists an artist's albums is known."""

        return bool(self._library_key) and all(
            callable(getattr(self._client, name, None))
            for name in (
                "list_albums_of_artist",
                "list_album_tracks",
                "read_albums",
                "merge_metadata_items",
            )
        )

    def _cancelled(self) -> bool:
        return self._is_cancelled is not None and bool(self._is_cancelled())

    def _note(self, message: str) -> None:
        if self._progress is not None:
            self._progress(message)

    def _tracks_of(self, rating_key: str) -> tuple[PlexTrack, ...] | None:
        if rating_key not in self._members:
            try:
                self._members[rating_key] = self._client.list_album_tracks(rating_key)
            except (PlexIntegrationError, ValueError, TypeError):
                self._members[rating_key] = None
        return self._members[rating_key]

    def _decide(
        self, artist_rating_key: str, artist_title: str | None, albums: Sequence[PlexAlbum]
    ) -> GroupAnalysis:
        identity = album_title_identity(albums[0].title)
        group = CandidateGroup(
            artist_rating_key=artist_rating_key,
            artist_title=artist_title,
            title_key=identity.key,
            albums=tuple(sorted(albums, key=lambda album: rating_key_order(album.rating_key))),
        )
        analyses, _performance = self._auditor.analyze(
            [group], budget=self._budget, is_cancelled=self._is_cancelled
        )
        return analyses[0]

    @staticmethod
    def _primary(containers: Sequence[_Container], analysis: GroupAnalysis) -> _Container:
        """A container that is not this operation's artifact when there is one (agent match,
        most tracks, oldest), so only artifacts are ever merged into it."""

        facts = {detail.album.rating_key: detail.facts() for detail in analysis.containers}
        agent_guids = {fact.agent_guid for fact in facts.values()} - {None}
        shared_agent = next(iter(agent_guids)) if len(agent_guids) == 1 else None
        kept = [container for container in containers if not container.artifact] or list(containers)
        chosen = choose_primary(
            [
                facts.get(container.album.rating_key)
                or ContainerFacts(
                    rating_key=container.album.rating_key,
                    title=container.album.title,
                    year=container.album.year,
                    guid=container.album.guid,
                    track_count=len(container.tracks),
                    folders=(),
                )
                for container in kept
            ],
            shared_agent,
        )
        return next(container for container in kept if container.album.rating_key == chosen)

    # -- merge ---------------------------------------------------------------------------------

    def merge(
        self,
        *,
        cause: str,
        artist_rating_key: str,
        artist_title: str | None,
        folder: str | None,
        primary: _Container,
        duplicates: Sequence[_Container],
        on_dispatch: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        """Journal, merge and verify one group (one ``plex_album_merge_events`` operation)."""

        title = primary.album.title
        group_id = group_id_for(artist_rating_key, album_title_identity(title).key)
        duplicate_keys = [container.album.rating_key for container in duplicates]
        expected = sorted(
            {key for container in (primary, *duplicates) for key in container.track_keys},
            key=rating_key_order,
        )
        operation_id = uuid4().hex
        label = f"{artist_title or artist_rating_key} - {title}"
        outcome: dict[str, Any] = {
            "group_id": group_id,
            "operation_id": operation_id,
            "cause": cause,
            "artist": artist_title,
            "artist_rating_key": artist_rating_key,
            "title": title,
            "folder": folder,
            "primary_rating_key": primary.album.rating_key,
            "duplicate_rating_keys": duplicate_keys,
            "expected_track_count": len(expected),
        }
        if self._cancelled():
            return outcome | {"operation_id": None, "outcome": "cancelled"}
        try:
            self._store.append(
                operation_id=operation_id,
                event_type="STARTED",
                group_id=group_id,
                message=(
                    f"Merging {plural(len(duplicate_keys), 'album container')} of {label} that "
                    f"{self._origin} split into {primary.album.rating_key}."
                ),
                details={
                    "batch_id": self._batch_id,
                    "origin": self._origin,
                    "cause": cause,
                    "library_key": self._library_key,
                    "artist": artist_title,
                    "artist_rating_key": artist_rating_key,
                    "title": title,
                    "folder": folder,
                    "primary_rating_key": primary.album.rating_key,
                    "duplicate_rating_keys": duplicate_keys,
                    "expected_track_count": len(expected),
                    "containers": [
                        primary.journal("primary"),
                        *(container.journal("duplicate") for container in duplicates),
                    ],
                },
            )
        except ValueError as exc:  # no durable intent, so no request either
            return outcome | {
                "operation_id": None,
                "outcome": "failed",
                "message": f"Not journaled, so not merged: {exc}",
            }

        def dispatch() -> None:
            if self._cancelled():
                raise PlexIntegrationError("Cancelled")
            if on_dispatch is not None:
                on_dispatch()
            self._client.merge_metadata_items(primary.album.rating_key, tuple(duplicate_keys))

        try:
            self._run_mutation(dispatch)
        except Exception as exc:  # one group's refusal never stops the others
            message = str(exc) or type(exc).__name__
            changed = isinstance(exc, AlbumsChanged)
            self._store.append(
                operation_id=operation_id,
                event_type="FAILED",
                group_id=group_id,
                message=(
                    f"The merge of {label} was not sent: {message}"
                    if changed
                    else f"Plex refused the merge of {label}: {message}"
                ),
                details={"error": message},
            )
            return outcome | {"outcome": "not_sent" if changed else "failed", "message": message}
        self._store.append(
            operation_id=operation_id,
            event_type="MERGED",
            group_id=group_id,
            message=f"Plex accepted the merge of {label}.",
        )
        verified = False
        findings: dict[str, Any] = {}
        for delay in type(self).verify_delays_seconds:
            if delay > 0:
                self._sleep(delay)
            verified, findings = self._verify(
                artist_rating_key=artist_rating_key,
                primary=primary.album,
                duplicate_keys=duplicate_keys,
                expected=expected,
            )
            if verified:
                break
        self._store.append(
            operation_id=operation_id,
            event_type="VERIFIED" if verified else "UNVERIFIED",
            group_id=group_id,
            message=(
                f"{label}: one album holds all {plural(len(expected), 'track')}."
                if verified
                else f"{label}: Plex accepted the merge but the result was not verified."
            ),
            details={"verification": findings},
        )
        for key in (primary.album.rating_key, *duplicate_keys):
            self._members.pop(key, None)
        self._artist_albums.pop(artist_rating_key, None)
        return outcome | {
            "outcome": "verified" if verified else "unverified",
            "verification": findings,
        }

    def _verify(
        self,
        *,
        artist_rating_key: str,
        primary: PlexAlbum,
        duplicate_keys: Sequence[str],
        expected: Sequence[str],
    ) -> tuple[bool, dict[str, Any]]:
        """The primary holds exactly the union; no duplicate remains; artist and title kept."""

        try:
            present = {
                album.rating_key: album
                for album in self._client.read_albums([primary.rating_key, *duplicate_keys])
            }
            tracks = self._client.list_album_tracks(primary.rating_key)
        except (PlexIntegrationError, ValueError, TypeError) as exc:
            return False, {"error": str(exc) or type(exc).__name__}
        current = present.get(primary.rating_key)
        track_keys = {track.rating_key for track in tracks}
        expected_keys = set(expected)
        findings = {
            "primary_present": current is not None,
            "duplicates_remaining": [key for key in duplicate_keys if key in present],
            "track_count": len(track_keys),
            "expected_track_count": len(expected_keys),
            "missing_tracks": sorted(expected_keys - track_keys, key=rating_key_order)[:100],
            "unexpected_tracks": sorted(track_keys - expected_keys, key=rating_key_order)[:100],
            "tracks_under_primary": all(
                track.parent_rating_key in {None, primary.rating_key} for track in tracks
            ),
            "title_unchanged": current is not None and current.title == primary.title,
            "artist_unchanged": current is not None
            and current.artist_rating_key in {None, artist_rating_key},
        }
        verified = bool(
            findings["primary_present"]
            and not findings["duplicates_remaining"]
            and track_keys == expected_keys
            and findings["tracks_under_primary"]
            and findings["title_unchanged"]
            and findings["artist_unchanged"]
        )
        return verified, findings

    # -- exact release cohorts -----------------------------------------------------------------

    def exact_cohort(
        self,
        *,
        artist_rating_key: str,
        parents: Sequence[str],
        expected_tracks: set[str],
        expected_paths: set[str],
        path_key: Callable[[str], str],
        expected_members: frozenset[tuple[str, str]] | None = None,
        on_dispatch: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        """Merge one exact release cohort's parents (their membership is exactly the cohort).

        Returns ``{"status": "merged" | "skipped", ...}``: ``skipped`` names why (``wider``,
        ``unreadable``, ``keep_separate``).
        """

        if not self.supported():
            return {"status": "skipped", "reason": "unreadable"}
        containers: list[_Container] = []
        for parent in parents:
            tracks = self._tracks_of(parent)
            if tracks is None:
                return {"status": "skipped", "reason": "unreadable"}
            containers.append(
                _Container(
                    album=PlexAlbum(
                        rating_key=parent, title="", artist_rating_key=None, artist_title=None
                    ),
                    tracks=tracks,
                    artifact=True,
                    not_artifact_reason=None,
                )
            )
        actual_tracks = {track.rating_key for container in containers for track in container.tracks}
        actual_paths = {
            path_key(path)
            for container in containers
            for track in container.tracks
            for path in (track.file_paths or (track.file_path,))
        }
        exact_parents = all(
            track.parent_rating_key == container.album.rating_key
            for container in containers
            for track in container.tracks
        )
        if actual_tracks != expected_tracks or actual_paths != expected_paths or not exact_parents:
            return {"status": "skipped", "reason": "wider"}
        if expected_members is not None and expected_members != {
            (track.rating_key, container.album.rating_key)
            for container in containers
            for track in container.tracks
        }:
            return {"status": "skipped", "reason": "unconfirmed"}
        try:
            albums = {album.rating_key: album for album in self._client.read_albums(parents)}
        except (PlexIntegrationError, ValueError, TypeError):
            return {"status": "skipped", "reason": "unreadable"}
        if set(albums) != set(parents):
            return {"status": "skipped", "reason": "unreadable"}
        for container in containers:
            container.album = albums[container.album.rating_key]
        artist_title = next(
            (album.artist_title for album in albums.values() if album.artist_title), None
        )
        analysis = self._decide(artist_rating_key, artist_title, list(albums.values()))
        if analysis.decision.status != "consolidate":
            return {
                "status": "skipped",
                "reason": "keep_separate",
                "keep_separate_reasons": list(analysis.decision.keep_separate_reasons),
            }
        primary = min(
            containers,
            key=lambda container: (
                -len(container.tracks),
                *rating_key_order(container.album.rating_key),
            ),
        )
        duplicates = [container for container in containers if container is not primary]
        return {
            "status": "merged",
            "outcome": self.merge(
                cause=EXACT_RELEASE_COHORT,
                on_dispatch=on_dispatch,
                artist_rating_key=artist_rating_key,
                artist_title=artist_title,
                folder=None,
                primary=primary,
                duplicates=duplicates,
            ),
        }

    # -- 0.9.10: the pieces of an album that a confirmed sync took apart ------------------------

    def where(self, tracks: Sequence[str]) -> dict[str, tuple[str, str]] | None:
        """``{track: (its album, its artist)}`` as Plex has it now; None: no answer."""

        try:
            found = self._client.list_tracks_by_rating_keys(tracks, is_cancelled=self._is_cancelled)
        except (PlexIntegrationError, ValueError, TypeError, AttributeError):
            return None
        return {
            track.rating_key: (track.parent_rating_key or "", track.artist_rating_key or "")
            for track in found
        }

    def _holding(self, albums: Mapping[str, frozenset[str]]) -> list[_Container]:
        """The albums, read now, if each holds exactly these tracks."""

        containers = []
        for key, expected in albums.items():
            tracks = self._client.list_album_tracks(key)
            if {track.rating_key for track in tracks} != expected or any(
                track.parent_rating_key != key for track in tracks
            ):
                raise AlbumsChanged("An album in Plex holds other songs by now.")
            bare = PlexAlbum(rating_key=key, title="", artist_rating_key=None, artist_title=None)
            containers.append(
                _Container(album=bare, tracks=tracks, artifact=True, not_artifact_reason=None)
            )
        return containers

    def put_together(
        self,
        pieces: Mapping[str, frozenset[str]],
        *,
        before: Container[str] | None,
        into: tuple[str, frozenset[str]] | None = None,
        on_dispatch: Callable[[], object] | None = None,
    ) -> tuple[str, list[dict[str, Any]]]:
        """Merge ``pieces`` (``{album: its tracks}``) into one of them, or ``into`` the album that
        the confirmed rows named. ``before``: every album before the sync; None: not known.

        The pieces were one album before the sync, so no rule about editions or years keeps them
        apart now. An album that was there before keeps those rules. What the albums hold is read
        here and once more right before the request. Returns the album that holds all of them ("":
        they are not all together) and the journaled outcomes."""

        if (
            before is None
            or not self.supported()
            or self._cancelled()
            or any(key in before for key in pieces)
            or (into is not None and into[0] not in before)
        ):
            return "", []
        held = dict(pieces) if into is None else {into[0]: into[1], **pieces}
        try:
            containers = self._holding(held)
            albums = {album.rating_key: album for album in self._client.read_albums(list(held))}
        except (PlexIntegrationError, ValueError, TypeError):
            return "", []
        artists = {album.artist_rating_key for album in albums.values()}
        titles = {unify_punctuation(album.title).casefold() for album in albums.values()}
        if albums.keys() != held.keys() or len(artists) != 1 or None in artists or len(titles) != 1:
            return "", []
        for container in containers:
            container.album = albums[container.album.rating_key]
        artist_key = cast(str, artists.pop())
        artist = next((album.artist_title for album in albums.values() if album.artist_title), None)
        if into is None:
            containers.sort(
                key=lambda one: (-len(one.tracks), *rating_key_order(one.album.rating_key))
            )
        else:
            containers[0].artifact = False
            decision = self._decide(artist_key, artist, list(albums.values())).decision
            if decision.status != "consolidate":
                return "", []
        primary, rest = containers[0], containers[1:]
        outcomes: list[dict[str, Any]] = []
        for start in range(0, len(rest), _MOST_DUPLICATES):
            part = rest[start : start + _MOST_DUPLICATES]
            now = {one.album.rating_key: frozenset(one.track_keys) for one in (primary, *part)}

            def check(now: dict[str, frozenset[str]] = now) -> None:
                self._holding(now)
                if on_dispatch is not None:
                    on_dispatch()

            outcomes.append(
                self.merge(
                    cause=OWN_PIECES,
                    artist_rating_key=artist_key,
                    artist_title=artist,
                    folder=None,
                    primary=primary,
                    duplicates=part,
                    on_dispatch=check,
                )
            )
            if outcomes[-1]["outcome"] != "verified":
                return "", outcomes
            primary.tracks += tuple(track for one in part for track in one.tracks)
        return primary.album.rating_key, outcomes

    # -- 0.7.89: containers a Various Artists album's tracks left ------------------------------

    def merge_leftovers(
        self,
        moves: Mapping[str, str],
        *,
        folders: Mapping[str, str] | None = None,
        merge: bool = True,
    ) -> dict[str, Any]:
        """Merge each emptied container (``moves``: its rating key -> the album the tracks
        joined) into that album; see the module. Read before anything is merged; every merge is
        journaled and verified."""

        report: dict[str, Any] = {
            "checked": self.supported(),
            "candidate_count": len(moves),
            "merged": [],
            "gone": [],
            "kept": [],
        }
        wanted = {key: value for key, value in moves.items() if key and value and key != value}
        if not wanted or not report["checked"]:
            return report
        try:
            albums = {
                album.rating_key: album
                for album in self._client.read_albums(sorted({*wanted, *wanted.values()}))
            }
        except (PlexIntegrationError, ValueError, TypeError):
            report["kept"] = [
                {"rating_key": key, **self._leftover_reason("unreadable")} for key in sorted(wanted)
            ]
            return report
        for leftover, target in sorted(wanted.items(), key=lambda pair: rating_key_order(pair[0])):
            album = albums.get(leftover)
            if album is None:
                report["gone"].append(leftover)
                continue
            if self._cancelled():
                report["kept"].append(
                    {"rating_key": leftover, **self._leftover_reason("cancelled")}
                )
                continue
            primary = albums.get(target)
            if primary is None:
                report["kept"].append(
                    {"rating_key": leftover, **self._leftover_reason("target_missing")}
                )
                continue
            if agent_album_guid(album.guid) is not None:
                report["kept"].append(
                    {"rating_key": leftover, **self._leftover_reason("agent_match")}
                )
                continue
            if album_title_identity(album.title).key != album_title_identity(primary.title).key:
                report["kept"].append(
                    {"rating_key": leftover, **self._leftover_reason("other_title")}
                )
                continue
            tracks = self._tracks_of(leftover)
            primary_tracks = self._tracks_of(target)
            if tracks is None or primary_tracks is None:
                report["kept"].append(
                    {"rating_key": leftover, **self._leftover_reason("unreadable")}
                )
                continue
            if tracks:
                report["kept"].append(
                    {"rating_key": leftover, **self._leftover_reason("holds_tracks")}
                )
                continue
            if not merge or self.left_out(
                (track.rating_key for track in primary_tracks), (target, leftover)
            ):
                report["kept"].append(
                    {"rating_key": leftover, "reason": "merge_disabled"}
                    | {"message": REMAINING_REASONS["merge_disabled"]}
                )
                continue
            report["merged"].append(
                self.merge(
                    cause=VARIOUS_ARTISTS_LEFTOVER,
                    artist_rating_key=str(primary.artist_rating_key or ""),
                    artist_title=primary.artist_title,
                    folder=(folders or {}).get(leftover),
                    primary=_Container(
                        album=primary,
                        tracks=primary_tracks,
                        artifact=False,
                        not_artifact_reason="target",
                    ),
                    duplicates=[
                        _Container(album=album, tracks=(), artifact=True, not_artifact_reason=None)
                    ],
                )
            )
        return report

    @staticmethod
    def _leftover_reason(code: str) -> dict[str, Any]:
        return {"reason": code, "message": LEFTOVER_REASONS[code]}

    # -- same-folder splits --------------------------------------------------------------------

    def same_folder_splits(
        self,
        tracks: Sequence[SplitTrack],
        *,
        reparented: set[str],
        pre_edit_parents: set[str],
        watermark: str | None,
        require_watermark: bool = False,
        merge: bool = True,
    ) -> dict[str, Any]:
        """Check (and repair) the same-folder album splits of the operation's tracks.

        A cohort is the operation's tracks of one Plex artist, one folder, one album-artist
        identity and one album-title identity (with its editions) of which at least one was
        reparented by the operation. ``require_watermark`` (the unification's own check): no
        container is this operation's artifact unless the start was read.
        """

        cohorts: dict[tuple[str, str, str, str, frozenset[str]], list[SplitTrack]] = {}
        for track in tracks:
            identity = album_title_identity(track.album)
            key = (
                track.artist_rating_key,
                track.folder_key,
                artist_identity_key(track.album_artist),
                identity.key,
                identity.editions,
            )
            cohorts.setdefault(key, []).append(track)
        relevant = [
            (key, members)
            for key, members in sorted(cohorts.items(), key=lambda entry: entry[0][:4])
            if any(member.rating_key in reparented for member in members)
            and not album_title_identity(members[0].album).placeholder
        ]
        report: dict[str, Any] = {
            "checked": self.supported(),
            "cohort_count": min(len(relevant), MAX_SPLIT_COHORTS),
            "split_count": 0,
            "merged": [],
            "remaining": [],
            "kept_separate_count": 0,
            "watermark": watermark,
        }
        if not report["checked"]:
            report["cohort_count"] = 0
            return report
        if len(relevant) > MAX_SPLIT_COHORTS:
            report["remaining"].append(
                {"reason": "limit", "message": REMAINING_REASONS["limit"]}
                | {"unchecked_cohort_count": len(relevant) - MAX_SPLIT_COHORTS}
            )
        report["cross_artist"] = cross_artist_splits(tracks, reparented)
        seen_groups: set[tuple[str, str, str, frozenset[str]]] = set()
        for key, members in relevant[:MAX_SPLIT_COHORTS]:
            artist_key, folder, _artist_identity, title_key, editions = key
            # Cohorts of two album-artist spellings under one Plex artist share their containers.
            if (artist_key, folder, title_key, editions) in seen_groups:
                continue
            seen_groups.add((artist_key, folder, title_key, editions))
            if self._cancelled():
                report["remaining"].append({"reason": "cancelled"})
                break
            entry = self._same_folder_group(
                artist_key,
                folder,
                title_key,
                editions,
                members,
                reparented=reparented,
                pre_edit_parents=pre_edit_parents,
                watermark=watermark,
                require_watermark=require_watermark,
                merge=merge,
            )
            if entry is None:
                continue
            if entry.get("unchecked") is not None:
                report["remaining"].append(
                    cast(dict[str, Any], entry["unchecked"]) | {"own": False}
                )
                continue
            report["split_count"] += 1
            if entry.get("outcome") is not None:
                report["merged"].append(entry["outcome"])
            if entry.get("remaining") is not None:
                remaining = cast(dict[str, Any], entry["remaining"])
                # Whether a container of this operation's own is still apart (``attention``).
                remaining["own"] = entry.get("outcome") is None and any(
                    container.get("artifact")
                    for container in cast(list[dict[str, Any]], remaining.get("containers", []))
                )
                report["remaining"].append(remaining)
                if remaining.get("reason") == "keep_separate":
                    report["kept_separate_count"] += 1
        return report

    def _same_folder_group(
        self,
        artist_key: str,
        folder: str,
        title_key: str,
        editions: frozenset[str],
        members: Sequence[SplitTrack],
        *,
        reparented: set[str],
        pre_edit_parents: set[str],
        watermark: str | None,
        require_watermark: bool,
        merge: bool,
    ) -> dict[str, Any] | None:
        if artist_key not in self._artist_albums:
            try:
                # Every container the catalog lists under the artist: /children would leave out
                # the ones Plex files as compilations or live albums (0.7.69).
                self._artist_albums[artist_key] = self._client.list_albums_of_artist(
                    self._library_key, artist_key
                )
            except (PlexIntegrationError, ValueError, TypeError):
                self._artist_albums[artist_key] = None
        listed = self._artist_albums[artist_key]
        if listed is None:
            sample = members[0]
            return {
                "unchecked": {
                    "group_id": group_id_for(artist_key, title_key),
                    "artist": None,
                    "artist_rating_key": artist_key,
                    "title": sample.album,
                    "folder": str(PurePosixPath(normalize_plex_path(sample.plex_path)).parent),
                    "containers": [],
                }
                | self._reason("albums_unreadable")
            }
        same_title = [
            album
            for album in listed
            if (identity := album_title_identity(album.title)).key == title_key
            and identity.editions == editions
        ]
        if len(same_title) < 2:
            return None
        containers: list[_Container] = []
        unreadable = False
        for album in sorted(same_title, key=lambda value: rating_key_order(value.rating_key)):
            tracks = self._tracks_of(album.rating_key)
            if tracks is None:
                unreadable = True
                continue
            if not any(folder in _track_folders(track) for track in tracks):
                continue
            reason = self._not_artifact_reason(
                album,
                tracks,
                reparented=reparented,
                pre_edit_parents=pre_edit_parents,
                watermark=watermark,
                require_watermark=require_watermark,
            )
            containers.append(
                _Container(
                    album=album, tracks=tracks, artifact=reason is None, not_artifact_reason=reason
                )
            )
        if len(containers) < 2:
            return None
        artist_title = next(
            (album.artist_title for album in same_title if album.artist_title), None
        )
        sample = members[0]
        base: dict[str, Any] = {
            "group_id": group_id_for(artist_key, title_key),
            "artist": artist_title,
            "artist_rating_key": artist_key,
            "title": sample.album,
            "folder": str(PurePosixPath(normalize_plex_path(sample.plex_path)).parent),
            "containers": [
                {
                    "rating_key": container.album.rating_key,
                    "guid": container.album.guid,
                    "track_count": len(container.tracks),
                    "artifact": container.artifact,
                    "not_artifact_reason": container.not_artifact_reason,
                }
                for container in containers
            ],
        }
        self._note(f"Album split · {artist_title or artist_key} - {sample.album}")
        if self.left_out(
            (track.rating_key for container in containers for track in container.tracks),
            (container.album.rating_key for container in containers),
        ):
            return {"remaining": base | self._reason("merge_disabled")}
        if unreadable:
            return {"remaining": base | self._reason("unreadable")}
        artifacts = [container for container in containers if container.artifact]
        if not artifacts:
            start_unknown = require_watermark and watermark is None
            return {
                "remaining": base
                | self._reason("start_unknown" if start_unknown else "not_this_operation")
            }
        analysis = self._decide(artist_key, artist_title, [c.album for c in containers])
        kept_apart: dict[str, Any] | None = None
        if analysis.decision.status != "consolidate":
            kept_apart = (
                base
                | self._reason("keep_separate")
                | {"keep_separate_reasons": list(analysis.decision.keep_separate_reasons)}
            )
            if len(artifacts) < 2 or len(artifacts) == len(containers):
                return {"remaining": kept_apart}
            # The containers that were there before stay apart from this operation's; its own
            # containers (one per reparenting edit) are still one album when the rules agree.
            analysis = self._decide(artist_key, artist_title, [c.album for c in artifacts])
            if analysis.decision.status != "consolidate":
                return {"remaining": kept_apart}
            containers = artifacts
        primary = self._primary(containers, analysis)
        duplicates = [c for c in artifacts if c is not primary]
        left = [c for c in containers if c is not primary and not c.artifact]
        if not duplicates:
            return {"remaining": base | self._reason("not_this_operation")}
        if not merge:
            return {"remaining": base | self._reason("merge_disabled")}
        if self._cancelled():
            return {"remaining": base | self._reason("cancelled")}
        outcome = self.merge(
            cause=SAME_FOLDER_SPLIT,
            artist_rating_key=artist_key,
            artist_title=artist_title,
            folder=base["folder"],
            primary=primary,
            duplicates=duplicates,
        )
        result: dict[str, Any] = {"outcome": outcome}
        if kept_apart is not None:
            result["remaining"] = kept_apart
        elif left:
            result["remaining"] = (
                base
                | self._reason("not_this_operation")
                | {"rating_keys": [c.album.rating_key for c in left]}
            )
        return result

    @staticmethod
    def _reason(code: str) -> dict[str, Any]:
        return {"reason": code, "message": REMAINING_REASONS[code]}

    @staticmethod
    def _not_artifact_reason(
        album: PlexAlbum,
        tracks: Sequence[PlexTrack],
        *,
        reparented: set[str],
        pre_edit_parents: set[str],
        watermark: str | None,
        require_watermark: bool,
    ) -> str | None:
        """Why this container is not proven to be the operation's own (``None``: it is)."""

        if agent_album_guid(album.guid) is not None:
            return "agent_match"
        if not tracks or any(track.rating_key not in reparented for track in tracks):
            return "holds_other_tracks"
        if album.rating_key in pre_edit_parents:
            return "existed_before_the_edits"
        if watermark is None:
            return "start_unknown" if require_watermark else None
        if not album.rating_key.isdigit() or int(album.rating_key) <= int(watermark):
            return "created_before_the_operation"
        return None


def cross_artist_splits(tracks: Sequence[SplitTrack], reparented: set[str]) -> list[dict[str, Any]]:
    """Folders whose tracks of one album title sit under two or more Plex artists.

    Read-only and informational: Plex files an album under its album artist, so files of one
    folder whose album-artist tags name different artists ("Blink" and "blink\u2010182") are
    listed as two albums of two artists. Only the tags can change that; nothing is merged.
    """

    groups: dict[tuple[str, str, frozenset[str]], list[SplitTrack]] = {}
    for track in tracks:
        identity = album_title_identity(track.album)
        if identity.placeholder:
            continue
        groups.setdefault((track.folder_key, identity.key, identity.editions), []).append(track)
    found: list[dict[str, Any]] = []
    for members in groups.values():
        artists = {member.artist_rating_key for member in members}
        if len(artists) < 2 or not any(member.rating_key in reparented for member in members):
            continue
        by_artist: dict[str, dict[str, int]] = {}
        for member in members:
            spellings = by_artist.setdefault(member.artist_rating_key, {})
            spellings[member.album_artist] = spellings.get(member.album_artist, 0) + 1
        found.append(
            {
                "folder": str(PurePosixPath(normalize_plex_path(members[0].plex_path)).parent),
                "title": members[0].album,
                "artists": [
                    {
                        "artist_rating_key": artist,
                        "album_artist_tags": dict(sorted(spellings.items())),
                        "track_count": sum(spellings.values()),
                    }
                    for artist, spellings in sorted(
                        by_artist.items(), key=lambda entry: rating_key_order(entry[0])
                    )
                ],
                "message": (
                    "The album-artist tags of this folder's files differ, so Plex lists the "
                    f"album under {len(artists)} artists. Make the album-artist tags agree to "
                    "file them as one album; nothing was merged."
                ),
            }
        )
    return sorted(found, key=lambda entry: (entry["folder"].casefold(), entry["title"]))


def summarize(
    exact: Sequence[dict[str, Any]],
    split_report: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """The ``album_consolidation_*`` fields of a sync or unification result."""

    merged = [*exact, *cast(list[dict[str, Any]], (split_report or {}).get("merged", []))]
    counts = {
        outcome: sum(item.get("outcome") == outcome for item in merged)
        for outcome in ("verified", "unverified", "failed")
    }
    return {
        "album_consolidation_checked": bool(split_report and split_report.get("checked")),
        "album_consolidation_split_count": int((split_report or {}).get("split_count", 0)),
        "album_consolidation_verified_count": counts["verified"],
        "album_consolidation_unverified_count": counts["unverified"],
        "album_consolidation_failed_count": counts["failed"],
        "album_consolidation_kept_separate_count": int(
            (split_report or {}).get("kept_separate_count", 0)
        ),
        "album_consolidation_items": merged,
        "album_consolidation_remaining": list((split_report or {}).get("remaining", [])),
        "album_consolidation_remaining_count": sum(
            1
            for item in (split_report or {}).get("remaining", [])
            if isinstance(item, dict) and item.get("reason") not in {"limit"}
        ),
        "album_consolidation_own_split_remaining_count": sum(
            1
            for item in (split_report or {}).get("remaining", [])
            if isinstance(item, dict) and item.get("own") is True
        ),
        "album_consolidation_cross_artist": list((split_report or {}).get("cross_artist", [])),
        "album_consolidation_watermark": (split_report or {}).get("watermark"),
    }


__all__ = [
    "EXACT_RELEASE_COHORT",
    "HELD_IN_FOLDERS",
    "LEFTOVER_REASONS",
    "MAX_SPLIT_COHORTS",
    "OWN_PIECES",
    "REMAINING_REASONS",
    "SAME_FOLDER_SPLIT",
    "VARIOUS_ARTISTS_LEFTOVER",
    "AlbumsChanged",
    "MergeableSplits",
    "PlexAlbumSplitRepair",
    "SplitTrack",
    "album_watermark",
    "cross_artist_splits",
    "folder_key",
    "held_splits",
    "rating_keys_in",
    "record_held_splits",
    "summarize",
]
