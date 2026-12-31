"""Plex artists that list the same album more than once, for every automation interface (0.7.44).

``plex.album_duplicates.audit`` pages the configured music library's album containers, groups
them by Plex artist and album-title identity and, for one page of groups at a time (or, with
``report``, for every group streamed to a JSON Lines file under the app's data folder), reads the
containers' tracks and the album tags of their files, names the cause, proposes a primary or a
reason to keep the group separate, and lists the tag disagreements a later tag write would fix.
It never writes Plex, the database or a media file.

``plex.album_duplicates.consolidate.preview`` binds the selected groups (their containers, every
container's exact track rating keys and the chosen primary) into a confirmation id;
0.7.97 part B: a **mixed group** (its containers sit in several folders and at least
one folder holds two or more of them; example: Blade Runner, two containers in the folder
New American Orchestra/Blade Runner and one in Vangelis/Blade Runner) is
consolidated **in same-folder parts** under ``plex_album_consolidation_mixed_groups`` =
``same_folder_parts`` (default; the same-folder rule): the containers that share a
folder are decided and merged as their own group, the containers of other folders are left for
the duplicates pass (``held_cross_folder``); ``whole_group`` decides the group as one, as before.
``scope`` = ``same_folder`` (the stale-frames rewrite's ``after_verify`` step and
``plex.check``'s next step) merges same-folder parts only, whatever the setting, and never a group
whose containers all sit in different folders;
``.execute`` re-reads all of it, refuses on any change, journals each group (migration
``0061_plex_album_merge_events``) before Plex's merge request, merges the duplicates into the
primary and verifies that one container remains, holding the union of the tracks, with the album
artist and title unchanged. ``plex.album_duplicates.journal`` lists the journal.
0.9.9: a batch can take an hour, so each group is read once more just before its own merge; one
that is no longer what was confirmed is left out (``outcome`` ``changed``), the others go on.

There is no automatic Undo (see :data:`UNDO_NOTE`). The work is here rather than in
``service.py``; the service keeps thin delegating methods.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from collections import Counter
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import batched
from threading import Lock
from typing import Any, ClassVar, Final, Protocol, cast
from uuid import uuid4

from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.artist_names import read_library_spellings
from beatneat.application.home_overview import plural
from beatneat.application.library_artist_tracks import ArtistTracks
from beatneat.application.plex_album_duplicates import (
    CONTAINER_UNREADABLE,
    REASON_MESSAGES,
    AuditSummary,
    CandidateGroup,
    ContainerDetail,
    GroupAnalysis,
    PlexAlbumDuplicateAuditor,
    TagReadBudget,
    catalog_decision,
    folder_parts,
    group_catalog,
    parse_group_id,
    summarize,
)
from beatneat.application.plex_integration import (
    PlexAlbum,
    PlexClient,
    PlexIntegrationError,
    PlexPathMapper,
)
from beatneat.config import AppPaths, UserSettings
from beatneat.db.plex_album_merge_repository import PlexAlbumMergeEventStore
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.domain.artist_names import artist_spelling_key
from beatneat.domain.near_names import NearNames
from beatneat.domain.plex_album_duplicates import (
    GroupDecision,
    album_title_identity,
    artist_identity_key,
    rating_key_order,
)

from .serialization import jsonable

MAX_AUDIT_LIMIT: Final = 500
MAX_TAG_READS: Final = 100_000
DEFAULT_TAG_READS: Final = 2_000
PREVIEW_TAG_READS: Final = 20_000
_GROUPS_PER_READ: Final = 256
MAX_FILTER_ARTISTS: Final = 100
# 0.7.58: the album listings of an artist subset are read this many at a time.
ARTIST_LISTING_WORKERS: Final = 8
REPORT_CHUNK: Final = 64
_CATALOG_CACHE_SECONDS: Final = 600.0
_PREVIEW_ACTION: Final = "plex.album_duplicates.consolidate.preview"
_STATUS_FILTERS: Final = frozenset({"all", "consolidate", "keep_separate"})
# 0.7.97 part B: which containers a consolidation may merge.
CONSOLIDATION_SCOPES: Final = frozenset({"group", "same_folder"})
HELD_CROSS_FOLDER: Final = (
    "In another folder than the group's other containers: left for the duplicates pass "
    "(the same-folder rule: merge only same-folder splits)."
)

UNDO_NOTE: Final = (
    "There is no automatic Undo, because Plex can't split a merged album reliably. BeatNeat's "
    "record keeps the old albums, so you can check the merge or split it by hand in Plex Web."
)
DURABILITY_NOTE: Final = (
    "A Plex merge is stored in Plex's database: the merged album keeps its tracks across later "
    "library scans and metadata refreshes while its files stay unchanged (an album merged "
    "from three folders still holds all three weeks later). "
    "Plex's scanner assumes one album per folder, so a new folder with the same album becomes a "
    "new container and the audit lists the group again; a member file whose tags change can be "
    "filed into another album when Plex rescans it. The durable fix is to make the tags agree "
    "(album artist, album title spelling, year, MusicBrainz release group): each group lists its "
    "tag disagreements and the files a later tag write would change. Groups whose tags already "
    "agree differ only by folder; only removing redundant copies (or one album per folder) keeps "
    "new containers from appearing."
)
PLEX_EFFECTS: Final[dict[str, str]] = {
    "documented": (
        "Plex documents that merged items become the first-selected item (here: the primary). "
        "The rest below follows from Plex's item model and is not documented by Plex."
    ),
    "tracks": (
        "Every track keeps its Plex item (rating key) and with it its play count, rating, play "
        "history and playlist entries; the merge moves the tracks under the primary album and "
        "the tool verifies the rating keys afterwards."
    ),
    "albums": (
        "The duplicate album items are removed: their album-level rating, edits (title, sort "
        "title, poster, genres, moods, styles, labels), collection memberships and added date "
        "are not carried over; the primary keeps its own."
    ),
    "playlists": "Playlists hold tracks, not albums, so they keep every entry.",
    "library_preferences": "No library-wide Plex preference is read or changed.",
}


class AlbumDuplicateHost(Protocol):
    """The part of ``AutomationService`` these operations use."""

    paths: AppPaths
    session_factory: sessionmaker[Session]

    def _configured_plex(
        self, *, validate_connection: bool = False
    ) -> tuple[UserSettings, PlexClient, PlexPathMapper]: ...

    def _run_plex_mutation(
        self, operation: Callable[..., Any], /, *args: Any, **kwargs: Any
    ) -> Any: ...


# (database, server, library) -> (expiry, albums): the catalog behind paginated audit calls.
_CATALOG_CACHE: dict[tuple[str, str, str], tuple[float, tuple[PlexAlbum, ...]]] = {}
_CATALOG_LOCK = Lock()
# The artist rating keys and the artist names an audit is limited to (None: all of them).
_Scope = tuple[tuple[str, ...] | None, tuple[str, ...] | None]


@dataclass(frozen=True, slots=True)
class _Listing:
    """0.9.9: what one album catalog says about its duplicate groups, before any track is read.

    It reads the whole catalog (about a second for 32,000 albums), so the pages of one audit share
    it. Only the catalog and the scope decide it: a new catalog is a new tuple of albums."""

    albums: tuple[PlexAlbum, ...]
    scope: _Scope
    groups: list[CandidateGroup]
    decisions: dict[str, GroupDecision]
    summary: dict[str, Any]
    same_identity: dict[str, Any]
    artists: int
    # What the check could not look at: the names that no album's artist has, and the albums that
    # Plex lists without an artist.
    names_not_found: tuple[str, ...]
    without_artist: int


# The last listing, under its scope.
_LISTING_CACHE: dict[_Scope, _Listing] = {}


def invalidate_album_catalog_cache() -> None:
    with _CATALOG_LOCK:
        _CATALOG_CACHE.clear()
        _LISTING_CACHE.clear()


def _names(values: Sequence[str] | None, label: str) -> list[str] | None:
    if values is None:
        return None
    clean = [" ".join(str(value).split()) for value in values if str(value).strip()]
    if not clean or len(clean) > MAX_FILTER_ARTISTS:
        raise ValueError(f"{label} must hold between 1 and {MAX_FILTER_ARTISTS} values.")
    return clean


def _mixed_groups(settings: UserSettings) -> str:
    return str(getattr(settings, "plex_album_consolidation_mixed_groups", "whole_group"))


def _container_document(album: PlexAlbum) -> dict[str, Any]:
    identity = album_title_identity(album.title)
    return {
        "rating_key": album.rating_key,
        "title": album.title,
        "year": album.year,
        "guid": album.guid,
        "added_at": album.added_at,
        "view_count": album.view_count,
        "user_rating": album.user_rating,
        "editions": sorted(identity.editions),
        "disc_suffix": identity.disc_suffix,
    }


def _catalog_document(group: CandidateGroup) -> dict[str, Any]:
    decision = catalog_decision(group)
    return {
        "group_id": group.group_id,
        "artist": {"rating_key": group.artist_rating_key, "title": group.artist_title},
        "title": group.title,
        "title_key": group.title_key,
        "container_count": len(group.albums),
        "containers": [_container_document(album) for album in group.albums],
        **decision.document(),
        "keep_separate_messages": [
            {"code": code, "message": REASON_MESSAGES.get(code, code)}
            for code in decision.keep_separate_reasons
        ],
        "details": False,
    }


class PlexAlbumDuplicateOperations:
    """Audit, consolidation preview/execute and journal of duplicate Plex albums."""

    verify_delays_seconds: ClassVar[tuple[float, ...]] = (0.0, 0.5, 1.0, 2.0, 4.0, 8.0)

    def __init__(self, service: AlbumDuplicateHost) -> None:
        self._service = service

    # -- shared --------------------------------------------------------------------------------

    def _context(self) -> tuple[UserSettings, PlexClient, PlexAlbumDuplicateAuditor]:
        settings, client, mapper = self._service._configured_plex()
        auditor = PlexAlbumDuplicateAuditor(
            client,
            library_key=str(settings.plex_library_key),
            mapper=mapper,
            session_factory=self._service.session_factory,
        )
        return settings, client, auditor

    def _catalog(
        self,
        settings: UserSettings,
        auditor: PlexAlbumDuplicateAuditor,
        *,
        refresh: bool,
        progress: Callable[[int, int | None, str], None] | None,
        is_cancelled: Callable[[], bool] | None,
    ) -> tuple[tuple[PlexAlbum, ...], bool, float]:
        key = (
            os.path.normcase(str(self._service.paths.database_path)),
            str(settings.plex_server_url),
            str(settings.plex_library_key),
        )
        now = time.monotonic()
        if not refresh:
            with _CATALOG_LOCK:
                cached = _CATALOG_CACHE.get(key)
            if cached is not None and cached[0] > now:
                return cached[1], True, 0.0
        started = time.monotonic()
        try:
            albums = auditor.catalog(is_cancelled=is_cancelled, progress=progress)
        except PlexIntegrationError as exc:
            raise ValueError(str(exc)) from exc
        elapsed = time.monotonic() - started
        if is_cancelled is None or not is_cancelled():
            with _CATALOG_LOCK:
                _CATALOG_CACHE.clear()
                _CATALOG_CACHE[key] = (time.monotonic() + _CATALOG_CACHE_SECONDS, albums)
        return albums, False, elapsed

    def _listing(self, albums: tuple[PlexAlbum, ...], scope: _Scope) -> _Listing:
        with _CATALOG_LOCK:
            known = _LISTING_CACHE.get(scope)
        if known is not None and known.albums is albums:
            return known
        keys, names = scope
        groups = group_catalog(albums, artist_rating_keys=keys, artist_names=names)
        decisions = {group.group_id: catalog_decision(group) for group in groups}
        known_names = (
            {artist_identity_key(title) for title in {album.artist_title for album in albums}}
            if names
            else set()
        )
        listing = _Listing(
            albums=albums,
            scope=scope,
            groups=groups,
            decisions=decisions,
            summary=self._catalog_summary(groups, decisions),
            same_identity=same_identity_artist_albums(albums),
            artists=len({album.artist_rating_key for album in albums}),
            names_not_found=tuple(
                name for name in names or () if artist_identity_key(name) not in known_names
            ),
            without_artist=sum(album.artist_rating_key is None for album in albums),
        )
        with _CATALOG_LOCK:
            _LISTING_CACHE.clear()
            _LISTING_CACHE[scope] = listing
        return listing

    def artists_named(
        self, names: Sequence[str], *, is_cancelled: Callable[[], bool] | None = None
    ) -> list[dict[str, Any]]:
        """0.9.10: what Plex has for each typed artist name: its ``title`` there and how many
        ``albums``. For a name without an album also what else is known: the artists of Plex whose
        names look most like it (``near``), your own tracks by that name (``paths``), and how many
        more name it on albums of other artists (``elsewhere``).

        For the check that was just made: it reads the albums of Plex no second time."""

        settings, _client, auditor = self._context()
        albums, _cached, _seconds = self._catalog(
            settings, auditor, refresh=False, progress=None, is_cancelled=is_cancelled
        )
        count: Counter[str] = Counter()
        titles: dict[str, str] = {}
        for title, own in Counter(album.artist_title for album in albums).items():
            key = artist_identity_key(title)
            count[key] += own
            titles.setdefault(key, str(title or ""))
        near: NearNames | None = None
        library: ArtistTracks | None = None
        found: list[dict[str, Any]] = []
        for name in names:
            if is_cancelled is not None and is_cancelled():
                break
            key = artist_identity_key(name)
            if key in titles:
                found.append({"name": name, "title": titles[key], "albums": count[key]})
                continue
            near = near or NearNames(titles.values())
            library = library or ArtistTracks(
                read_library_spellings(
                    self._service.session_factory,
                    intake_folders=settings.intake_folders,
                    is_cancelled=is_cancelled,
                )
            )
            own_tracks, elsewhere = library.of(name)
            found.append(
                {
                    "name": name,
                    "title": None,
                    "albums": 0,
                    "near": near.of(name),
                    "paths": own_tracks,
                    "elsewhere": elsewhere,
                }
            )
        return found

    # -- audit ---------------------------------------------------------------------------------

    def audit(
        self,
        *,
        artists: Sequence[str] | None = None,
        artist_rating_keys: Sequence[str] | None = None,
        status: str = "all",
        limit: int = 100,
        offset: int = 0,
        details: bool = True,
        max_tag_reads: int = DEFAULT_TAG_READS,
        refresh: bool = False,
        report: bool = False,
        progress: Callable[[int, int | None, str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Read-only audit; one page of groups (or every group streamed to a report file)."""

        if status not in _STATUS_FILTERS:
            raise ValueError("status must be all, consolidate or keep_separate.")
        if not 1 <= limit <= MAX_AUDIT_LIMIT or offset < 0:
            raise ValueError(
                f"Duplicate-album audit pages hold 1-{MAX_AUDIT_LIMIT} groups from offset 0."
            )
        if not 0 <= max_tag_reads <= MAX_TAG_READS:
            raise ValueError(f"max_tag_reads must be between 0 and {MAX_TAG_READS}.")
        names = _names(artists, "artists")
        keys = _names(artist_rating_keys, "artist_rating_keys")
        if keys is not None and not all(key.isdigit() for key in keys):
            raise ValueError("artist_rating_keys are Plex rating keys (digits).")
        started = time.monotonic()
        settings, _client, auditor = self._context()
        albums, cached, catalog_seconds = self._catalog(
            settings, auditor, refresh=refresh, progress=progress, is_cancelled=is_cancelled
        )
        listing = self._listing(
            albums, (None if keys is None else tuple(keys), None if names is None else tuple(names))
        )
        decisions, same_identity = listing.decisions, listing.same_identity
        selected = [
            group
            for group in listing.groups
            if status == "all" or decisions[group.group_id].status == status
        ]
        # The caller gets its own copies: the next page answers from the same listing.
        catalog_summary = deepcopy(listing.summary)
        budget = TagReadBudget(max_tag_reads)
        page = selected[offset : offset + limit]
        analyses: list[GroupAnalysis] = []
        performance: dict[str, Any] = {}
        report_document: dict[str, Any] | None = None
        if report:
            report_document, analyses, performance = self._write_report(
                auditor,
                selected,
                budget=budget,
                limit=limit,
                filters={"artists": names, "artist_rating_keys": keys, "status": status},
                catalog=catalog_summary,
                progress=progress,
                is_cancelled=is_cancelled,
            )
            items = self._documents(auditor, analyses[:limit], settings)
            page = selected[:limit]
        elif details and page:
            analyses, performance = auditor.analyze(page, budget=budget, is_cancelled=is_cancelled)
            items = self._documents(auditor, analyses, settings)
        else:
            items = [_catalog_document(group) for group in page]
        for item in items:
            item["catalog_status"] = decisions[item["group_id"]].status
            # 0.7.46: the same album under another Plex artist of the same identity ("Eagles"
            # and "The Eagles"); artist-name unification lets one group hold them all.
            artist = item["artist"]
            item["same_identity_artists"] = [
                dict(other)
                for other in same_identity["index"].get(
                    (artist_spelling_key(artist["title"]), item["title_key"]), []
                )
                if other["rating_key"] != artist["rating_key"]
            ]
        next_offset = offset + len(page)
        return {
            "library_key": settings.plex_library_key,
            "albums_total": len(albums),
            "artists_total": listing.artists,
            # 0.9.9: named artists without an album in Plex, and albums without an artist: neither
            # was compared.
            "artists_not_found": list(listing.names_not_found),
            "albums_without_artist": listing.without_artist,
            "catalog": catalog_summary,
            "same_identity_artists": deepcopy(same_identity["summary"]),
            "filter": {
                "artists": names,
                "artist_rating_keys": keys,
                "status": status,
                "status_basis": "catalog",
            },
            "items": items,
            "count": len(items),
            "total": len(selected),
            "offset": 0 if report else offset,
            "limit": limit,
            "next_offset": None if report or next_offset >= len(selected) else next_offset,
            "details": bool(details or report),
            "page_summary": summarize(analyses) if analyses else None,
            "tag_reads": budget.document(),
            "report": report_document,
            "performance": {
                "catalog_seconds": round(catalog_seconds, 3),
                "catalog_cached": cached,
                **performance,
                "elapsed_seconds": round(time.monotonic() - started, 3),
            },
            "durability": DURABILITY_NOTE,
            "undo": {"available": False, "note": UNDO_NOTE},
            "read_only": True,
            "next_action": _PREVIEW_ACTION
            if any(item.get("status") == "consolidate" for item in items)
            else None,
        }

    def artist_groups(
        self,
        client: PlexClient,
        mapper: PlexPathMapper,
        settings: UserSettings,
        artist_rating_keys: Sequence[str],
        *,
        limit: int = MAX_AUDIT_LIMIT,
        max_tag_reads: int = DEFAULT_TAG_READS,
        group_ids: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        """The analysed duplicate groups of a few artists, from their own album listings (0.7.58);
        only ``group_ids`` of them when given (0.9.9).

        The same groups, decisions and documents as :meth:`audit` with those
        ``artist_rating_keys`` (``status="all"``, ``details``, the first ``limit`` groups in the
        audit's order), but each artist's album containers are read now from its own listing
        (the section listing filtered by the artist: one indexed request per artist, in
        parallel) instead of from the library's album catalog: the post-write check of a
        256-file batch needs about 100 artists of a 30,562-album library, whose catalog is 16
        pages of up to 8 s each while Plex scans. An artist whose listing is incomplete or not
        filtered raises, and the caller uses :meth:`audit`.
        """

        keys = list(dict.fromkeys(str(key) for key in artist_rating_keys))
        if not all(key.isdigit() for key in keys):
            raise ValueError("artist_rating_keys are Plex rating keys (digits).")
        started = time.monotonic()
        auditor = PlexAlbumDuplicateAuditor(
            client,
            library_key=str(settings.plex_library_key),
            mapper=mapper,
            session_factory=self._service.session_factory,
        )
        albums: list[PlexAlbum] = []
        if keys:
            with ThreadPoolExecutor(
                max_workers=min(ARTIST_LISTING_WORKERS, len(keys)),
                thread_name_prefix="plex-artist-albums",
            ) as executor:
                for listing in executor.map(
                    lambda key: client.list_albums_of_artist(str(settings.plex_library_key), key),
                    keys,
                ):
                    albums.extend(listing)
        listing_seconds = time.monotonic() - started
        groups = group_catalog(albums, artist_rating_keys=keys)
        if group_ids is not None:
            wanted = set(group_ids)
            groups = [group for group in groups if group.group_id in wanted]
        budget = TagReadBudget(max_tag_reads)
        analyses, performance = (
            auditor.analyze(groups[:limit], budget=budget) if groups else ([], {})
        )
        return {
            "items": self._documents(auditor, analyses, settings),
            "total": len(groups),
            "albums_read": len(albums),
            "artists_read": len(keys),
            "tag_reads": budget.document(),
            "performance": {
                "album_listing_seconds": round(listing_seconds, 3),
                **performance,
                "elapsed_seconds": round(time.monotonic() - started, 3),
            },
        }

    def _documents(
        self,
        auditor: PlexAlbumDuplicateAuditor,
        analyses: Sequence[GroupAnalysis],
        settings: UserSettings,
    ) -> list[dict[str, Any]]:
        """The groups as the audit shows them. 0.9.9: ``same_folder_parts`` says how a
        consolidation would take a mixed group: the containers merged in each folder and the ones
        that stay (None: the group is merged as one, or not at all)."""

        documents: list[dict[str, Any]] = []
        mixed_groups = _mixed_groups(settings)
        for analysis in analyses:
            document = analysis.document()
            parts = self._parts(analysis, scope="group", mixed_groups=mixed_groups)
            planned: dict[str, Any] | None = None
            if parts is not None:
                plan, _refused, _held = self._plan_parts(auditor, analysis, parts)
                merged = [
                    {
                        "primary_rating_key": entry["primary"]["rating_key"],
                        "duplicate_rating_keys": [
                            item["rating_key"] for item in entry["duplicates"]
                        ],
                        "folders": entry["part"]["folders"],
                    }
                    for entry in plan
                ]
                taken = {
                    key
                    for part in merged
                    for key in (part["primary_rating_key"], *part["duplicate_rating_keys"])
                }
                planned = {
                    "merged": merged,
                    "staying_rating_keys": sorted(
                        (
                            detail.album.rating_key
                            for detail in analysis.containers
                            if detail.album.rating_key not in taken
                        ),
                        key=rating_key_order,
                    ),
                }
            documents.append({**document, "same_folder_parts": planned})
        return documents

    @staticmethod
    def _catalog_summary(
        groups: Sequence[CandidateGroup], decisions: dict[str, Any]
    ) -> dict[str, Any]:
        status: dict[str, int] = {}
        causes: dict[str, int] = {}
        agents: dict[str, int] = {}
        reasons: dict[str, int] = {}
        for group in groups:
            decision = decisions[group.group_id]
            status[decision.status] = status.get(decision.status, 0) + 1
            causes[decision.cause] = causes.get(decision.cause, 0) + 1
            agents[decision.agent_identity] = agents.get(decision.agent_identity, 0) + 1
            for reason in decision.keep_separate_reasons:
                reasons[reason] = reasons.get(reason, 0) + 1
        return {
            "groups": len(groups),
            "containers": sum(len(group.albums) for group in groups),
            "extra_containers": sum(len(group.albums) - 1 for group in groups),
            "artists_with_duplicates": len({group.artist_rating_key for group in groups}),
            "status_counts": dict(sorted(status.items())),
            "cause_counts": dict(sorted(causes.items())),
            "agent_identity_counts": dict(sorted(agents.items())),
            "keep_separate_reason_counts": dict(sorted(reasons.items())),
            "basis": (
                "Plex catalog only (titles, years, agent guids); tags, folders and track lists "
                "of the analysed groups can still change a status."
            ),
        }

    def _write_report(
        self,
        auditor: PlexAlbumDuplicateAuditor,
        groups: Sequence[CandidateGroup],
        *,
        budget: TagReadBudget,
        limit: int,
        filters: dict[str, Any],
        catalog: dict[str, Any],
        progress: Callable[[int, int | None, str], None] | None,
        is_cancelled: Callable[[], bool] | None,
    ) -> tuple[dict[str, Any], list[GroupAnalysis], dict[str, Any]]:
        """Stream every group's analysis to ``<data>/reports/plex-album-duplicates-*.jsonl``."""

        directory = self._service.paths.data_dir / "reports"
        directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        path = directory / f"plex-album-duplicates-{stamp}-{uuid4().hex[:8]}.jsonl"
        first: list[GroupAnalysis] = []
        totals: dict[str, Any] = {}
        accumulated = AuditSummary()
        written = 0
        cancelled = False
        started = time.monotonic()
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(
                json.dumps(
                    {"kind": "header", "filter": filters, "catalog": catalog},
                    ensure_ascii=False,
                    default=str,
                )
                + "\n"
            )
            for start in range(0, len(groups), REPORT_CHUNK):
                if is_cancelled is not None and is_cancelled():
                    cancelled = True
                    break
                chunk = groups[start : start + REPORT_CHUNK]
                analyses, performance = auditor.analyze(
                    chunk, budget=budget, is_cancelled=is_cancelled
                )
                for key, value in performance.items():
                    if isinstance(value, int | float):
                        totals[key] = round(totals.get(key, 0) + value, 3)
                for analysis in analyses:
                    stream.write(
                        json.dumps(
                            {"kind": "group", **analysis.document()},
                            ensure_ascii=False,
                            default=str,
                        )
                        + "\n"
                    )
                    written += 1
                    accumulated.add(analysis)
                if len(first) < limit:
                    first.extend(analyses[: limit - len(first)])
                if progress is not None:
                    progress(written, len(groups), "report")
            summary = accumulated.document()
            stream.write(
                json.dumps(
                    {
                        "kind": "summary",
                        "groups_written": written,
                        "cancelled": cancelled,
                        "summary": summary,
                        "tag_reads": budget.document(),
                        "performance": totals,
                    },
                    ensure_ascii=False,
                    default=str,
                )
                + "\n"
            )
        totals["report_seconds"] = round(time.monotonic() - started, 3)
        return (
            {
                "path": str(path),
                "format": "jsonl",
                "groups_written": written,
                "groups_selected": len(groups),
                "cancelled": cancelled,
                "summary": summary,
            },
            first,
            totals,
        )

    # -- consolidation -------------------------------------------------------------------------

    def preview(
        self,
        group_ids: Sequence[str],
        *,
        scope: str = "group",
        progress: Callable[[int, int, str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Only a complete recheck supplies the confirmation for the requested groups."""
        return self._planned(group_ids, scope=scope, progress=progress, is_cancelled=is_cancelled)[
            0
        ]

    def _planned(
        self,
        group_ids: Sequence[str],
        *,
        scope: str,
        progress: Callable[[int, int, str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """The preview, and its entries with what the confirmation id binds of each."""

        if scope not in CONSOLIDATION_SCOPES:
            raise ValueError("scope is group or same_folder.")
        ordered = list(dict.fromkeys(str(value).strip() for value in group_ids))
        if not ordered or len(ordered) != len(group_ids):
            raise ValueError("Choose one or more distinct group ids.")
        by_artist: dict[str, list[str]] = {}
        for group_id in ordered:
            artist, _title = parse_group_id(group_id)
            by_artist.setdefault(artist, []).append(group_id)
        total = len(by_artist) + len(ordered)

        def stopped(done: int) -> bool:
            if progress is not None:
                progress(done, total, "")
            return is_cancelled is not None and is_cancelled()

        settings, _client, auditor = self._context()
        found: dict[str, CandidateGroup] = {}
        refused: list[dict[str, Any]] = []
        for index, (artist, selected) in enumerate(by_artist.items()):
            if stopped(index):
                return {"cancelled": True}, []
            try:
                groups = {group.group_id: group for group in auditor.artist_groups(artist)}
            except PlexIntegrationError as exc:
                refused.extend(
                    {
                        "group_id": group_id,
                        "reason": "artist_unreadable",
                        "message": f"Plex did not list the albums of artist {artist}: {exc}",
                    }
                    for group_id in selected
                )
                continue
            for group_id in selected:
                if group_id in groups:
                    found[group_id] = groups[group_id]
                else:
                    refused.append(
                        {
                            "group_id": group_id,
                            "reason": "not_a_duplicate_group",
                            "message": "Plex no longer lists two or more albums for this "
                            "artist and title.",
                        }
                    )
        analyses: list[GroupAnalysis] = []
        performance: Counter[str] = Counter()
        for batch in batched((found[key] for key in ordered if key in found), _GROUPS_PER_READ):
            if stopped(len(by_artist) + len(refused) + len(analyses)):
                return {"cancelled": True}, []
            part, measured = auditor.analyze(
                batch, budget=TagReadBudget(PREVIEW_TAG_READS), is_cancelled=is_cancelled
            )
            analyses.extend(part)
            performance.update(measured)
        plan: list[dict[str, Any]] = []
        held: list[dict[str, Any]] = []
        mixed_groups = _mixed_groups(settings)
        for analysis in analyses:
            if is_cancelled is not None and is_cancelled():
                return {"cancelled": True}, []
            parts = self._parts(analysis, scope=scope, mixed_groups=mixed_groups)
            if parts is not None:
                part_plan, part_refused, part_held = self._plan_parts(auditor, analysis, parts)
                plan.extend(part_plan)
                refused.extend(part_refused)
                held.extend(part_held)
                continue
            decision = analysis.decision
            if decision.status != "consolidate" or decision.primary_rating_key is None:
                refused.append(
                    {
                        "group_id": analysis.group_id,
                        "reason": "keep_separate",
                        "keep_separate_reasons": list(decision.keep_separate_reasons),
                        "message": "; ".join(
                            REASON_MESSAGES.get(code, code)
                            for code in decision.keep_separate_reasons
                        ),
                    }
                )
                continue
            plan.append(self._plan_entry(analysis))
        if stopped(total):
            return {"cancelled": True}, []
        authority = {
            "operation": "plex.album_duplicates.consolidate",
            "server": settings.plex_server_url,
            "library_key": settings.plex_library_key,
            "groups": [entry["authority"] for entry in plan],
            # 0.7.97 part B: a scope or mixed-group choice binds the plan too.
            **({"scope": scope} if scope != "group" else {}),
            **({"mixed_groups": mixed_groups} if any(entry.get("part") for entry in plan) else {}),
        }
        confirmation_id = _confirmation_digest(authority) if plan else None
        document = {
            "confirmation_id": confirmation_id,
            "preview_id": confirmation_id,
            "groups": [
                {key: value for key, value in entry.items() if key != "authority"} for entry in plan
            ],
            "group_count": len(plan),
            "duplicate_count": sum(len(entry["duplicates"]) for entry in plan),
            "track_count": sum(entry["expected_track_count"] for entry in plan),
            "refused": refused,
            "refused_count": len(refused),
            # 0.7.97 part B: containers of mixed groups left for the duplicates pass.
            "held_cross_folder": held,
            "held_cross_folder_count": len(held),
            "scope": scope,
            "plex_album_consolidation_mixed_groups": mixed_groups,
            "plex_effects": PLEX_EFFECTS,
            "durability": DURABILITY_NOTE,
            "undo": {"available": False, "note": UNDO_NOTE},
            "media_files_changed": False,
            "library_preferences_changed": False,
            "performance": dict(performance),
        }
        return document, plan

    @staticmethod
    def _parts(analysis: GroupAnalysis, *, scope: str, mixed_groups: str) -> list[list[Any]] | None:
        """0.7.97 part B: the group's same-folder parts when it is consolidated in
        parts (``scope`` = ``same_folder``, or a mixed group under ``same_folder_parts``); None
        when the group is decided as one."""

        if analysis.errors:
            return None
        parts = folder_parts(analysis.containers)
        if len(parts) < 2:
            return None
        if scope == "same_folder":
            return parts
        mixed = any(len(part) >= 2 for part in parts)
        return parts if mixed and mixed_groups == "same_folder_parts" else None

    def _plan_parts(
        self,
        auditor: PlexAlbumDuplicateAuditor,
        analysis: GroupAnalysis,
        parts: list[list[Any]],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        """Each same-folder part of two or more containers decided and planned on its own; the
        containers alone in their folders held for the duplicates pass."""

        plan: list[dict[str, Any]] = []
        refused: list[dict[str, Any]] = []
        held: list[dict[str, Any]] = []
        group_id = analysis.group_id
        merged_parts = [part for part in parts if len(part) >= 2]
        for part in parts:
            if len(part) >= 2:
                continue
            (detail,) = part
            held.append(
                {
                    "group_id": group_id,
                    "rating_key": detail.album.rating_key,
                    "title": detail.album.title,
                    "folders": list(detail.folders),
                    "track_count": len(detail.tracks),
                    "reason": "cross_folder_waits_for_duplicates",
                    "message": HELD_CROSS_FOLDER,
                }
            )
        if not merged_parts:
            refused.append(
                {
                    "group_id": group_id,
                    "reason": "cross_folder_only",
                    "message": "Every container of the group sits in its own folder: no "
                    "same-folder split to merge (scope = same_folder); the group waits for the "
                    "duplicates pass.",
                }
            )
        for index, part in enumerate(merged_parts, start=1):
            folders = sorted({folder for detail in part for folder in detail.folders})
            if any(detail.error is not None for detail in part):
                refused.append(
                    {
                        "group_id": group_id,
                        "part": index,
                        "folders": folders,
                        "reason": "keep_separate",
                        "keep_separate_reasons": [CONTAINER_UNREADABLE],
                        "message": REASON_MESSAGES.get(CONTAINER_UNREADABLE, CONTAINER_UNREADABLE),
                    }
                )
                continue
            sub = auditor.analysis_of(analysis.group, part)
            decision = sub.decision
            if decision.status != "consolidate" or decision.primary_rating_key is None:
                refused.append(
                    {
                        "group_id": group_id,
                        "part": index,
                        "folders": folders,
                        "reason": "keep_separate",
                        "keep_separate_reasons": list(decision.keep_separate_reasons),
                        "message": "; ".join(
                            REASON_MESSAGES.get(code, code)
                            for code in decision.keep_separate_reasons
                        ),
                    }
                )
                continue
            entry = self._plan_entry(sub)
            others = sorted(
                (
                    detail.album.rating_key
                    for detail in analysis.containers
                    if all(detail is not member for member in part)
                ),
                key=rating_key_order,
            )
            entry["part"] = {
                "index": index,
                "folders": folders,
                "of_containers": len(analysis.containers),
                "other_containers": others,
            }
            entry["authority"]["part"] = {"folders": folders, "other_containers": others}
            plan.append(entry)
        return plan, refused, held

    @staticmethod
    def _plan_entry(analysis: GroupAnalysis) -> dict[str, Any]:
        decision = analysis.decision
        primary = cast(str, decision.primary_rating_key)
        document = analysis.document(include_track_keys=True)
        containers = {item["rating_key"]: item for item in document["containers"]}
        union = sorted(
            {key for keys in analysis.track_keys().values() for key in keys}, key=rating_key_order
        )
        duplicates = [containers[key] for key in decision.duplicate_rating_keys]
        album_level = [
            {
                "rating_key": item["rating_key"],
                "view_count": item["view_count"],
                "user_rating": item["user_rating"],
                "added_at": item["added_at"],
            }
            for item in duplicates
            if item["view_count"] or item["user_rating"] is not None
        ]
        return {
            "group_id": analysis.group_id,
            "artist": document["artist"],
            "title": document["title"],
            "cause": decision.cause,
            "causes": list(decision.causes),
            "agent_identity": decision.agent_identity,
            "proof": list(decision.proof),
            "primary": containers[primary],
            "duplicates": duplicates,
            "expected_track_count": len(union),
            "tag_disagreements": document["tag_disagreements"],
            "album_level_user_data_not_carried_over": album_level,
            "authority": {
                "group_id": analysis.group_id,
                "artist_rating_key": analysis.group.artist_rating_key,
                "primary": primary,
                "duplicates": list(decision.duplicate_rating_keys),
                "containers": [_bound(detail) for detail in analysis.containers],
            },
        }

    def execute(
        self,
        group_ids: Sequence[str],
        *,
        confirmation_id: str,
        progress: Callable[[int, int, str], None] | None = None,
        scope: str = "group",
    ) -> dict[str, Any]:
        """Re-read, refuse on any change, journal, merge and verify each previewed group (or
        same-folder part). 0.9.9: a group that changes while the others are merged is left out."""

        preview, groups = self._planned(group_ids, scope=scope)
        if preview["confirmation_id"] is None:
            raise ValueError("No selected group can be consolidated; nothing was sent to Plex.")
        if confirmation_id != preview["confirmation_id"]:
            raise ValueError(
                "Plex or the files changed since the preview (containers, tracks, primary or "
                "a keep-separate reason); nothing was merged. Preview again."
            )
        settings, client, auditor = self._context()
        store = PlexAlbumMergeEventStore(self._service.session_factory)
        activity = WorkflowActivityEventStore(self._service.session_factory)
        batch_id = uuid4().hex
        scope = f"{len(groups)} duplicate-album group(s)"
        activity.append(
            operation_kind="plex_sync",
            event_type="STARTED",
            source_path=scope,
            message=(
                f"Duplicate-album consolidation started: {len(groups)} group(s), "
                f"{preview['duplicate_count']} duplicate container(s) into their primaries."
            ),
            operation_id=batch_id,
        )
        outcomes: list[dict[str, Any]] = []
        merged: set[str] = set()  # the containers this run has merged into another
        try:
            for index, entry in enumerate(groups, start=1):
                outcome = self._still_as_confirmed(auditor, entry, merged)
                if outcome is None:
                    outcome = self._consolidate(
                        client, store, entry, batch_id=batch_id, settings=settings
                    )
                    if outcome["outcome"] != "failed":
                        merged.update(outcome["duplicate_rating_keys"])
                outcomes.append(outcome)
                if progress is not None:
                    progress(index, len(groups), f"{entry['artist']['title']} - {entry['title']}")
        except Exception:
            activity.append(
                operation_kind="plex_sync",
                event_type="FAILED",
                source_path=scope,
                message="Duplicate-album consolidation stopped; media files were unchanged.",
                operation_id=batch_id,
            )
            raise
        finally:
            invalidate_album_catalog_cache()
        counts: dict[str, int] = {}
        for outcome in outcomes:
            counts[outcome["outcome"]] = counts.get(outcome["outcome"], 0) + 1
        activity.append(
            operation_kind="plex_sync",
            event_type="COMPLETED",
            source_path=scope,
            message=(
                f"Duplicate albums: {plural(counts.get('verified', 0), 'album')} merged and "
                f"checked, {counts.get('unverified', 0)} merged but not verified, "
                f"{counts.get('failed', 0)} refused by Plex"
                + (
                    f", {counts['changed']} left out (changed since the confirmation)."
                    if "changed" in counts
                    else "."
                )
            ),
            operation_id=batch_id,
        )
        return {
            "batch_id": batch_id,
            "status": "completed" if counts.get("verified", 0) == len(outcomes) else "attention",
            "groups": outcomes,
            "group_count": len(outcomes),
            "outcome_counts": dict(sorted(counts.items())),
            "verified_count": counts.get("verified", 0),
            "unverified_count": counts.get("unverified", 0),
            "failed_count": counts.get("failed", 0),
            "changed_count": counts.get("changed", 0),
            "undo": {"available": False, "note": UNDO_NOTE},
            "durability": DURABILITY_NOTE,
            "plex_effects": PLEX_EFFECTS,
            "held_cross_folder": preview["held_cross_folder"],
            "held_cross_folder_count": preview["held_cross_folder_count"],
            "scope": scope,
            "media_files_changed": False,
            "library_preferences_changed": False,
        }

    @staticmethod
    def _outcome_of(entry: dict[str, Any]) -> dict[str, Any]:
        """What every outcome of a group names."""

        return {
            "group_id": str(entry["group_id"]),
            "operation_id": None,
            "artist": entry["artist"]["title"],
            "title": entry["title"],
            "primary_rating_key": str(entry["primary"]["rating_key"]),
            "duplicate_rating_keys": [str(item["rating_key"]) for item in entry["duplicates"]],
        }

    def _still_as_confirmed(
        self, auditor: PlexAlbumDuplicateAuditor, entry: dict[str, Any], merged: set[str]
    ) -> dict[str, Any] | None:
        """0.9.9: None when Plex still lists the group as it was confirmed, else its outcome: a
        merge has no Undo, and those before it can have taken long. ``merged`` holds the copies
        this run merged itself; Plex can go on listing them for a moment."""

        bound = {item["rating_key"]: item for item in entry["authority"]["containers"]}
        others = (entry.get("part") or {}).get("other_containers") or []
        try:
            listed, details = auditor.group_now(
                str(entry["artist"]["rating_key"]),
                str(entry["group_id"]).partition(":")[2],
                list(bound),
            )
        except (PlexIntegrationError, ValueError) as exc:
            message = str(exc) or type(exc).__name__
            return self._outcome_of(entry) | {
                "outcome": "failed",
                "message": "Plex did not list its albums just before the merge, so nothing was "
                f"merged: {message}",
            }
        if listed - merged == {*bound, *others} - merged and all(
            _bound(details[key]) == item for key, item in bound.items()
        ):
            return None
        return self._outcome_of(entry) | {
            "outcome": "changed",
            "message": "Plex lists other copies, tracks or folders than confirmed; not merged.",
        }

    def _consolidate(
        self,
        client: PlexClient,
        store: PlexAlbumMergeEventStore,
        entry: dict[str, Any],
        *,
        batch_id: str,
        settings: UserSettings,
    ) -> dict[str, Any]:
        group_id = str(entry["group_id"])
        primary = cast(dict[str, Any], entry["primary"])
        duplicates = cast(list[dict[str, Any]], entry["duplicates"])
        primary_key = str(primary["rating_key"])
        duplicate_keys = [str(item["rating_key"]) for item in duplicates]
        containers = [primary, *duplicates]
        expected = sorted(
            {key for item in containers for key in item["track_rating_keys"]},
            key=rating_key_order,
        )
        operation_id = uuid4().hex
        label = f"{entry['artist']['title']} - {entry['title']}"
        outcome = self._outcome_of(entry) | {"operation_id": operation_id}
        try:
            self._journal_started(
                store, entry, operation_id, batch_id=batch_id, settings=settings, label=label
            )
        except ValueError as exc:  # no durable intent, so no request either
            return outcome | {
                "operation_id": None,
                "outcome": "failed",
                "message": f"Not journaled, so not merged: {exc}",
            }
        try:
            self._service._run_plex_mutation(
                client.merge_metadata_items, primary_key, duplicate_keys
            )
        except Exception as exc:  # one group's refusal never stops the others
            message = str(exc) or type(exc).__name__
            store.append(
                operation_id=operation_id,
                event_type="FAILED",
                group_id=group_id,
                message=f"Plex refused the merge of {label}: {message}",
                details={"error": message},
            )
            return outcome | {"outcome": "failed", "message": message}
        store.append(
            operation_id=operation_id,
            event_type="MERGED",
            group_id=group_id,
            message=f"Plex accepted the merge of {label}.",
        )
        findings: dict[str, Any] = {}
        verified = False
        for delay in type(self).verify_delays_seconds:
            if delay > 0:
                time.sleep(delay)
            verified, findings = self._verify(
                client,
                library_key=str(settings.plex_library_key),
                artist_rating_key=str(entry["artist"]["rating_key"]),
                title_key=group_id.partition(":")[2],
                primary=primary,
                duplicate_keys=duplicate_keys,
                expected=expected,
                part=entry.get("part"),
            )
            if verified:
                break
        store.append(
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
        return outcome | {
            "outcome": "verified" if verified else "unverified",
            "verification": findings,
        }

    @staticmethod
    def _journal_started(
        store: PlexAlbumMergeEventStore,
        entry: dict[str, Any],
        operation_id: str,
        *,
        batch_id: str,
        settings: UserSettings,
        label: str,
    ) -> None:
        primary = cast(dict[str, Any], entry["primary"])
        duplicates = cast(list[dict[str, Any]], entry["duplicates"])
        containers = [primary, *duplicates]
        duplicate_keys = [str(item["rating_key"]) for item in duplicates]
        store.append(
            operation_id=operation_id,
            event_type="STARTED",
            group_id=str(entry["group_id"]),
            message=(
                f"Merging {len(duplicate_keys)} duplicate album container(s) of {label} into "
                f"{primary['rating_key']}."
            ),
            details={
                "batch_id": batch_id,
                "library_key": settings.plex_library_key,
                # 0.7.97 part B: a same-folder part of a mixed group, and its folder.
                **(
                    {
                        "part": entry["part"],
                        "folder": "; ".join(entry["part"]["folders"])[:1000],
                    }
                    if entry.get("part")
                    else {}
                ),
                "artist": entry["artist"]["title"],
                "artist_rating_key": entry["artist"]["rating_key"],
                "title": entry["title"],
                "primary_rating_key": str(primary["rating_key"]),
                "duplicate_rating_keys": duplicate_keys,
                "expected_track_count": len(
                    {key for item in containers for key in item["track_rating_keys"]}
                ),
                "containers": [
                    {
                        "role": "primary" if item is primary else "duplicate",
                        "rating_key": item["rating_key"],
                        "title": item["title"],
                        "year": item["year"],
                        "guid": item["guid"],
                        "added_at": item["added_at"],
                        "view_count": item["view_count"],
                        "user_rating": item["user_rating"],
                        "folders": item["folders"],
                        "track_rating_keys": item["track_rating_keys"],
                    }
                    for item in containers
                ],
            },
        )

    @staticmethod
    def _verify(
        client: PlexClient,
        *,
        library_key: str,
        artist_rating_key: str,
        title_key: str,
        primary: dict[str, Any],
        duplicate_keys: list[str],
        expected: list[str],
        part: dict[str, Any] | None = None,
    ) -> tuple[bool, dict[str, Any]]:
        """One container remains, with the union of the tracks; artist and title unchanged.
        0.7.97 part B: for a same-folder ``part`` of a mixed group, none of its
        duplicates remains (the group's other containers stay)."""

        primary_key = str(primary["rating_key"])
        try:
            with ThreadPoolExecutor(3, thread_name_prefix="plex-album-verify") as executor:
                read = executor.submit(client.read_albums, [primary_key])
                # 0.7.58: every container the catalog lists under the artist (compilations
                # and live albums too, which its /children listing omits).
                listing = executor.submit(
                    client.list_albums_of_artist, library_key, artist_rating_key
                )
                leaves = executor.submit(client.list_album_tracks, primary_key)
                present = {album.rating_key: album for album in read.result()}
                remaining = [
                    album
                    for album in listing.result()
                    if album_title_identity(album.title).key == title_key
                ]
                tracks = leaves.result()
        except (PlexIntegrationError, ValueError) as exc:
            return False, {"error": str(exc) or type(exc).__name__}
        current = present.get(primary_key)
        remaining_keys = sorted((album.rating_key for album in remaining), key=rating_key_order)
        track_keys = {track.rating_key for track in tracks}
        expected_keys = set(expected)
        findings = {
            "primary_present": current is not None,
            "remaining_containers": remaining_keys,
            "one_container_remains": remaining_keys == [primary_key],
            "duplicates_remaining": [key for key in duplicate_keys if key in remaining_keys],
            "track_count": len(track_keys),
            "expected_track_count": len(expected_keys),
            "missing_tracks": sorted(expected_keys - track_keys, key=rating_key_order)[:100],
            "unexpected_tracks": sorted(track_keys - expected_keys, key=rating_key_order)[:100],
            "tracks_under_primary": all(
                track.parent_rating_key in {None, primary_key} for track in tracks
            ),
            "title_unchanged": current is not None and current.title == primary["title"],
            "artist_unchanged": current is not None
            and current.artist_rating_key in {None, artist_rating_key},
        }
        if part is not None:
            findings["part_merged"] = not findings["duplicates_remaining"]
            findings["other_containers"] = list(part.get("other_containers") or [])
        verified = bool(
            findings["primary_present"]
            and (findings["part_merged"] if part is not None else findings["one_container_remains"])
            and track_keys == expected_keys
            and findings["tracks_under_primary"]
            and findings["title_unchanged"]
            and findings["artist_unchanged"]
        )
        return verified, findings

    # -- journal -------------------------------------------------------------------------------

    def journal(self, *, limit: int = 100, group_id: str | None = None) -> dict[str, Any]:
        if group_id is not None:
            parse_group_id(group_id)
        store = PlexAlbumMergeEventStore(self._service.session_factory)
        operations = store.list_recent(limit=limit, group_id=group_id)
        interrupted = store.interrupted_operation_ids()
        return {
            "items": [operation.document() for operation in operations],
            "count": len(operations),
            "interrupted_operation_ids": list(interrupted),
            "interrupted_note": (
                "A merge whose journal stops at STARTED or MERGED was interrupted; audit the group "
                "to see Plex's current state."
                if interrupted
                else None
            ),
            "undo": {"available": False, "note": UNDO_NOTE},
        }


def same_identity_artist_albums(albums: Sequence[PlexAlbum]) -> dict[str, Any]:
    """Album titles held by two or more Plex artists of one artist identity (0.7.46).

    The identity is the artist-name authority's (``artist_spelling_key``: look-alikes, case,
    typography, "The", "&"/"and", spacing): "Eagles" and "The Eagles", "AC/DC" and
    "AC<U+2044>DC". Plex keeps their albums apart until the album artists agree, which is what
    ``library.artist_names.unify`` does; run it first, then audit the duplicate albums again.
    """

    artists: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
    for album in albums:
        if not album.artist_rating_key or not album.artist_title:
            continue
        identity = artist_spelling_key(album.artist_title)
        if not identity:
            continue
        key = (identity, album_title_identity(album.title).key)
        artists.setdefault(key, {}).setdefault(
            album.artist_rating_key,
            {"rating_key": album.artist_rating_key, "title": album.artist_title},
        )
    index = {key: list(found.values()) for key, found in artists.items() if len(found) > 1}
    examples = [
        {"identity": identity, "title_key": title_key, "artists": found}
        for (identity, title_key), found in sorted(index.items())[:20]
    ]
    return {
        "index": index,
        "summary": {
            "titles": len(index),
            "artist_items": len(
                {artist["rating_key"] for found in index.values() for artist in found}
            ),
            "examples": examples,
            "note": (
                "These albums are listed under two or more Plex artists of one artist identity. "
                "Run library.artist_names.unify for those artists first; the duplicate-album "
                "audit then groups the albums under one artist."
            ),
            "next_action": "library.artist_names.audit" if index else None,
        },
    }


def _bound(detail: ContainerDetail) -> dict[str, Any]:
    """What a confirmation binds of one container: its fields, its exact tracks and (0.9.9) the
    folders they are in, so a copy that moved is not the one that was confirmed."""

    album = detail.album
    return {
        "rating_key": album.rating_key,
        "title": album.title,
        "artist_rating_key": album.artist_rating_key,
        "guid": album.guid,
        "year": album.year,
        "tracks": sorted((track.rating_key for track in detail.tracks), key=rating_key_order),
        "songs": detail.songs(),
        "folders": sorted(detail.folders),
    }


def _confirmation_digest(value: object) -> str:
    """The service's confirmation digest: SHA-256 of the canonical JSON of the authority."""

    return hashlib.sha256(
        json.dumps(jsonable(value), sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


__all__ = [
    "DURABILITY_NOTE",
    "PLEX_EFFECTS",
    "UNDO_NOTE",
    "PlexAlbumDuplicateOperations",
    "invalidate_album_catalog_cache",
]
