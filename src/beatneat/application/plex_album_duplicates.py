"""Read-only audit of Plex artists that list the same album more than once (0.7.44).

The audit reads the configured music library's album containers in pages (``type=9``, 2,000
per request), groups them by album artist (the Plex artist) and the album-title identity of
``domain/plex_album_duplicates``, and, for the groups of the requested page only, reads each
container's tracks, maps their files to local paths, takes the album tags of every member file
from its current inventory row (or, bounded, from the file), samples the MusicBrainz release ids
of up to three files per container (the first, middle and last,
``MUSICBRAINZ_SAMPLES_PER_CONTAINER``), and decides whether the group can be consolidated.

Nothing here writes: not Plex, not the database, not a media file. The merge, its journal and
its verification live in ``automation/plex_album_duplicate_operations``.
"""

from __future__ import annotations

import os
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path, PurePath
from threading import Lock
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.plex_integration import (
    PlexAlbum,
    PlexClient,
    PlexIntegrationError,
    PlexPathMapper,
    PlexTrack,
)
from beatneat.audio.media import inspect_media
from beatneat.audio.release_identity import ReleaseIdentifiers, read_release_identifiers
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.domain.duplicate_copies import display_folder
from beatneat.domain.plex_album_duplicates import (
    KEEP_SEPARATE_REASONS,
    ContainerFacts,
    GroupDecision,
    TrackTags,
    album_title_identity,
    artist_identity_key,
    decide_group,
    rating_key_order,
    tag_disagreements,
)

MAX_WORKERS: Final = 8
_INVENTORY_BATCH: Final = 400
_UNUSABLE_INVENTORY_STATES: Final = ("unavailable", "error")
CONTAINER_UNREADABLE: Final = "container_unreadable"
REASON_MESSAGES: Final[Mapping[str, str]] = {
    **KEEP_SEPARATE_REASONS,
    CONTAINER_UNREADABLE: "Plex did not return a container's complete track list.",
}

TagReader = Callable[[str], TrackTags | None]
IdentifierReader = Callable[[str], ReleaseIdentifiers]


@dataclass(frozen=True, slots=True)
class CandidateGroup:
    """Two or more album containers of one Plex artist whose titles name one album."""

    artist_rating_key: str
    artist_title: str | None
    title_key: str
    albums: tuple[PlexAlbum, ...]

    @property
    def group_id(self) -> str:
        return group_id_for(self.artist_rating_key, self.title_key)

    @property
    def title(self) -> str:
        return min(self.albums, key=lambda album: rating_key_order(album.rating_key)).title


def group_id_for(artist_rating_key: str, title_key: str) -> str:
    return f"{artist_rating_key}:{title_key}"


def parse_group_id(group_id: str) -> tuple[str, str]:
    """``"<artist rating key>:<title key>"`` -> its two parts, validated."""

    artist, separator, title_key = group_id.strip().partition(":")
    if (
        not separator
        or not artist.isdigit()
        or len(artist) > 20
        or not title_key
        or len(title_key) > 1_000
        or any(character.isspace() for character in title_key)
    ):
        raise ValueError(f"Invalid duplicate-album group id: {group_id!r}.")
    return artist, title_key


def group_catalog(
    albums: Iterable[PlexAlbum],
    *,
    artist_rating_keys: Iterable[str] | None = None,
    artist_names: Iterable[str] | None = None,
) -> list[CandidateGroup]:
    """Group album containers by Plex artist and title key; only groups of two or more."""

    wanted_keys = None if artist_rating_keys is None else set(artist_rating_keys)
    wanted_names = (
        None
        if artist_names is None
        else {artist_identity_key(name) for name in artist_names if name.strip()}
    )
    grouped: dict[tuple[str, str], list[PlexAlbum]] = {}
    titles: dict[str, str | None] = {}
    for album in albums:
        artist = album.artist_rating_key
        if artist is None:
            continue
        if wanted_keys is not None and artist not in wanted_keys:
            continue
        if wanted_names is not None and artist_identity_key(album.artist_title) not in wanted_names:
            continue
        identity = album_title_identity(album.title)
        grouped.setdefault((artist, identity.key), []).append(album)
        titles.setdefault(artist, album.artist_title)
    groups = [
        CandidateGroup(
            artist_rating_key=artist,
            artist_title=titles.get(artist),
            title_key=title_key,
            albums=tuple(sorted(members, key=lambda album: rating_key_order(album.rating_key))),
        )
        for (artist, title_key), members in grouped.items()
        if len(members) > 1
    ]
    return sorted(
        groups,
        key=lambda group: (
            artist_identity_key(group.artist_title),
            rating_key_order(group.artist_rating_key),
            group.title_key,
        ),
    )


def catalog_facts(group: CandidateGroup) -> list[ContainerFacts]:
    """Facts known from the album catalog alone (no tracks, folders or tags)."""

    return [
        ContainerFacts(
            rating_key=album.rating_key,
            title=album.title,
            year=album.year,
            guid=album.guid,
            track_count=0,
            folders=(),
        )
        for album in group.albums
    ]


def catalog_decision(group: CandidateGroup) -> GroupDecision:
    """The decision from the catalog alone; tags, folders and track counts can still change it."""

    return decide_group(catalog_facts(group), artist_title=group.artist_title)


class TagReadBudget:
    """A thread-safe cap on file tag reads for one audit call."""

    def __init__(self, limit: int) -> None:
        self.limit = max(0, int(limit))
        self.used = 0
        self.refused = 0
        self._lock = Lock()

    def take(self) -> bool:
        with self._lock:
            if self.used >= self.limit:
                self.refused += 1
                return False
            self.used += 1
            return True

    def document(self) -> dict[str, int | bool]:
        return {
            "limit": self.limit,
            "used": self.used,
            "refused": self.refused,
            "capped": self.refused > 0,
        }


MUSICBRAINZ_SAMPLES_PER_CONTAINER: Final = 3


def musicbrainz_sample(paths: Sequence[str | None]) -> list[str]:
    """The files whose MusicBrainz ids are read: the first, middle and last of a container."""

    local = [path for path in paths if path is not None]
    if len(local) <= MUSICBRAINZ_SAMPLES_PER_CONTAINER:
        return local
    positions = (0, len(local) // 2, len(local) - 1)
    return [local[position] for position in positions]


def read_file_album_tags(path: str) -> TrackTags | None:
    """The album tags of one file read from the file itself (``None`` when unreadable)."""

    try:
        result = inspect_media(path)
    except (OSError, ValueError, TypeError):
        return None
    if result.status not in {"ok", "no_id3", "no_tags"}:
        return None
    metadata = result.metadata
    year = metadata.year
    if year is None and metadata.date and metadata.date[:4].isdigit():
        year = int(metadata.date[:4])
    return TrackTags(
        path=path,
        album_artist=metadata.album_artist,
        album=metadata.album,
        year=year,
        source="tags",
    )


class ArtistAliases:
    """Provider-backed artist aliases (MusicBrainz) from the local alias graph, cached."""

    def __init__(self, session_factory: sessionmaker[Session] | None) -> None:
        self._session_factory = session_factory
        self._cache: dict[str, frozenset[str]] = {}
        self._lock = Lock()

    def _aliases(self, name: str) -> frozenset[str]:
        key = artist_identity_key(name)
        with self._lock:
            cached = self._cache.get(key)
        if cached is not None:
            return cached
        aliases: frozenset[str] = frozenset()
        if self._session_factory is not None:
            try:
                with self._session_factory() as session:
                    names = IdentificationWorkRepository(session).provider_artist_aliases_for_name(
                        provider="musicbrainz", alias=name
                    )
                aliases = frozenset(artist_identity_key(alias) for alias in names) - {""}
            except Exception:  # an alias graph that cannot be read proves nothing
                aliases = frozenset()
        with self._lock:
            self._cache[key] = aliases
        return aliases

    def same_artist(self, left: str, right: str) -> bool:
        left_key, right_key = artist_identity_key(left), artist_identity_key(right)
        if not left_key or not right_key:
            return False
        if left_key == right_key:
            return True
        return right_key in self._aliases(left) or left_key in self._aliases(right)


@dataclass(slots=True)
class ContainerDetail:
    """One container's tracks, their local paths and the tags of the member files."""

    album: PlexAlbum
    tracks: tuple[PlexTrack, ...] = ()
    local_paths: tuple[str | None, ...] = ()
    tags: tuple[TrackTags, ...] = ()
    error: str | None = None

    def songs(self) -> list[dict[str, Any]]:
        """The ordered song list the person can compare before a merge."""
        return [
            {
                "rating_key": track.rating_key,
                "title": track.title,
                "number": track.track_number,
                "duration_ms": track.duration_ms,
            }
            for track in self.tracks
        ]

    @property
    def folders(self) -> tuple[str, ...]:
        folders: dict[str, None] = {}
        for track, local in zip(self.tracks, self.local_paths, strict=True):
            if local is not None:
                folders.setdefault(display_folder(local), None)
            else:
                folders.setdefault(str(PurePath(track.file_path).parent), None)
        return tuple(folders)

    @property
    def formats(self) -> dict[str, int]:
        counts: Counter[str] = Counter()
        for track in self.tracks:
            suffix = os.path.splitext(track.file_path)[1].lower().lstrip(".")
            counts[suffix or "unknown"] += 1
        return dict(sorted(counts.items()))

    def facts(self) -> ContainerFacts:
        return ContainerFacts(
            rating_key=self.album.rating_key,
            title=self.album.title,
            year=self.album.year,
            guid=self.album.guid,
            track_count=len(self.tracks),
            folders=self.folders,
            formats=tuple(self.formats),
            tracks=self.tags,
        )


@dataclass(slots=True)
class GroupAnalysis:
    """One group with its container details, the decision and the tag disagreements."""

    group: CandidateGroup
    containers: list[ContainerDetail]
    decision: GroupDecision
    disagreements: dict[str, Any]
    errors: list[dict[str, str]] = field(default_factory=list)

    @property
    def group_id(self) -> str:
        return self.group.group_id

    def track_keys(self) -> dict[str, list[str]]:
        return {
            detail.album.rating_key: sorted(
                (track.rating_key for track in detail.tracks), key=rating_key_order
            )
            for detail in self.containers
        }

    def document(self, *, include_track_keys: bool = False) -> dict[str, Any]:
        decision = self.decision
        primary = decision.primary_rating_key
        sources: Counter[str] = Counter(
            tag.source for detail in self.containers for tag in detail.tags
        )
        containers = []
        for detail in self.containers:
            album = detail.album
            identity = album_title_identity(album.title)
            entry: dict[str, Any] = {
                "rating_key": album.rating_key,
                "title": album.title,
                "year": album.year,
                "guid": album.guid,
                "agent_matched": detail.facts().agent_guid is not None,
                "track_count": len(detail.tracks),
                "songs": detail.songs(),
                "folders": list(detail.folders),
                "formats": detail.formats,
                "editions": sorted(identity.editions),
                "disc_suffix": identity.disc_suffix,
                "added_at": album.added_at,
                "view_count": album.view_count,
                "user_rating": album.user_rating,
                "role": (
                    "primary"
                    if album.rating_key == primary
                    else "duplicate"
                    if album.rating_key in decision.duplicate_rating_keys
                    else None
                ),
                "error": detail.error,
            }
            if include_track_keys:
                entry["track_rating_keys"] = sorted(
                    (track.rating_key for track in detail.tracks), key=rating_key_order
                )
            containers.append(entry)
        return {
            "group_id": self.group_id,
            "artist": {
                "rating_key": self.group.artist_rating_key,
                "title": self.group.artist_title,
            },
            "title": self.group.title,
            "title_key": self.group.title_key,
            "container_count": len(self.containers),
            "track_count": sum(len(detail.tracks) for detail in self.containers),
            "containers": containers,
            **decision.document(),
            "keep_separate_messages": [
                {"code": code, "message": REASON_MESSAGES.get(code, code)}
                for code in decision.keep_separate_reasons
            ],
            "tag_disagreements": self.disagreements,
            "tag_sources": {
                "inventory": sources.get("inventory", 0),
                "tags": sources.get("tags", 0),
                "unknown": sources.get("unknown", 0),
                "musicbrainz_read": sum(
                    tag.musicbrainz_read for detail in self.containers for tag in detail.tags
                ),
            },
            "errors": self.errors,
        }


class PlexAlbumDuplicateAuditor:
    """Read-only grouping and analysis of duplicate album containers in one music library."""

    def __init__(
        self,
        client: PlexClient,
        *,
        library_key: str,
        mapper: PlexPathMapper | None,
        session_factory: sessionmaker[Session] | None,
        aliases: ArtistAliases | None = None,
        tag_reader: TagReader = read_file_album_tags,
        identifier_reader: IdentifierReader = read_release_identifiers,
        max_workers: int = MAX_WORKERS,
        various_artists_folder_proof: bool = False,
    ) -> None:
        self._client = client
        # 0.7.89 (plex_various_artists_tag_authority enforce): one folder's Various Artists
        # tracks prove its split containers one album (domain decide_group).
        self._various_artists_folder_proof = various_artists_folder_proof
        self._library_key = library_key
        self._mapper = mapper
        self._session_factory = session_factory
        self._aliases = aliases if aliases is not None else ArtistAliases(session_factory)
        self._tag_reader = tag_reader
        self._identifier_reader = identifier_reader
        self._workers = max(1, min(int(max_workers), 16))

    # -- Plex reads ----------------------------------------------------------------------------

    def catalog(
        self,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int | None, str], None] | None = None,
    ) -> tuple[PlexAlbum, ...]:
        return self._client.list_albums(
            self._library_key, is_cancelled=is_cancelled, progress=progress
        )

    def artist_groups(self, artist_rating_key: str) -> list[CandidateGroup]:
        """The fresh duplicate groups of one artist (its albums read now, not from a cache).

        0.7.58: from the section listing filtered by the artist (exactly the catalog's albums
        of that artist), not the artist's ``/children``, which leaves out compilations and live
        albums: a group the audit listed is planned with all of its containers.
        """

        albums = self._client.list_albums_of_artist(self._library_key, artist_rating_key)
        return group_catalog(albums, artist_rating_keys=[artist_rating_key])

    def group_now(
        self, artist_rating_key: str, title_key: str, members: Sequence[str]
    ) -> tuple[frozenset[str], dict[str, ContainerDetail]]:
        """0.9.9: the albums Plex lists this moment under one artist and title, and the tracks of
        ``members`` among them, for the look just before a merge.

        One small request for the artist's albums and one for each member's tracks, sent
        together; no tags, never the library. A failed read raises."""

        def albums() -> dict[str, PlexAlbum]:
            return {
                album.rating_key: album
                for album in self._client.list_albums_of_artist(
                    self._library_key, artist_rating_key
                )
                if album.artist_rating_key == artist_rating_key
                and album_title_identity(album.title).key == title_key
            }

        with ThreadPoolExecutor(
            max_workers=min(self._workers, len(members) + 1),
            thread_name_prefix="plex-album-again",
        ) as executor:
            listing = executor.submit(albums)
            tracks = {
                key: executor.submit(self._client.list_album_tracks, key)
                for key in dict.fromkeys(members)
            }
            listed = listing.result()
            # The tracks of an album that is gone, or has another title now, don't matter.
            return frozenset(listed), {
                key: self._detail(listed[key], read.result())
                for key, read in tracks.items()
                if key in listed
            }

    def _detail(self, album: PlexAlbum, tracks: Sequence[PlexTrack]) -> ContainerDetail:
        ordered = tuple(sorted(tracks, key=lambda track: rating_key_order(track.rating_key)))
        return ContainerDetail(
            album=album,
            tracks=ordered,
            local_paths=tuple(self._local_path(track.file_path) for track in ordered),
        )

    def _local_path(self, plex_path: str) -> str | None:
        if self._mapper is None:
            return None
        local = self._mapper.to_windows(plex_path)
        return None if local is None else str(local)

    def _read_containers(
        self, albums: Sequence[PlexAlbum], is_cancelled: Callable[[], bool] | None
    ) -> dict[str, ContainerDetail]:
        def read(album: PlexAlbum) -> ContainerDetail:
            if is_cancelled is not None and is_cancelled():
                return ContainerDetail(album=album, error="cancelled")
            try:
                tracks = self._client.list_album_tracks(album.rating_key)
            except (PlexIntegrationError, ValueError) as exc:
                return ContainerDetail(album=album, error=str(exc) or type(exc).__name__)
            return self._detail(album, tracks)

        if not albums:
            return {}
        with ThreadPoolExecutor(
            max_workers=min(self._workers, len(albums)), thread_name_prefix="plex-album-dupes"
        ) as executor:
            details = list(executor.map(read, albums))
        return {detail.album.rating_key: detail for detail in details}

    # -- tags ----------------------------------------------------------------------------------

    def _inventory_rows(self, paths: Sequence[str]) -> dict[str, Any]:
        if self._session_factory is None or not paths:
            return {}
        keys = {normalize_path(Path(path)): path for path in paths}
        ordered = list(keys)
        rows: dict[str, Any] = {}
        table = InventoryRecordModel.__table__
        with self._session_factory() as session:
            for start in range(0, len(ordered), _INVENTORY_BATCH):
                batch = ordered[start : start + _INVENTORY_BATCH]
                for row in session.execute(
                    select(
                        table.c.path,
                        table.c.normalized_path,
                        table.c.album_artist,
                        table.c.album,
                        table.c.year,
                        table.c.date,
                    ).where(
                        table.c.normalized_path.in_(batch),
                        table.c.status.not_in(_UNUSABLE_INVENTORY_STATES),
                    )
                ).all():
                    rows[str(row.normalized_path)] = row
        return {keys[key]: row for key, row in rows.items() if key in keys}

    def _attach_tags(
        self, details: Sequence[ContainerDetail], budget: TagReadBudget
    ) -> dict[str, int]:
        local_paths = [
            path for detail in details for path in detail.local_paths if path is not None
        ]
        inventory = self._inventory_rows(local_paths)
        tags: dict[str, TrackTags] = {}
        reads: list[str] = []
        for path in local_paths:
            row = inventory.get(path)
            if row is not None:
                year = row.year
                if year is None and row.date and str(row.date)[:4].isdigit():
                    year = int(str(row.date)[:4])
                tags[path] = TrackTags(
                    path=path,
                    album_artist=row.album_artist,
                    album=row.album,
                    year=year,
                    source="inventory",
                )
            elif path not in tags:
                reads.append(path)
        tag_reads = [path for path in dict.fromkeys(reads) if budget.take()]
        identifier_reads: list[str] = []
        for detail in details:
            for sample in musicbrainz_sample(detail.local_paths):
                if budget.take():
                    identifier_reads.append(sample)
        errors = 0

        def read_tags(path: str) -> tuple[str, TrackTags | None]:
            try:
                return path, self._tag_reader(path)
            except Exception:  # one unreadable file never stops the audit
                return path, None

        def read_identifiers(path: str) -> tuple[str, ReleaseIdentifiers | None]:
            try:
                return path, self._identifier_reader(path)
            except Exception:
                return path, None

        jobs = len(tag_reads) + len(identifier_reads)
        identifiers: dict[str, ReleaseIdentifiers | None] = {}
        if jobs:
            with ThreadPoolExecutor(
                max_workers=min(self._workers, jobs), thread_name_prefix="album-dupe-tags"
            ) as executor:
                for path, value in executor.map(read_tags, tag_reads):
                    if value is None:
                        errors += 1
                    else:
                        tags[path] = value
                for path, ids in executor.map(read_identifiers, identifier_reads):
                    identifiers[path] = ids
                    if ids is None:
                        errors += 1
        for detail in details:
            values: list[TrackTags] = []
            for local in detail.local_paths:
                if local is None:
                    continue
                tag = tags.get(local) or TrackTags(
                    path=local, album_artist=None, album=None, year=None, source="unknown"
                )
                ids = identifiers.get(local)
                if local in identifiers:
                    tag = TrackTags(
                        path=tag.path,
                        album_artist=tag.album_artist,
                        album=tag.album,
                        year=tag.year,
                        musicbrainz_album_id=None if ids is None else ids.album_id,
                        musicbrainz_release_group_id=(
                            None if ids is None else ids.release_group_id
                        ),
                        source=tag.source,
                        musicbrainz_read=ids is not None,
                    )
                values.append(tag)
            detail.tags = tuple(values)
        return {
            "inventory_rows": len(inventory),
            "tag_reads": len(tag_reads),
            "musicbrainz_reads": len(identifier_reads),
            "read_errors": errors,
            "outside_mapping": sum(
                path is None for detail in details for path in detail.local_paths
            ),
        }

    # -- analysis ------------------------------------------------------------------------------

    def analysis_of(
        self, group: CandidateGroup, members: Sequence[ContainerDetail]
    ) -> GroupAnalysis:
        """0.7.97 part B: two or more already read containers of ``group`` (a
        same-folder part of a mixed group) decided on their own, as :meth:`analyze` decides a
        whole group."""

        part = CandidateGroup(
            artist_rating_key=group.artist_rating_key,
            artist_title=group.artist_title,
            title_key=group.title_key,
            albums=tuple(detail.album for detail in members),
        )
        facts = [detail.facts() for detail in members]
        decision = decide_group(
            facts,
            artist_title=group.artist_title,
            same_artist=self._aliases.same_artist,
            various_artists_folder_proof=self._various_artists_folder_proof,
        )
        disagreements = tag_disagreements(
            facts,
            primary_rating_key=decision.primary_rating_key
            or min((detail.album.rating_key for detail in members), key=rating_key_order),
        )
        return GroupAnalysis(
            group=part, containers=list(members), decision=decision, disagreements=disagreements
        )

    def analyze(
        self,
        groups: Sequence[CandidateGroup],
        *,
        budget: TagReadBudget,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[list[GroupAnalysis], dict[str, Any]]:
        """Read the containers of these groups and decide each one."""

        started = time.monotonic()
        albums = [album for group in groups for album in group.albums]
        details = self._read_containers(albums, is_cancelled)
        readable = [detail for detail in details.values() if detail.error is None]
        tag_counts = self._attach_tags(readable, budget)
        analyses: list[GroupAnalysis] = []
        for group in groups:
            members = [details[album.rating_key] for album in group.albums]
            errors = [
                {"rating_key": detail.album.rating_key, "message": str(detail.error)}
                for detail in members
                if detail.error is not None
            ]
            decision = decide_group(
                [detail.facts() for detail in members],
                artist_title=group.artist_title,
                same_artist=self._aliases.same_artist,
                various_artists_folder_proof=self._various_artists_folder_proof,
            )
            if errors:
                decision = GroupDecision(
                    status="keep_separate",
                    causes=decision.causes,
                    cause=decision.cause,
                    agent_identity=decision.agent_identity,
                    keep_separate_reasons=(
                        *decision.keep_separate_reasons,
                        CONTAINER_UNREADABLE,
                    ),
                    primary_rating_key=None,
                    duplicate_rating_keys=(),
                    folders_disjoint=decision.folders_disjoint,
                    proof=decision.proof,
                )
            disagreements = tag_disagreements(
                [detail.facts() for detail in members],
                primary_rating_key=decision.primary_rating_key
                or min((detail.album.rating_key for detail in members), key=rating_key_order),
            )
            analyses.append(
                GroupAnalysis(
                    group=group,
                    containers=members,
                    decision=decision,
                    disagreements=disagreements,
                    errors=errors,
                )
            )
        performance = {
            "containers_read": len(details),
            "container_errors": sum(detail.error is not None for detail in details.values()),
            "tracks_read": sum(len(detail.tracks) for detail in details.values()),
            **tag_counts,
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }
        return analyses, performance


class AuditSummary:
    """Counts by status, cause, agent identity, keep-separate reason and disagreeing tag,
    accumulated one group at a time (a library-wide report keeps no group in memory)."""

    def __init__(self) -> None:
        self.status: Counter[str] = Counter()
        self.causes: Counter[str] = Counter()
        self.agents: Counter[str] = Counter()
        self.reasons: Counter[str] = Counter()
        self.fields: Counter[str] = Counter()
        self.groups = self.containers = self.duplicates = self.tracks = self.disjoint = 0

    def add(self, analysis: GroupAnalysis) -> None:
        decision = analysis.decision
        self.groups += 1
        self.containers += len(analysis.containers)
        self.tracks += sum(len(detail.tracks) for detail in analysis.containers)
        self.duplicates += len(decision.duplicate_rating_keys)
        self.disjoint += decision.folders_disjoint
        self.status[decision.status] += 1
        self.causes[decision.cause] += 1
        self.agents[decision.agent_identity] += 1
        self.reasons.update(decision.keep_separate_reasons)
        self.fields.update(analysis.disagreements.get("disagreeing_fields", []))

    def document(self) -> dict[str, Any]:
        return {
            "groups": self.groups,
            "containers": self.containers,
            "extra_containers": self.containers - self.groups,
            "tracks": self.tracks,
            "duplicates_to_merge": self.duplicates,
            "groups_with_disjoint_folders": self.disjoint,
            "status_counts": dict(sorted(self.status.items())),
            "cause_counts": dict(sorted(self.causes.items())),
            "agent_identity_counts": dict(sorted(self.agents.items())),
            "keep_separate_reason_counts": dict(sorted(self.reasons.items())),
            "tag_disagreement_counts": dict(sorted(self.fields.items())),
        }


def folder_parts(details: Sequence[ContainerDetail]) -> list[list[ContainerDetail]]:
    """0.7.97 part B: a group's containers joined by the folders they share
    (connected: two containers holding tracks of one folder are one part, and a container
    sharing a folder with either joins them), each part in rating-key order, the parts by their
    first container. A part of one container shares no folder with another container."""

    parent = list(range(len(details)))

    def root(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    owner: dict[str, int] = {}
    for index, detail in enumerate(details):
        for folder in detail.folders:
            key = os.path.normcase(folder)
            if key in owner:
                parent[root(index)] = root(owner[key])
            else:
                owner[key] = index
    parts: dict[int, list[ContainerDetail]] = {}
    for index, detail in enumerate(details):
        parts.setdefault(root(index), []).append(detail)
    ordered = [
        sorted(members, key=lambda detail: rating_key_order(detail.album.rating_key))
        for members in parts.values()
    ]
    return sorted(ordered, key=lambda members: rating_key_order(members[0].album.rating_key))


def summarize(analyses: Iterable[GroupAnalysis]) -> dict[str, Any]:
    """The :class:`AuditSummary` of these analyses."""

    summary = AuditSummary()
    for analysis in analyses:
        summary.add(analysis)
    return summary.document()


__all__ = [
    "CONTAINER_UNREADABLE",
    "REASON_MESSAGES",
    "ArtistAliases",
    "AuditSummary",
    "CandidateGroup",
    "ContainerDetail",
    "GroupAnalysis",
    "PlexAlbumDuplicateAuditor",
    "TagReadBudget",
    "catalog_decision",
    "catalog_facts",
    "folder_parts",
    "group_catalog",
    "group_id_for",
    "parse_group_id",
    "read_file_album_tags",
    "summarize",
]
