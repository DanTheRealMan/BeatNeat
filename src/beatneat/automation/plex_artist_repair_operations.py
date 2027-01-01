"""Plex artist items against their tracks' tags, for every automation interface (0.7.62).

``plex.artists.audit`` (read-only) reads the configured music library's artist items and its
track catalog (which artist holds each file; one page at a time), the inventory and the
artist-name model (``library.artist_names``: identities and canonical spellings, user overrides
first) and classifies every item (``domain/plex_artist_repair``): ``ok``, ``title_differs``,
``unrelated``, ``mixed``, ``duplicate_items``, ``unknown_tracks`` or ``empty``, each with its
identities, how the title relates to them and the repair it would get. One page at a time, or
every selected item streamed to a JSON Lines report under the app's data folder.

``plex.artists.repair.preview`` reads 1-256 items again (title, sort title, guid, field locks and
the complete track membership, the files' tags) and binds every item's state and plan into a
confirmation id; ``.execute`` re-plans, refuses on any change, journals each item (migration
``0065_plex_artist_repair_events``) before its first Plex request, applies its steps in order
(remove a contradicting agent match, set the canonical title and sort title with their locks,
re-file tracks by their tags through Plex's reparenting fields) and verifies by reading Plex
again. ``plex.artists.repair.undo`` puts back the previous title, sort title and locks and the
removed agent match (by its guid) of one repair or one batch; re-filed tracks are not moved back
(their tags name the artist they are under). ``plex.artists.journal`` lists the journal. Media
files and library preferences are never changed.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, Any, ClassVar, Final, cast
from uuid import uuid4

from beatneat.application.artist_name_slice import AliasLookups, SliceTooLarge
from beatneat.application.artist_names import (
    ArtistNameModel,
    IdentityAnalysis,
    count_library_songs,
    read_alias_graph,
)
from beatneat.application.check_steps import CheckStep, CheckSteps
from beatneat.application.home_overview import plural
from beatneat.application.library_artist_tracks import artist_tracks
from beatneat.application.plex_artist_audit import (
    ArtistCatalog,
    AuditResult,
    CatalogReading,
    IdentityResolver,
    ItemAnalysis,
    audit_catalog,
    item_facts,
    merge_settings,
    read_inventory_index,
    repair_settings,
)
from beatneat.application.plex_artist_scope import (
    MEMBERSHIP_WORKERS,
    ArtistItemsCheck,
    SliceResolver,
)
from beatneat.application.plex_fields import recording, undo_fields
from beatneat.application.plex_integration import (
    PlexArtistDetails,
    PlexClient,
    PlexIntegrationError,
    PlexPathMapper,
    PlexTrackMembership,
    plex_artist_names_same_identity,
)
from beatneat.config import UserSettings
from beatneat.db.plex_artist_repair_repository import (
    PlexArtistRepairEventStore,
    PlexArtistRepairOperation,
)
from beatneat.db.repositories import normalize_path
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.domain.artist_names import (
    PlexArtistItem,
    artist_spelling_key,
    loose_spelling_key,
)
from beatneat.domain.near_names import NameWords, NearNames, TypedName
from beatneat.domain.plex_artist_merge import MERGE_UNDO_NOTE, MergeSettings
from beatneat.domain.plex_artist_repair import (
    ATTENTION_CLASSES,
    BLOCKER_MESSAGES,
    CLASS_MESSAGES,
    CLASSES,
    MAX_REPAIR_ITEMS,
    RELATIONS,
    RepairSettings,
    RepairStep,
    as_duplicate,
    classify,
    is_duplicate,
    plan_repair,
    rating_key_order,
    stale_sort_title,
)

from .artist_name_operations import MODEL_STEPS
from .serialization import jsonable

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

MAX_AUDIT_LIMIT: Final = 500
REPORT_CHUNK: Final = 256
_CACHE_SECONDS: Final = 600.0
_PREVIEW_ACTION: Final = "plex.artists.repair.preview"
_RATING_KEY: Final = re.compile(r"\A[0-9A-Za-z_-]{1,128}\Z")
_OPERATION_ID: Final = re.compile(r"\A[0-9a-f]{32}\Z")

UNDO_NOTE: Final = (
    "Undo puts the earlier title, sort title and locks back. When a repair "
    "removed the match with an artist, Undo matches the item to that "
    "artist again. An item whose title changed since then needs a look "
    "first. Tracks that moved to another artist stay where their tags "
    "place them."
)
PLEX_EFFECTS: Final[dict[str, str]] = {
    "retitle": (
        "The item keeps its rating key, agent match, poster, biography, albums and "
        "tracks. The repair changes its title and any existing sort title. Lock repaired "
        "titles protects the name on a Plex refresh."
    ),
    "unmatch": (
        "Plex removes the online agent match (its poster, biography and genres); the item keeps "
        "its albums and tracks. Undo matches it to the same guid again."
    ),
    "refile": (
        "Each re-filed track keeps its Plex item (rating key, play count, rating, "
        "playlist entries); Plex moves it to the album and artist its tags name (Plex's "
        "reparenting fields, ASCII punctuation as used in Plex synchronization), creating "
        "them when missing. Plex's agent may file a track back (its album match); the "
        "verification reports it."
    ),
    "library_preferences": "No library-wide Plex preference is read or changed.",
}
# 0.9.10: the reads of one check, by their share of its time on a large library: the artist-name
# model's, then every track Plex lists, their files' tags, and the comparison.
CHECK_STEPS: Final = (
    *MODEL_STEPS,
    CheckStep("tracks", 40, "Reading which tracks Plex lists under each artist"),
    CheckStep("tags", 5, "Reading the tags of these files"),
    CheckStep("compare", 17, "Comparing Plex's artists with the tags"),
)
# 0.9.11: the reads of a check of a few names or items.
FEW_STEPS: Final = (
    CheckStep("artists", 3, "Reading Plex's artists"),
    CheckStep("items", 3, "Reading the tracks of these artists"),
    CheckStep("names", 4, "Reading what the library knows of them"),
    # Only for a name with files in very many folders.
    CheckStep("tracks", 6, "Reading which tracks Plex lists under each artist"),
    CheckStep("folders", 6, "Asking Plex which artists hold these files", "folders"),
)
CLASSES_EXPLAINED: Final[dict[str, str]] = dict(CLASS_MESSAGES)

# (database, server, library) -> (expiry, catalog); the track catalog behind paged audits.
_CATALOG_CACHE: dict[tuple[str, str, str], tuple[float, ArtistCatalog]] = {}
# (database, server, library, settings digest) -> (expiry, model built_at, snapshot)
_SNAPSHOT_CACHE: dict[tuple[str, ...], tuple[float, float, _Snapshot]] = {}
_CACHE_LOCK = Lock()
# 0.9.11: the checks of a few names or items: the same key -> what they read so far.
_FEW_CACHE: dict[tuple[str, ...], tuple[float, _FewItems]] = {}


def invalidate_plex_artist_cache() -> None:
    with _CACHE_LOCK:
        _CATALOG_CACHE.clear()
        _SNAPSHOT_CACHE.clear()
        _FEW_CACHE.clear()


@dataclass(slots=True)
class _Snapshot:
    result: AuditResult
    catalog: ArtistCatalog
    resolver: IdentityResolver
    sources: dict[str, Any]
    # 0.9.9: when the artist items were listed (Unix time): newer ones are not in the catalog.
    listed_at: float
    model: ArtistNameModel
    # 0.9.10: the items in their order with the names a search finds them by, made at the first
    # question: a check of two hundred typed names asks for each of them.
    searched: list[tuple[ItemAnalysis, NameWords]] = field(default_factory=list)
    near: NearNames | None = None
    known: dict[str, str] = field(default_factory=dict)

    def items(self) -> list[tuple[ItemAnalysis, NameWords]]:
        if not self.searched:
            self.searched = [
                (analysis, NameWords.of(_names_of(analysis))) for analysis in self.result.ordered()
            ]
        return self.searched

    def near_names(self, name: str) -> tuple[str, ...]:
        """The artists of Plex whose names look most like this one."""

        if self.near is None:
            self.near = NearNames(artist.title for artist in self.catalog.artists)
        return self.near.of(name)

    def in_library(self, name: str) -> IdentityAnalysis | None:
        """The artist of your library that a typed name means, accents or not."""

        identities = self.model.identities
        if (found := identities.get(self.model.preferred.key(name))) is not None:
            return found
        if not self.known:
            self.known = {loose_spelling_key(key): key for key in identities}
        return identities.get(self.known.get(loose_spelling_key(name), ""))


@dataclass(slots=True)
class _FewItems:
    """One reading of a few items, and the answers it gave (a page asks for each class apart)."""

    check: ArtistItemsCheck
    answers: dict[tuple[str | None, tuple[str, ...]], _Snapshot] = field(default_factory=dict)
    lock: Lock = field(default_factory=Lock)


class _StepNotConfirmed(RuntimeError):
    """Plex accepted a step but a fresh read does not show it; later steps are not sent."""


class PlexArtistRepairOperations:
    """Audit, repair (preview, execute, Undo) and journal of Plex artist items."""

    verify_delays_seconds: ClassVar[tuple[float, ...]] = (0.0, 0.5, 1.0, 2.0, 4.0, 8.0)
    unmatch_delays_seconds: ClassVar[tuple[float, ...]] = (0.0, 0.5, 1.0, 2.0, 4.0)

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    # -- shared ---------------------------------------------------------------------------------

    def _store(self) -> PlexArtistRepairEventStore:
        return PlexArtistRepairEventStore(self._service.session_factory)

    def _context(self) -> tuple[UserSettings, PlexClient, PlexPathMapper]:
        return self._service._configured_plex()

    def _catalog_key(self, settings: UserSettings) -> tuple[str, str, str]:
        database = os.path.normcase(str(self._service.paths.database_path))
        return database, str(settings.plex_server_url), str(settings.plex_library_key)

    def _snapshot_key(self, settings: UserSettings) -> tuple[str, ...]:
        return (
            *self._catalog_key(settings),
            _digest(
                {
                    **repair_settings(settings).document(),
                    **merge_settings(settings).document(),
                    # 0.7.89: who owns a Various Artists album decides the tracks' homes.
                    "plex_various_artists_tag_authority": (
                        settings.plex_various_artists_tag_authority
                    ),
                }
            ),
        )

    def _snapshot_about(
        self,
        settings: UserSettings,
        client: PlexClient,
        mapper: PlexPathMapper,
        *,
        needle: str | None = None,
        rating_keys: Sequence[str] = (),
        refresh: bool = False,
        progress: Callable[[int, int | None, str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[_Snapshot, bool]:
        """0.9.11: the analyses that a question about a name or a few items needs, equal to the
        whole check's. Only these items, their files and their artists are read
        (``plex_artist_scope``), unless a check of everything is as new as the last of these or
        the question reaches too far; then it is the whole check's answer."""

        key = self._snapshot_key(settings)
        now = time.monotonic()
        whole = self._whole_snapshot(key)
        with _CACHE_LOCK:
            kept = None if refresh else _FEW_CACHE.get(key)
        few = kept[1] if kept is not None and kept[0] > now else None
        if (
            whole is not None
            and not refresh
            and (few is None or whole.listed_at >= few.check.names.built_at)
        ):
            return whole, True
        steps = CheckSteps(
            FEW_STEPS,
            report=progress,
            is_cancelled=is_cancelled,
            songs=0 if progress is None else count_library_songs(self._service.session_factory),
        )
        started = time.time()
        try:
            steps.begin("artists")
            names = self._service._artist_names().model_slice(
                refresh=refresh, is_cancelled=is_cancelled
            )
            if few is None or few.check.names is not names:
                few = _FewItems(
                    ArtistItemsCheck(
                        names,
                        client=client,
                        library_key=str(settings.plex_library_key),
                        mapper=mapper,
                        settings=repair_settings(settings),
                        merging=merge_settings(settings),
                        va_authority=settings.plex_various_artists_tag_authority,
                        stale_sorts=self._sort_followups,
                    )
                )
                with _CACHE_LOCK:
                    _FEW_CACHE.clear()
                    _FEW_CACHE[key] = (now + _CACHE_SECONDS, few)
            asked = (needle, tuple(sorted(set(rating_keys))))
            with few.lock:
                answered = few.answers.get(asked)
                if answered is not None:
                    return answered, True
                result, resolver = few.check.read(
                    needle=needle, rating_keys=rating_keys, steps=steps
                )
                snapshot = few.answers[asked] = _few_snapshot(few.check, result, resolver)
                return snapshot, False
        except SliceTooLarge:
            catalog = None if few is None else few.check.catalog
            # What was read apart has grown too large to add to; the whole check replaces it.
            with _CACHE_LOCK:
                _FEW_CACHE.clear()
            self._service._artist_names().forget_slice()
            since = started if few is None else few.check.names.built_at
            return self._snapshot(
                settings,
                client,
                mapper,
                refresh=refresh or whole is None or whole.listed_at < since,
                progress=progress,
                is_cancelled=is_cancelled,
                reached=steps.position,
                catalog=catalog,
            )
        except PlexIntegrationError as exc:
            raise ValueError(str(exc) or type(exc).__name__) from exc

    def _whole_snapshot(self, key: tuple[str, ...]) -> _Snapshot | None:
        """The whole check of the last ten minutes, if the artist names are still its own."""

        model = self._service._artist_names().cached_model()
        with _CACHE_LOCK:
            cached = _SNAPSHOT_CACHE.get(key)
        if model is None or cached is None or cached[0] <= time.monotonic():
            return None
        return cached[2] if cached[1] == model[0].built_at else None

    def _snapshot(
        self,
        settings: UserSettings,
        client: PlexClient,
        mapper: PlexPathMapper,
        *,
        refresh: bool,
        progress: Callable[[int, int | None, str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        reached: int = 0,
        catalog: ArtistCatalog | None = None,
    ) -> tuple[_Snapshot, bool]:
        """Every item's analysis (cached ten minutes with the artist-name model it used).

        0.9.10: ``progress`` gets the position of the whole check in the library's songs, and
        what it reads; a cancelled check raises ``CheckStopped`` within a moment and keeps
        nothing. ``catalog`` (0.9.11): every track of Plex, read just now."""

        steps = CheckSteps(
            CHECK_STEPS,
            report=progress,
            is_cancelled=is_cancelled,
            songs=0 if progress is None else count_library_songs(self._service.session_factory),
            reached=reached,
        )
        catalog_key = self._catalog_key(settings)
        with _CACHE_LOCK:
            kept = None if refresh else _CATALOG_CACHE.get(catalog_key)
        if catalog is None and kept is not None and kept[0] > time.monotonic():
            catalog = kept[1]
        catalog_cached = catalog is not None
        # 0.9.11: Plex lists the tracks while the artist names are read.
        tracks = catalog or CatalogReading(
            client, str(settings.plex_library_key), is_cancelled=is_cancelled
        )
        with tracks if isinstance(tracks, CatalogReading) else nullcontext():
            model, model_sources, _model_cached = self._service._artist_names().model(
                refresh=refresh, require_plex=True, steps=steps
            )
            planned = repair_settings(settings)
            merging = merge_settings(settings)
            snapshot_key = self._snapshot_key(settings)
            with _CACHE_LOCK:
                cached = None if refresh else _SNAPSHOT_CACHE.get(snapshot_key)
            if cached is not None and cached[0] > time.monotonic() and cached[1] == model.built_at:
                return cached[2], True
            if isinstance(tracks, ArtistCatalog):
                catalog = tracks
            else:
                steps.begin("tracks")
                # Plex doesn't say beforehand how many tracks it has: about the library's songs.
                expected = max(steps.songs, len(model.library.rows))
                try:
                    catalog = tracks.result(model.plex_items, steps, expected)
                except PlexIntegrationError as exc:
                    raise ValueError(str(exc) or type(exc).__name__) from exc
        snapshot = self._analyse(
            model,
            catalog,
            mapper,
            planned,
            model_sources,
            catalog_cached,
            merging=merging,
            steps=steps,
        )
        steps.stop_if_cancelled()
        with _CACHE_LOCK:
            _CATALOG_CACHE.clear()
            _CATALOG_CACHE[catalog_key] = (time.monotonic() + _CACHE_SECONDS, catalog)
            _SNAPSHOT_CACHE.clear()
            _SNAPSHOT_CACHE[snapshot_key] = (
                time.monotonic() + _CACHE_SECONDS,
                model.built_at,
                snapshot,
            )
        return snapshot, False

    def _analyse(
        self,
        model: ArtistNameModel,
        catalog: ArtistCatalog,
        mapper: PlexPathMapper,
        planned: RepairSettings,
        model_sources: dict[str, Any],
        catalog_cached: bool,
        *,
        merging: MergeSettings | None = None,
        steps: CheckSteps,
    ) -> _Snapshot:
        started = time.monotonic()
        steps.begin("tags")
        inventory = read_inventory_index(
            self._service.session_factory,
            va_authority=self._service._settings().plex_various_artists_tag_authority,
            steps=steps,
        )
        steps.begin("compare")
        aliases = read_alias_graph(self._service.session_factory, steps=steps)
        resolver = IdentityResolver(model, aliases)
        result = audit_catalog(
            catalog,
            inventory=inventory,
            resolver=resolver,
            mapper=mapper,
            settings=planned,
            merge=merging,
            stale_sorts=self._sort_followups(),
            steps=steps,
        )
        sources = {
            "whole_library": True,
            "plex": {
                "artists": len(catalog.artists),
                "agent_matched": sum(item.agent_guid is not None for item in catalog.artists),
                "tracks": catalog.track_count,
                "tracks_without_artist": catalog.tracks_without_artist,
                "catalog_cached": catalog_cached,
                "catalog_seconds": catalog.read_seconds,
            },
            "inventory_files": len(inventory.by_path),
            "identities": len(model.identities),
            "artist_names": {
                key: model_sources.get(key)
                for key in ("library_rows", "authority_entries", "overrides", "settings")
            },
            "settings": {**planned.document(), **(merging or MergeSettings()).document()},
            "timings": {
                "inventory_seconds": inventory.read_seconds,
                "analysis_seconds": round(time.monotonic() - started, 3),
                **result.performance,
            },
        }
        return _Snapshot(
            result=result,
            catalog=catalog,
            resolver=resolver,
            sources=sources,
            listed_at=model.built_at,
            model=model,
        )

    # -- audit ----------------------------------------------------------------------------------

    def audit(
        self,
        *,
        classes: Sequence[str] | None = None,
        query: str | None = None,
        rating_keys: Sequence[str] | None = None,
        repairable_only: bool = False,
        limit: int = 100,
        offset: int = 0,
        report: bool = False,
        refresh: bool = False,
        progress: Callable[[int, int | None, str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Read-only: one page of classified artist items (or every one streamed to a report)."""

        selected_classes = _classes(classes)
        if not 1 <= limit <= MAX_AUDIT_LIMIT or offset < 0:
            raise ValueError(f"Plex artist audit pages hold 1-{MAX_AUDIT_LIMIT} items.")
        keys = _rating_keys(rating_keys, maximum=1_000) if rating_keys else None
        needle = " ".join((query or "").split()).casefold() or None
        typed = None if needle is None else TypedName.of(needle)
        if needle is not None and len(needle) > 200:
            raise ValueError("query holds at most 200 characters.")
        started = time.monotonic()
        settings, client, mapper = self._context()
        # 0.9.11: a name or a few items are read apart; everything only when it is asked for.
        if needle is not None or keys is not None:
            snapshot, cached = self._snapshot_about(
                settings,
                client,
                mapper,
                needle=None if keys is not None else needle,
                rating_keys=keys or (),
                refresh=refresh,
                progress=progress,
                is_cancelled=is_cancelled,
            )
        else:
            snapshot, cached = self._snapshot(
                settings,
                client,
                mapper,
                refresh=refresh,
                progress=progress,
                is_cancelled=is_cancelled,
            )
        wanted = set(keys) if keys is not None else None
        selected = [
            analysis
            for analysis, names in snapshot.items()
            if (
                (wanted is not None and analysis.facts.rating_key in wanted)
                or (wanted is None and analysis.item_class in selected_classes)
            )
            and (not repairable_only or analysis.plan.repairable)
            and (typed is None or names.has(typed))
        ]
        page = selected[offset : offset + limit]
        report_document = self._write_report(selected, snapshot) if report else None
        items = [analysis.document() for analysis in (selected[:limit] if report else page)]
        next_offset = offset + len(page)
        return {
            "library_key": settings.plex_library_key,
            "summary": snapshot.result.summary(),
            "filter": {
                "classes": sorted(selected_classes) if wanted is None else None,
                "query": needle,
                "rating_keys": keys,
                "repairable_only": repairable_only,
            },
            "items": items,
            "count": len(items),
            "total": len(selected),
            # 0.9.9: how many of them hold tracks that could not be compared.
            "partly_known_count": sum(
                bool(analysis.classification.unknown) for analysis in selected
            ),
            "offset": 0 if report else offset,
            "limit": limit,
            "next_offset": None if report or next_offset >= len(selected) else next_offset,
            "report": report_document,
            "sources": snapshot.sources,
            "performance": {
                "cached": cached,
                "elapsed_seconds": round(time.monotonic() - started, 3),
            },
            "classes_explained": CLASSES_EXPLAINED,
            "relations": list(RELATIONS),
            "plex_effects": PLEX_EFFECTS,
            "undo": {"available": True, "note": UNDO_NOTE},
            "read_only": True,
            "next_action": _PREVIEW_ACTION if any(item["repairable"] for item in items) else None,
        }

    def names_not_found(
        self, names: Sequence[str], *, is_cancelled: Callable[[], bool] | None = None
    ) -> list[dict[str, Any]]:
        """0.9.10: what else is known of typed names that no artist item has: the artists of Plex
        whose names look most like each (``near``), your tracks of an album artist by that name
        (``paths``), and how many more name them on albums of other artists (``elsewhere``).

        For the check that was just made: it reads Plex no second time."""

        settings, client, mapper = self._context()
        found = []
        for name in names:
            if is_cancelled is not None and is_cancelled():
                break
            snapshot, _cached = self._snapshot_about(
                settings,
                client,
                mapper,
                needle=" ".join(name.split()).casefold(),
                is_cancelled=is_cancelled,
            )
            artist = snapshot.in_library(name)
            own, elsewhere = (
                ([], 0)
                if artist is None
                else artist_tracks(snapshot.model.library, artist.field_counts)
            )
            near = snapshot.near_names(name)
            found.append({"name": name, "near": near, "paths": own, "elsewhere": elsewhere})
        return found

    def items_now(
        self, rating_keys: Sequence[str], *, is_cancelled: Callable[[], bool] | None = None
    ) -> list[dict[str, Any]]:
        """0.9.9: a few items as Plex has them now, in the documents of :meth:`audit`.

        For the check after a write: it reads these items, the other items of the same artists
        and their tracks, not every track of the library. An item Plex no longer lists is left
        out; the other items of an artist follow the ones asked for."""

        keys = _rating_keys(rating_keys, maximum=1_000)
        settings, client, mapper = self._context()
        artist_names = self._service._artist_names()
        whole = artist_names.cached_model()
        if whole is not None:
            plex_items: Sequence[PlexArtistItem] = whole[0].plex_items
            resolver = IdentityResolver(whole[0], AliasLookups(self._service.session_factory))
        else:
            # 0.9.11: only the artists of these items, not every file of the library.
            names = artist_names.model_slice(is_cancelled=is_cancelled)
            plex_items, resolver = names.plex_items, SliceResolver(names)
        artists = {artist.rating_key: artist for artist in plex_items}
        membership: dict[str, list[PlexTrackMembership]] = {}
        authority = self._service._settings().plex_various_artists_tag_authority
        result: AuditResult | None = None
        waiting = list(keys)
        while waiting and not (is_cancelled is not None and is_cancelled()):
            # The kept artist list can be older than the change this is about.
            read = {item.rating_key: item for item in client.read_artist_details(waiting)}
            for key in waiting:
                item, before = read.get(key), artists.pop(key, None)
                if item is not None and item.title:
                    artists[key] = PlexArtistItem(
                        rating_key=key,
                        title=item.title,
                        guid=item.guid,
                        album_count=None if before is None else before.album_count,
                    )
            listed = [key for key in waiting if key in artists]
            with ThreadPoolExecutor(
                max_workers=min(MEMBERSHIP_WORKERS, len(waiting)),
                thread_name_prefix="plex-artist-tracks",
            ) as executor:
                tracks = executor.map(client.list_artist_membership, listed)
                membership.update((key, list(own)) for key, own in zip(listed, tracks, strict=True))
            everything = [track for own in membership.values() for track in own]
            result = audit_catalog(
                ArtistCatalog(
                    artists=tuple(artists.values()),
                    membership=membership,
                    track_count=len(everything),
                    tracks_without_artist=0,
                    read_seconds=0.0,
                ),
                inventory=read_inventory_index(
                    self._service.session_factory,
                    normalized_paths=[
                        normalize_path(Path(str(local)))
                        for track in everything
                        for path in track.file_paths
                        if (local := mapper.to_windows(path)) is not None
                    ],
                    va_authority=authority,
                ),
                resolver=resolver,
                mapper=mapper,
                settings=repair_settings(settings),
                merge=merge_settings(settings),
                stale_sorts=self._sort_followups(),
            )
            waiting = list(
                dict.fromkeys(
                    other.rating_key
                    for key in membership
                    for other in result.analyses[key].other_items
                    if other.rating_key not in membership
                )
            )
        if result is None:
            return []
        analyses = result.analyses
        return [analyses[key].document() for key in membership if key in analyses]

    def _write_report(
        self, selected: Sequence[ItemAnalysis], snapshot: _Snapshot
    ) -> dict[str, Any]:
        """Stream every selected item to ``<data>/reports/plex-artists-*.jsonl``."""

        directory = self._service.paths.data_dir / "reports"
        directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        path = directory / f"plex-artists-{stamp}-{uuid4().hex[:8]}.jsonl"
        written = 0
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(
                json.dumps({"kind": "header", "sources": snapshot.sources}, ensure_ascii=False)
                + "\n"
            )
            for start in range(0, len(selected), REPORT_CHUNK):
                for analysis in selected[start : start + REPORT_CHUNK]:
                    stream.write(
                        json.dumps(
                            {"kind": "item", **analysis.document()}, ensure_ascii=False, default=str
                        )
                        + "\n"
                    )
                    written += 1
            stream.write(
                json.dumps(
                    {
                        "kind": "summary",
                        "items_written": written,
                        "summary": snapshot.result.summary(),
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
        return {"path": str(path), "format": "jsonl", "items_written": written}

    # -- repair: plan ---------------------------------------------------------------------------

    def preview(self, rating_keys: Sequence[str]) -> dict[str, Any]:
        """Read 1-256 items again and bind their state and repair plans into a confirmation id."""

        keys = _rating_keys(rating_keys, maximum=MAX_REPAIR_ITEMS)
        settings, client, mapper = self._context()
        snapshot, _cached = self._snapshot_about(settings, client, mapper, rating_keys=keys)
        planned = repair_settings(settings)
        try:
            details = {item.rating_key: item for item in client.read_artist_details(keys)}
        except PlexIntegrationError as exc:
            raise ValueError(f"Plex did not return the artist items: {exc}") from exc
        homes = {key: list(found) for key, found in snapshot.result.homes.items()}
        plan: list[dict[str, Any]] = []
        refused: list[dict[str, Any]] = []
        for key in keys:
            item = details.get(key)
            if item is None or not item.title:
                refused.append(
                    {
                        "rating_key": key,
                        "reason": "not_found",
                        "message": "Plex no longer lists this artist item.",
                    }
                )
                continue
            try:
                entry = self._plan_item(
                    client, mapper, snapshot, item, homes=homes, settings=planned
                )
            except PlexIntegrationError as exc:
                refused.append(
                    {
                        "rating_key": key,
                        "title": item.title,
                        "reason": "membership_unreadable",
                        "message": f"Plex did not list the item's tracks completely: {exc}",
                    }
                )
                continue
            if entry.get("refused"):
                refused.append(entry["refused"])
            else:
                plan.append(entry)
        authority = {
            "operation": "plex.artists.repair",
            "server": settings.plex_server_url,
            "library_key": settings.plex_library_key,
            "settings": planned.document(),
            "items": [entry["authority"] for entry in plan],
        }
        confirmation_id = _digest(authority) if plan else None
        return {
            "confirmation_id": confirmation_id,
            "preview_id": confirmation_id,
            "items": [
                {name: value for name, value in entry.items() if name != "authority"}
                for entry in plan
            ],
            "item_count": len(plan),
            "step_counts": _step_counts(plan),
            "refile_track_count": sum(
                len(step.get("tracks", ())) for entry in plan for step in entry["plan"]["steps"]
            ),
            "refused": refused,
            "refused_count": len(refused),
            "settings": planned.document(),
            "plex_effects": PLEX_EFFECTS,
            "undo": {"available": True, "note": UNDO_NOTE},
            "media_files_changed": False,
            "library_preferences_changed": False,
        }

    def _plan_item(
        self,
        client: PlexClient,
        mapper: PlexPathMapper,
        snapshot: _Snapshot,
        item: PlexArtistDetails,
        *,
        homes: dict[str, list[str]],
        settings: RepairSettings,
    ) -> dict[str, Any]:
        key = item.rating_key
        title = cast(str, item.title)
        tracks = client.list_artist_membership(key)
        inventory = read_inventory_index(
            self._service.session_factory,
            normalized_paths=[
                normalize_path(Path(str(local)))
                for track in tracks
                for path in track.file_paths
                if (local := mapper.to_windows(path)) is not None
            ],
            va_authority=self._service._settings().plex_various_artists_tag_authority,
        )
        catalog_item = next(
            (artist for artist in snapshot.catalog.artists if artist.rating_key == key), None
        )
        facts = item_facts(
            PlexArtistItem(
                rating_key=key,
                title=title,
                guid=item.guid,
                album_count=catalog_item.album_count if catalog_item else None,
            ),
            tracks,
            inventory=inventory,
            resolver=snapshot.resolver,
            mapper=mapper,
            title=title,
            guid=item.guid,
        )
        # The item's title now, not the cached catalog's, decides what it is the home of.
        for found in homes.values():
            if key in found:
                found.remove(key)
        own_key = artist_spelling_key(title)
        if own_key:
            homes.setdefault(own_key, []).append(key)
        classification = classify(
            facts, snapshot.resolver.identities, release_billing=settings.release_billing
        )
        if is_duplicate(classification, homes):
            classification = as_duplicate(classification)
        locked = item.title_locked and not self._locked_by_repair(key, title)
        previous = self._sort_followups().get(key)
        stale = (
            previous[1]
            if previous is not None
            and previous[0] == title
            and stale_sort_title(title, item.title_sort, previous[1])
            else None
        )
        plan = plan_repair(
            facts,
            classification,
            settings=settings,
            homes=homes,
            title_locked=locked,
            current_title_sort=item.title_sort,
            title_sort_read=True,
            stale_sort=stale,
        )
        analysis = ItemAnalysis(facts, classification, plan)
        document = analysis.document(include_track_keys=True)
        if not plan.repairable:
            return {
                "refused": {
                    "rating_key": key,
                    "title": title,
                    "class": classification.item_class,
                    "reason": "not_repairable",
                    "blockers": [
                        {"code": code, "message": BLOCKER_MESSAGES.get(code, code)}
                        for code in plan.blockers
                    ],
                    "message": "; ".join(
                        BLOCKER_MESSAGES.get(code, code) for code in plan.blockers
                    ),
                }
            }
        targets: list[dict[str, Any]] = []
        refile = plan.step("refile")
        if refile is not None and refile.target_rating_keys:
            try:
                found_targets = client.read_artist_details(refile.target_rating_keys)
            except PlexIntegrationError:
                found_targets = ()
            targets = [target.document() for target in found_targets]
        track_keys = sorted((track.rating_key for track in tracks), key=rating_key_order)
        return {
            "rating_key": key,
            "title": title,
            "class": classification.item_class,
            "relation": document["relation"],
            "before": item.document(),
            "track_count": len(tracks),
            "track_rating_keys": track_keys,
            "identities": document["identities"],
            "plan": plan.document(),
            "targets": targets,
            "authority": {
                "rating_key": key,
                "before": item.document(),
                "track_rating_keys": track_keys,
                "class": classification.item_class,
                "steps": [step.document() for step in plan.steps],
                "targets": targets,
            },
        }

    def _sort_followups(self) -> dict[str, tuple[str, str]]:
        """Items whose last journaled repair retitled them without setting a sort title while
        Plex showed none (0.7.62): rating key -> (title set, previous title). Plex omits a sort
        title equal to the title, so the previous title stayed the sort title."""

        return sort_title_followups(self._store().list_recent(limit=1000))

    def _locked_by_repair(self, rating_key: str, title: str) -> bool:
        """The title's lock is this tool's: its last repair of the item set exactly this title."""

        for operation in self._store().list_recent(limit=20, artist_rating_key=rating_key):
            if operation.state == "UNDONE":
                return False
            retitles = [step for step in operation.steps_done if step.get("kind") == "retitle"]
            if retitles:
                return bool(retitles[-1].get("title_after") == title)
        return False

    # -- repair: execute ------------------------------------------------------------------------

    def execute(
        self,
        rating_keys: Sequence[str],
        *,
        confirmation_id: str,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Re-plan, refuse on any change, then journal, repair and verify each item."""

        preview = self.preview(rating_keys)
        if preview["confirmation_id"] is None:
            raise ValueError("No selected artist item can be repaired; nothing was sent to Plex.")
        if confirmation_id != preview["confirmation_id"]:
            raise ValueError(
                "Plex or the files changed since the preview (an item's title, sort title, "
                "guid, locks or tracks, the plan or the settings); nothing was changed. Preview "
                "again."
            )
        settings, client, _mapper = self._context()
        store = self._store()
        activity = WorkflowActivityEventStore(self._service.session_factory)
        batch_id = uuid4().hex
        entries = cast(list[dict[str, Any]], preview["items"])
        scope = plural(len(entries), "Plex artist item")
        activity.append(
            operation_kind="plex_sync",
            event_type="STARTED",
            source_path=scope,
            message=f"Plex artist repair started: {plural(len(entries), 'item')}.",
            operation_id=batch_id,
        )
        outcomes: list[dict[str, Any]] = []
        try:
            for index, entry in enumerate(entries, start=1):
                outcomes.append(
                    self._repair(client, store, entry, batch_id=batch_id, settings=settings)
                )
                if progress is not None:
                    progress(index, len(entries), str(entry["title"]))
        except Exception:
            activity.append(
                operation_kind="plex_sync",
                event_type="FAILED",
                source_path=scope,
                message="Plex artist repair stopped; media files were unchanged.",
                operation_id=batch_id,
            )
            raise
        finally:
            invalidate_plex_artist_cache()
        counts: dict[str, int] = {}
        for outcome in outcomes:
            counts[outcome["outcome"]] = counts.get(outcome["outcome"], 0) + 1
        activity.append(
            operation_kind="plex_sync",
            event_type="COMPLETED",
            source_path=scope,
            message=(
                f"Plex artist repair: {plural(counts.get('verified', 0), 'item')} "
                "repaired and verified, "
                f"{counts.get('unverified', 0)} not verified, {counts.get('failed', 0)} failed."
            ),
            operation_id=batch_id,
        )
        refiled = [
            path
            for outcome in outcomes
            for path in outcome.get("refiled_paths", [])
            if isinstance(path, str)
        ]
        return {
            "batch_id": batch_id,
            "status": "completed" if counts.get("verified", 0) == len(outcomes) else "attention",
            "items": outcomes,
            "item_count": len(outcomes),
            "outcome_counts": dict(sorted(counts.items())),
            "verified_count": counts.get("verified", 0),
            "unverified_count": counts.get("unverified", 0),
            "failed_count": counts.get("failed", 0),
            "refiled_paths": refiled,
            "undo": {"available": True, "batch_id": batch_id, "note": UNDO_NOTE},
            "plex_effects": PLEX_EFFECTS,
            "media_files_changed": False,
            "library_preferences_changed": False,
            "next_action": "plex.artists.audit",
            "next_actions": (
                [
                    {
                        "operation": "plex.sync.preview",
                        "paths": refiled,
                        "why": "A re-filed track's new album has no date or poster yet; a sync "
                        "of those files sets every Plex field from the tags.",
                    }
                ]
                if refiled
                else []
            ),
        }

    def _repair(
        self,
        client: PlexClient,
        store: PlexArtistRepairEventStore,
        entry: dict[str, Any],
        *,
        batch_id: str,
        settings: UserSettings,
    ) -> dict[str, Any]:
        key = str(entry["rating_key"])
        before = cast(dict[str, Any], entry["before"])
        steps = [_step_from(document) for document in entry["plan"]["steps"]]
        operation_id = uuid4().hex
        client = recording(client, self._service.session_factory, operation_id)
        label = str(entry["title"])
        outcome: dict[str, Any] = {
            "rating_key": key,
            "operation_id": operation_id,
            "title_before": before.get("title"),
            "class": entry["class"],
            "remedy": entry["plan"]["remedy"],
        }
        try:
            store.append(
                operation_id=operation_id,
                event_type="STARTED",
                artist_rating_key=key,
                message=f"Repairing Plex artist {label!r} ({entry['plan']['remedy']}).",
                details={
                    "batch_id": batch_id,
                    "library_key": settings.plex_library_key,
                    "class": entry["class"],
                    "relation": entry.get("relation"),
                    "before": before,
                    "track_rating_keys": entry["track_rating_keys"],
                    "steps": entry["plan"]["steps"],
                    "targets": entry.get("targets", []),
                    "settings": repair_settings(settings).document(),
                    "identities": [
                        {
                            "identity_id": group.get("identity_id"),
                            "canonical": group.get("canonical"),
                            "relation": group.get("relation"),
                            "track_count": group.get("track_count"),
                        }
                        for group in entry.get("identities", [])
                    ],
                },
            )
        except ValueError as exc:  # no durable intent, so no request either
            return outcome | {
                "operation_id": None,
                "outcome": "failed",
                "message": f"Not journaled, so not repaired: {exc}",
            }
        library_key = str(settings.plex_library_key)
        done: list[dict[str, Any]] = []
        refiled_paths: list[str] = []
        current = before
        try:
            for step in steps:
                if step.kind == "unmatch":
                    done.append(self._unmatch(client, store, operation_id, key, current))
                    current = cast(dict[str, Any], done[-1]["after"])
                elif step.kind == "retitle":
                    done.append(
                        self._retitle(client, store, operation_id, key, library_key, step, current)
                    )
                else:
                    record = self._refile(client, store, operation_id, key, library_key, step)
                    done.append(record)
                    refiled_paths.extend(
                        str(track["path"])
                        for track in record["tracks"]
                        if track.get("sent") and track.get("path")
                    )
        except (PlexIntegrationError, ValueError, _StepNotConfirmed) as exc:
            message = str(exc) or type(exc).__name__
            store.append(
                operation_id=operation_id,
                event_type="FAILED",
                artist_rating_key=key,
                message=f"Plex artist repair of {label!r} stopped: {message}",
                details={"error": message, "steps_done": [record["kind"] for record in done]},
            )
            return outcome | {
                "outcome": "failed",
                "message": message,
                "steps_done": done,
                "refiled_paths": refiled_paths,
            }
        verified, findings = self._verify(client, entry, steps, done)
        store.append(
            operation_id=operation_id,
            event_type="VERIFIED" if verified else "UNVERIFIED",
            artist_rating_key=key,
            message=(
                f"{label!r}: Plex shows the repair."
                if verified
                else f"{label!r}: Plex accepted the repair; a fresh read does not show all of it."
            ),
            details={"verification": findings},
        )
        return outcome | {
            "outcome": "verified" if verified else "unverified",
            "steps_done": done,
            "verification": findings,
            "refiled_paths": refiled_paths,
        }

    def _unmatch(
        self,
        client: PlexClient,
        store: PlexArtistRepairEventStore,
        operation_id: str,
        key: str,
        before: dict[str, Any],
    ) -> dict[str, Any]:
        self._service._run_plex_mutation(client.unmatch_item, key)
        latest: PlexArtistDetails | None = None
        for delay in type(self).unmatch_delays_seconds:
            if delay > 0:
                time.sleep(delay)
            latest = next(iter(client.read_artist_details([key])), None)
            if latest is not None and not latest.agent_matched:
                break
        record = {
            "kind": "unmatch",
            "guid_before": before.get("guid"),
            "title_before": before.get("title"),
            "after": latest.document() if latest is not None else None,
        }
        store.append(
            operation_id=operation_id,
            event_type="STEP",
            artist_rating_key=key,
            message=(
                f"Removed the agent match {before.get('guid')!r}; Plex shows "
                f"{latest.title if latest else None!r} ({latest.guid if latest else None})."
            ),
            details={"step": record},
        )
        if latest is None or latest.agent_matched:
            raise _StepNotConfirmed(
                "Plex accepted the unmatch but still shows an online agent match; the title "
                "was not changed."
            )
        return record

    def _retitle(
        self,
        client: PlexClient,
        store: PlexArtistRepairEventStore,
        operation_id: str,
        key: str,
        library_key: str,
        step: RepairStep,
        before: dict[str, Any],
    ) -> dict[str, Any]:
        title = cast(str, step.title)
        self._service._run_plex_mutation(
            client.edit_artist_title,
            library_key,
            key,
            title=title,
            lock=step.lock,
            title_sort=step.title_sort,
        )
        record = {
            "kind": "retitle",
            "title_before": before.get("title"),
            "title_locked_before": bool(before.get("title_locked")),
            "title_sort_before": before.get("title_sort"),
            "title_sort_locked_before": bool(before.get("title_sort_locked")),
            "title_after": title,
            "title_sort_after": step.title_sort,
            "verify_unchanged_sort": step.title_sort is None,
            "lock": step.lock,
        }
        store.append(
            operation_id=operation_id,
            event_type="STEP",
            artist_rating_key=key,
            message=f"Set the title {before.get('title')!r} -> {title!r}"
            + (" (locked)." if step.lock else "."),
            details={"step": record},
        )
        return record

    def _refile(
        self,
        client: PlexClient,
        store: PlexArtistRepairEventStore,
        operation_id: str,
        key: str,
        library_key: str,
        step: RepairStep,
    ) -> dict[str, Any]:
        tracks: list[dict[str, Any]] = []
        failures = 0
        for track in step.tracks:
            sent: dict[str, Any] = {
                **track.document(),
                "artist_rating_key_before": key,
                "sent": False,
            }
            try:
                self._service._run_plex_mutation(
                    client.update_track_metadata,
                    library_key,
                    track.rating_key,
                    values={"album_artist": track.album_artist, "album": track.album},
                )
            except (PlexIntegrationError, ValueError, TypeError) as exc:
                failures += 1
                sent["error"] = str(exc) or type(exc).__name__
            else:
                sent["sent"] = True
            tracks.append(sent)
        record = {
            "kind": "refile",
            "tracks": tracks,
            "sent_count": len(tracks) - failures,
            "failed_count": failures,
        }
        store.append(
            operation_id=operation_id,
            event_type="STEP",
            artist_rating_key=key,
            message=(
                f"Re-filed {len(tracks) - failures} of {plural(len(tracks), 'track')} by their tags"
                + (f"; Plex refused {failures}." if failures else ".")
            ),
            details={"step": record},
        )
        if failures and failures == len(tracks):
            raise PlexIntegrationError("Plex refused every track re-file.")
        return record

    # -- verification ---------------------------------------------------------------------------

    def _verify(
        self,
        client: PlexClient,
        entry: dict[str, Any],
        steps: list[RepairStep],
        done: list[dict[str, Any]],
    ) -> tuple[bool, dict[str, Any]]:
        findings: dict[str, Any] = {}
        verified = False
        for delay in type(self).verify_delays_seconds:
            if delay > 0:
                time.sleep(delay)
            verified, findings = self._verify_once(client, entry, steps, done)
            if verified:
                break
        return verified, findings

    @staticmethod
    def _verify_once(
        client: PlexClient,
        entry: dict[str, Any],
        steps: list[RepairStep],
        done: list[dict[str, Any]],
    ) -> tuple[bool, dict[str, Any]]:
        key = str(entry["rating_key"])
        bound = set(cast(list[str], entry["track_rating_keys"]))
        refiled = {
            str(track["rating_key"]): track
            for record in done
            if record["kind"] == "refile"
            for track in record["tracks"]
            if track.get("sent")
        }
        try:
            item = next(iter(client.read_artist_details([key])), None)
            membership = (
                {track.rating_key for track in client.list_artist_membership(key)}
                if item is not None
                else set()
            )
            moved = client.list_tracks_by_rating_keys(list(refiled)) if refiled else ()
        except (PlexIntegrationError, ValueError) as exc:
            return False, {"error": str(exc) or type(exc).__name__}
        findings: dict[str, Any] = {"item": item.document() if item is not None else None}
        checks: list[bool] = []
        retitle = next((step for step in steps if step.kind == "retitle"), None)
        if retitle is not None:
            title_ok = item is not None and item.title == retitle.title
            lock_ok = item is not None and item.title_locked == retitle.lock
            sort_ok, sort_omitted = _sort_as_planned(item, retitle, entry["before"])
            findings |= {
                "title_set": title_ok,
                "title_lock_set": lock_ok,
                "sort_title_set": sort_ok,
                # 0.7.63: Plex omits a sort title equal to the title; its sort-title lock
                # shows the edit landed.
                "sort_title_omitted_equal_to_title": sort_omitted,
            }
            checks.extend((title_ok, lock_ok, sort_ok))
        if any(step.kind == "unmatch" for step in steps):
            unmatched = item is not None and not item.agent_matched
            findings["agent_match_removed"] = unmatched
            checks.append(unmatched)
        expected_remaining = bound - set(refiled)
        missing = sorted(expected_remaining - membership, key=rating_key_order)
        unexpected_back = sorted(set(refiled) & membership, key=rating_key_order)
        findings |= {
            "track_count": len(membership),
            "tracks_kept": not missing,
            "missing_tracks": missing[:100],
            "refiled_tracks_still_here": unexpected_back[:100],
        }
        checks.append(not missing)
        if refiled:
            landed: list[dict[str, Any]] = []
            by_key = {track.rating_key: track for track in moved}
            for rating_key, sent in refiled.items():
                track = by_key.get(rating_key)
                ok = bool(
                    track is not None
                    and track.artist_rating_key not in {None, key}
                    and (
                        artist_spelling_key(track.album_artist)
                        == artist_spelling_key(str(sent["album_artist"]))
                        or plex_artist_names_same_identity(sent["album_artist"], track.album_artist)
                    )
                )
                landed.append(
                    {
                        "rating_key": rating_key,
                        "artist_rating_key": track.artist_rating_key if track else None,
                        "artist": track.album_artist if track else None,
                        "album_rating_key": track.parent_rating_key if track else None,
                        "verified": ok,
                    }
                )
            findings["refiled"] = landed
            findings["refiled_verified_count"] = sum(item["verified"] for item in landed)
            checks.append(all(item["verified"] for item in landed))
        return bool(checks) and all(checks), findings

    # -- undo -----------------------------------------------------------------------------------

    def undo(self, operation_id: str) -> dict[str, Any]:
        """Undo one repair (its operation id) or every repair of one batch (its batch id)."""

        if not _OPERATION_ID.fullmatch(str(operation_id)):
            raise ValueError("An operation or batch id is 32 lowercase hex characters.")
        store = self._store()
        operation = store.operation(operation_id)
        operations: list[PlexArtistRepairOperation]
        if operation is not None:
            operations = [operation]
        else:
            operations = [
                found
                for found in store.list_recent(limit=MAX_REPAIR_ITEMS, batch_id=operation_id)
                if found.batch_id == operation_id
            ]
            if not operations:
                raise ValueError(f"No Plex artist repair or batch {operation_id} is journaled.")
        settings, client, _mapper = self._context()
        outcomes = [self._undo_operation(client, store, item, settings) for item in operations]
        invalidate_plex_artist_cache()
        counts: dict[str, int] = {}
        for outcome in outcomes:
            counts[outcome["outcome"]] = counts.get(outcome["outcome"], 0) + 1
        return {
            "operation_id": operation_id,
            "items": outcomes,
            "item_count": len(outcomes),
            "outcome_counts": dict(sorted(counts.items())),
            "undone_count": counts.get("undone", 0),
            "status": "completed" if counts.get("undone", 0) == len(outcomes) else "attention",
            "note": UNDO_NOTE,
            "media_files_changed": False,
        }

    def _undo_operation(
        self,
        client: PlexClient,
        store: PlexArtistRepairEventStore,
        operation: PlexArtistRepairOperation,
        settings: UserSettings,
    ) -> dict[str, Any]:
        key = operation.artist_rating_key
        outcome: dict[str, Any] = {"rating_key": key, "operation_id": operation.operation_id}
        if operation.kind == "merge":
            # 0.7.63: Plex restores no merged item; the journal keeps them for a manual reversal.
            return outcome | {
                "outcome": "not_undoable",
                "kind": "merge",
                "message": MERGE_UNDO_NOTE,
                "merged_items": [
                    item
                    for step in operation.steps_done
                    if step.get("kind") == "merge"
                    for item in cast(list[dict[str, Any]], step.get("merged_items") or [])
                ],
            }
        if not operation.undo_available:
            return outcome | {
                "outcome": "skipped",
                "message": (
                    "Nothing to undo: no title or match change of this repair is journaled, it "
                    f"was undone already, or it was interrupted (state {operation.state})."
                ),
                "refiled_tracks_left": _refiled_tracks(operation),
            }
        retitle = next(
            (step for step in reversed(operation.steps_done) if step.get("kind") == "retitle"),
            None,
        )
        unmatch = next(
            (step for step in operation.steps_done if step.get("kind") == "unmatch"), None
        )
        try:
            current = next(iter(client.read_artist_details([key])), None)
        except PlexIntegrationError as exc:
            return outcome | {
                "outcome": "failed",
                "message": f"Plex unreadable: {exc}",
                "can_retry": True,
            }
        if current is None:
            return outcome | {"outcome": "failed", "message": "Plex no longer lists the item."}
        before = operation.before
        if current.rating_key != key:
            return outcome | {"outcome": "refused", "message": "Plex returned another artist."}
        # Removing a match can itself change the fields, even if the next step failed.
        after = unmatch.get("after") if unmatch is not None else before
        if not isinstance(after, dict) or after.get("rating_key") != key or "guid" not in after:
            return outcome | {"outcome": "refused", **_artist_difference(current, ["guid"])}
        repaired = dict(after)
        if retitle is not None:
            sort = retitle.get("title_sort_after")
            repaired.update(
                title=retitle.get("title_after"),
                title_locked=retitle.get("lock"),
                title_sort=sort if sort is not None else before.get("title_sort"),
                title_sort_locked=(
                    retitle.get("lock") if sort is not None else before.get("title_sort_locked")
                ),
            )
        # After the first Undo step the original titles and locks must accompany the
        # *repaired* match. Only a failed Undo can resume at that point.
        halfway = before | {"guid": after["guid"]}
        title_restored = (
            retitle is not None
            and operation.state == "UNDO_FAILED"
            and not _artist_changes(current, halfway)
        )
        changed = _artist_changes(current, repaired, hidden_sort=retitle is not None)
        if changed and not title_restored:
            return outcome | {"outcome": "refused", **_artist_difference(current, changed)}
        store.append(
            operation_id=operation.operation_id,
            event_type="UNDO_STARTED",
            artist_rating_key=key,
            message=f"Undoing the repair of {current.title!r}.",
            details={"current": current.document()},
        )
        library_key = str(settings.plex_library_key)
        actions: list[str] = []
        try:
            if retitle is not None and not title_restored:
                fields = self._service._run_plex_mutation(
                    undo_fields,
                    self._service.session_factory,
                    client,
                    library_key,
                    operation.operation_id,
                    only_item=key,
                    only_fields={"title", "titleSort"},
                )
                if not fields["sent"]:
                    from beatneat.ui.plex_undo import field_result

                    raise _StepNotConfirmed(field_result(fields))
                actions.append("title_restored")
            if unmatch is not None and unmatch.get("guid_before"):
                if actions:
                    check = next(iter(client.read_artist_details([key])), None)
                    if check is None or check.rating_key != key or _artist_changes(check, halfway):
                        from beatneat.ui.messages_tools_plex import PLEX_TOOLS_AGAIN_UNFINISHED

                        raise _StepNotConfirmed(PLEX_TOOLS_AGAIN_UNFINISHED())
                self._service._run_plex_mutation(
                    client.match_item,
                    key,
                    guid=str(unmatch["guid_before"]),
                    name=str(unmatch.get("title_before") or current.title or ""),
                )
                actions.append("match_restored")
        except (PlexIntegrationError, ValueError, _StepNotConfirmed) as exc:
            message = str(exc) or type(exc).__name__
            try:
                check = next(iter(client.read_artist_details([key])), None)
            except PlexIntegrationError:
                retry: dict[str, Any] = {"can_retry": True}
            else:
                retry = _artist_retry(check, repaired, halfway if retitle else None, before)
            if retitle and not title_restored and not actions and retry.get("can_retry"):
                from beatneat.db.plex_fields import edits

                # An unanswered PUT spends the field receipt too. Only a
                # failure before durable intent can retry the same edit.
                if any(
                    row["attempted"]
                    for row in edits(self._service.session_factory, operation.operation_id)
                    if row["item"] == key and row["field"] in {"title", "titleSort"}
                ):
                    retry.pop("can_retry")
            store.append(
                operation_id=operation.operation_id,
                event_type="UNDO_FAILED",
                artist_rating_key=key,
                message=f"Undo stopped: {message}",
                details={"error": message, "actions": actions},
            )
            return outcome | {
                "outcome": "failed",
                "message": message,
                "actions": actions,
                **retry,
            }
        findings: dict[str, Any] = {}
        restored = False
        latest: PlexArtistDetails | None = None
        for delay in type(self).verify_delays_seconds:
            if delay > 0:
                time.sleep(delay)
            try:
                latest = next(iter(client.read_artist_details([key])), None)
            except PlexIntegrationError as exc:
                findings = {"error": str(exc)}
                continue
            findings = {"item": latest.document() if latest else None}
            if latest is None or latest.rating_key != key:
                continue
            title_ok = latest.title == before.get("title")
            lock_ok = latest.title_locked == before.get("title_locked")
            match_ok = latest.guid == before.get("guid")
            sort_ok = latest.title_sort == before.get("title_sort")
            sort_lock_ok = latest.title_sort_locked == before.get("title_sort_locked")
            findings |= {
                "title_restored": title_ok,
                "lock_restored": lock_ok,
                "match_restored": match_ok,
                "sort_title_restored": sort_ok,
                "sort_lock_restored": sort_lock_ok,
            }
            restored = title_ok and lock_ok and match_ok and sort_ok and sort_lock_ok
            if restored:
                break
        store.append(
            operation_id=operation.operation_id,
            event_type="UNDONE" if restored else "UNDO_FAILED",
            artist_rating_key=key,
            message=(
                "Plex shows the previous title, locks and match again."
                if restored
                else "Plex accepted the Undo but a fresh read does not show all of it."
            ),
            details={"verification": findings, "actions": actions},
        )
        retry = {}
        if not restored:
            retry = (
                {"can_retry": True}
                if latest is None and "error" in findings
                else _artist_retry(latest, repaired, halfway if retitle else None, before)
            )
        return outcome | {
            "outcome": "undone" if restored else "unverified",
            **retry,
            "actions": actions,
            "verification": findings,
            "refiled_tracks_left": _refiled_tracks(operation),
        }

    # -- journal --------------------------------------------------------------------------------

    def journal(
        self,
        *,
        limit: int = 100,
        rating_key: str | None = None,
        batch_id: str | None = None,
    ) -> dict[str, Any]:
        if rating_key is not None:
            _rating_keys([rating_key], maximum=1)
        if batch_id is not None and not _OPERATION_ID.fullmatch(batch_id):
            raise ValueError("batch_id is 32 lowercase hex characters.")
        store = self._store()
        operations = store.list_recent(limit=limit, artist_rating_key=rating_key, batch_id=batch_id)
        interrupted = store.interrupted_operation_ids()
        return {
            "items": [operation.document() for operation in operations],
            "count": len(operations),
            "interrupted_operation_ids": list(interrupted),
            "interrupted_note": (
                (
                    "The repair was interrupted. Check this artist in Plex by its rating key "
                    "to see its current state."
                )
                if interrupted
                else None
            ),
            "undo": {"available": True, "note": UNDO_NOTE, "merge_note": MERGE_UNDO_NOTE},
        }


_ARTIST_FIELDS = ("guid", "title", "title_locked", "title_sort", "title_sort_locked")


def _artist_changes(
    current: PlexArtistDetails, expected: dict[str, Any], *, hidden_sort: bool = False
) -> list[str]:
    fields = current.document()
    # Plex can omit a sort title equal to the displayed title. Still compare its lock.
    if hidden_sort and current.title_sort is None and expected.get("title_sort") == current.title:
        fields["title_sort"] = current.title
    return [key for key in _ARTIST_FIELDS if key not in expected or fields[key] != expected[key]]


def _artist_difference(current: PlexArtistDetails, changed: list[str]) -> dict[str, Any]:
    item = {"title": current.title or current.rating_key, "changed_fields": changed}
    return item | {"message": artist_difference(item)}


def artist_difference(item: Mapping[str, Any]) -> str:
    """Render the recorded field names in the caller's language, including after transport."""
    from beatneat.ui import messages_tools_plex as words

    labels = {
        "guid": words.PLEX_ARTISTS_MATCH,
        "title": words.PLEX_ARTISTS_NAME,
        "title_locked": words.PLEX_ARTISTS_TITLE_LOCK,
        "title_sort": words.PLEX_ARTISTS_SORT_TITLE,
        "title_sort_locked": words.PLEX_ARTISTS_SORT_LOCK,
    }
    fields = [labels[key]() for key in item.get("changed_fields", ()) if key in labels]
    if not fields:
        return ""
    return words.PLEX_ARTISTS_UNDO_CHECK(artist=item["title"], fields=", ".join(fields))


def _artist_retry(
    current: PlexArtistDetails | None,
    repaired: dict[str, Any],
    halfway: dict[str, Any] | None,
    before: dict[str, Any],
) -> dict[str, Any]:
    """A retry has the same two legal starting points as Undo."""
    if current is None or current.rating_key != repaired.get("rating_key"):
        return {}
    if not _artist_changes(current, repaired, hidden_sort=halfway is not None) or (
        halfway is not None and not _artist_changes(current, halfway)
    ):
        return {"can_retry": True}
    changed = _artist_changes(current, before)
    return _artist_difference(current, changed) if changed else {}


def _sort_as_planned(
    item: PlexArtistDetails | None, step: RepairStep, before: dict[str, Any]
) -> tuple[bool, bool]:
    if step.title_sort is not None:
        return _sort_title_shown(item, step.title_sort, lock=step.lock)
    old = before.get("title_sort")
    if item is None or item.title_sort_locked != before.get("title_sort_locked"):
        return False, False
    omitted = item.title_sort is None and old is not None and item.title == old
    return item.title_sort == old or omitted, omitted


def _sort_title_shown(
    item: PlexArtistDetails | None, wanted: str | None, *, lock: bool
) -> tuple[bool, bool]:
    """``(set, omitted)``: Plex shows the sort title ``wanted`` (``None``: none was sent).

    Plex omits ``titleSort`` when it equals the title (seen read-only: the
    two retitles of the 0.7.62 pilot that sent the title as the sort title read back without
    one, both sort-title locks set), so an absent sort title is the requested one exactly when
    the requested one is the title Plex shows and the sort title's lock is as requested. Any
    other absent or different sort title is not the requested one.
    """

    if wanted is None:
        return True, False
    if item is None or item.title_sort_locked != lock:
        return False, False
    if item.title_sort is not None:
        return item.title_sort == wanted, False
    omitted = item.title == wanted and item.title_sort_locked == lock
    return omitted, omitted


def sort_title_followups(
    operations: Sequence[PlexArtistRepairOperation],
) -> dict[str, tuple[str, str]]:
    """Rating key -> (title set, previous title) of the items whose latest journaled repair
    retitled them while Plex showed no sort title and sent none (0.7.62): the previous title
    stayed the sort title. Newest operation per item first; an Undo or a failure ends it."""

    found: dict[str, tuple[str, str]] = {}
    seen: set[str] = set()
    for operation in operations:
        key = operation.artist_rating_key
        if key in seen:
            continue
        seen.add(key)
        if operation.state not in {"VERIFIED", "UNVERIFIED"}:
            continue
        retitle = next(
            (step for step in reversed(operation.steps_done) if step.get("kind") == "retitle"),
            None,
        )
        if retitle is None or retitle.get("title_sort_after") is not None:
            continue
        if operation.state == "VERIFIED" and retitle.get("verify_unchanged_sort"):
            continue
        if retitle.get("title_sort_before") is not None:
            continue
        before, after = retitle.get("title_before"), retitle.get("title_after")
        if (
            isinstance(before, str)
            and isinstance(after, str)
            and stale_sort_title(after, before, before)
        ):
            found[key] = (after, before)
    return found


def _refiled_tracks(operation: PlexArtistRepairOperation) -> list[dict[str, Any]]:
    return [
        {
            "rating_key": track.get("rating_key"),
            "path": track.get("path"),
            "album_rating_key_before": track.get("album_rating_key_before"),
            "artist_rating_key_before": track.get("artist_rating_key_before"),
        }
        for step in operation.steps_done
        if step.get("kind") == "refile"
        for track in cast(list[dict[str, Any]], step.get("tracks") or [])
        if track.get("sent")
    ]


def _step_from(document: dict[str, Any]) -> RepairStep:
    from beatneat.domain.plex_artist_repair import RefileTrack

    kind = document.get("kind")
    if kind == "unmatch":
        return RepairStep("unmatch")
    if kind == "retitle":
        return RepairStep(
            "retitle",
            title=str(document["title"]),
            title_sort=document.get("title_sort"),
            lock=bool(document.get("lock", True)),
        )
    if kind == "refile":
        return RepairStep(
            "refile",
            tracks=tuple(
                RefileTrack(
                    rating_key=str(track["rating_key"]),
                    path=track.get("path"),
                    album_artist=str(track["album_artist"]),
                    album=str(track["album"]),
                    identity=str(track.get("identity_id", "k:")).partition(":")[2],
                    album_rating_key=track.get("album_rating_key_before"),
                )
                for track in cast(list[dict[str, Any]], document.get("tracks") or [])
            ),
            target_rating_keys=tuple(document.get("target_rating_keys") or ()),
        )
    raise ValueError(f"Unknown repair step {kind!r}.")


def _step_counts(plan: Sequence[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for entry in plan:
        for step in entry["plan"]["steps"]:
            counts[step["kind"]] = counts.get(step["kind"], 0) + 1
    return dict(sorted(counts.items()))


def _classes(values: Sequence[str] | None) -> set[str]:
    if values is None:
        return set(ATTENTION_CLASSES)
    clean = {str(value).strip() for value in values if str(value).strip()}
    unknown = clean - set(CLASSES)
    if not clean or unknown:
        raise ValueError(f"classes are among {', '.join(CLASSES)}.")
    return clean


def _rating_keys(values: Sequence[str] | None, *, maximum: int) -> list[str]:
    ordered = [str(value).strip() for value in values or ()]
    if not 1 <= len(ordered) <= maximum or len(set(ordered)) != len(ordered):
        raise ValueError(f"Name 1-{maximum} distinct Plex artist rating keys.")
    if not all(_RATING_KEY.fullmatch(value) for value in ordered):
        raise ValueError("Plex artist rating keys are letters, digits, '-' or '_'.")
    return ordered


def _names_of(analysis: ItemAnalysis) -> list[str]:
    """What a search finds an artist item by: its title, and the artists its tracks name."""

    return [
        analysis.facts.title,
        *(
            str(group.identity.canonical or group.identity.key)
            for group in analysis.classification.groups
        ),
    ]


def _few_snapshot(
    check: ArtistItemsCheck, result: AuditResult, resolver: IdentityResolver
) -> _Snapshot:
    """The snapshot of a few items. Its counts are theirs alone, and its sources say so."""

    names = check.names
    tracks = sum(len(analysis.facts.tracks) for analysis in result.analyses.values())
    return _Snapshot(
        result=result,
        catalog=ArtistCatalog(
            artists=names.plex_items,
            membership=check.membership,
            track_count=tracks,
            tracks_without_artist=0,
            read_seconds=0.0,
        ),
        resolver=resolver,
        sources={
            "whole_library": False,
            "plex": {
                "artists": len(names.plex_items),
                "agent_matched": sum(item.agent_guid is not None for item in names.plex_items),
                "artists_read": len(result.analyses),
                "tracks": tracks,
            },
            "inventory_files": len(check.inventory.by_path),
            "identities": len(names.model().identities),
        },
        listed_at=names.built_at,
        model=names.model(),
    )


def _digest(value: object) -> str:
    """The service's confirmation digest: SHA-256 of the canonical JSON of the authority."""

    return hashlib.sha256(
        json.dumps(jsonable(value), sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


__all__ = [
    "PLEX_EFFECTS",
    "UNDO_NOTE",
    "PlexArtistRepairOperations",
    "artist_difference",
    "invalidate_plex_artist_cache",
]
