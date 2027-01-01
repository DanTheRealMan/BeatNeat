"""Read-only audit of the Plex artist items against their tracks' tags (0.7.62).

Sources, all read-only:

- Plex: the music library's artist items (rating key, title, agent guid) and its track catalog
  (which artist and album hold each file), one page at a time
  (``PlexClient.list_track_membership``);
- the inventory: every file's artist, album artist, album and date, and the songs whose original
  release is a compilation (they stay under Various Artists, as ``plex.sync`` files them);
- the artist-name model of ``application/artist_names`` (identities, canonical spellings and
  their sources; user overrides win) and the local MusicBrainz alias graph.

Each track's file names the album artist Plex should file it under (``expected_album_artist``,
the rule of ``plex.sync``); its identity is the artist-name authority's. ``domain/
plex_artist_repair`` then classifies every item and plans its repair. Nothing here writes.

0.7.89: under ``plex_various_artists_tag_authority`` enforce (the default) a file tagged as a
Various Artists album's track (``domain.various_artists.various_artists_tagged``) belongs under
"Various Artists"; ``read_inventory_index(va_authority=...)`` carries the setting to each row.
"""

from __future__ import annotations

import os
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import PurePath
from threading import Event
from typing import Any, Final, Protocol

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application import gui_yield
from beatneat.application.artist_names import AliasGraph, ArtistNameModel
from beatneat.application.batch_reads import ordered_reads
from beatneat.application.check_steps import REPORT_SECONDS, CheckSteps
from beatneat.application.plex_integration import PlexTrackMembership
from beatneat.application.release_policy import VA_ORIGINAL_MARKER
from beatneat.config import UserSettings
from beatneat.db.inventory_scope import library_sql
from beatneat.domain.artist_names import (
    PlexArtistItem,
    artist_spelling_key,
    clean_spelling,
    split_featured_credit,
)
from beatneat.domain.plex_artist_merge import (
    MULTI_MATCH_SOURCES,
    MULTI_MATCH_SPELLINGS,
    MergeCounts,
    MergeMember,
    MergePlan,
    MergeSettings,
    canonical_of,
    plan_merge,
)
from beatneat.domain.plex_artist_repair import (
    CLASS_MESSAGES,
    AuditCounts,
    Classification,
    IdentityRef,
    ItemFacts,
    RepairPlan,
    RepairSettings,
    TrackFact,
    as_duplicate,
    classify,
    is_duplicate,
    is_generic_artist,
    plan_repair,
    rating_key_order,
    title_homes,
    uninverted,
)
from beatneat.domain.various_artists import VARIOUS_ARTISTS_TITLE, various_artists_tagged

_GENERIC_KEYS: Final[Mapping[str, str]] = {
    "various": "variousartists",
    "variousartist": "variousartists",
    "va": "variousartists",
    "unknown": "unknownartist",
}
# 0.9.11: what these are called, whichever of their spellings a check meets first.
_GENERIC_NAMES: Final[Mapping[str, str]] = {
    "variousartists": VARIOUS_ARTISTS_TITLE,
    "unknownartist": "Unknown Artist",
    "multipleartists": "Multiple Artists",
    "aavv": "AA.VV.",
}
# 0.9.10: a check says how far it is, and sees Cancel, after this many rows of one read.
_STEP_ROWS: Final = 500
# 0.9.11: the files that one of several reads side by side takes at a time.
_LANE_PATHS: Final = 250
_BLOCKER_ACTIONS: Final[Mapping[str, str]] = {
    "duplicate_items": "plex.artists.merge.preview",
    "various_artists_container": "plex.misfiled.list",
    "generic_tags": "library.artist_names.audit",
    "title_is_alias": "library.artist_names.audit",
    "tags_inverted_name": "library.artist_names.audit",
    "title_is_musicbrainz_name": "library.artist_names.audit",
    "joint_credit": "library.artist_names.audit",
    "identity_needs_decision": "library.artist_names.overrides.set",
    "foreign_tracks_are_aliases": "library.artist_names.audit",
    "no_inventory_tracks": "library.scan",
    "unknown_tracks_present": "library.scan",
}


def repair_settings(settings: UserSettings) -> RepairSettings:
    """The repair plan's settings from the user settings (``plex_artist_repair_*``)."""

    return RepairSettings(
        lock_titles=settings.plex_artist_repair_lock_titles,
        unmatch_contradicting=settings.plex_artist_repair_unmatch_contradicting,
        refile_tracks=settings.plex_artist_repair_refile_tracks,
        joint_credits=settings.plex_artist_repair_joint_credits,
        release_billing=settings.artist_name_release_billing == "release_credit",
    )


def merge_settings(settings: UserSettings) -> MergeSettings:
    """0.7.63: the merge plan's settings (``plex_artist_merge_*``, the repair's title lock)."""

    return MergeSettings(
        require_canonical_tags=settings.plex_artist_merge_require_canonical_tags,
        lock_titles=settings.plex_artist_repair_lock_titles,
        agent_match_canonical=settings.plex_artist_merge_agent_match_canonical,
        multi_match_spelling=settings.plex_artist_merge_multi_match_spelling,
    )


def expected_album_artist(
    album_artist: str | None,
    artist: str | None,
    *,
    various_original: bool = False,
    compilation: bool | None = False,
    va_authority: str = "allow_track_artist",
    va_decided: bool = True,
) -> str | None:
    """The album artist ``plex.sync`` files a track under (``service._plex_album_owner``).

    0.7.90 (part A, ``plex_various_artists_split_repair_scope`` decided_only): a Various
    Artists-tagged track whose Various Artists album artist nobody decided (``va_decided``
    False; ``application/various_artists_decisions``) has no expected album artist (None): it is
    left where Plex has it until research decides its album.

    0.7.89, ``va_authority`` ``enforce`` (``plex_various_artists_tag_authority``, the
    application's default): a file tagged as a Various Artists album's track (its album-artist
    tag a Various Artists name in any language, or empty with ``compilation`` set) belongs under
    "Various Artists", so the album stays together in Plex.

    ``allow_track_artist`` (this function's default, the 0.6.24-0.7.88 rule): the album-artist
    tag, unless it is generic ("Various Artists"): then the track artist, so a compilation's
    track is listed under its own act. A song whose original release is a soundtrack or
    compilation (``VA_ORIGINAL_MARKER``) keeps its album-artist tag.
    """

    cleaned_album_artist = " ".join(album_artist.split()) if album_artist else None
    cleaned_artist = " ".join(artist.split()) if artist else None
    if va_authority == "enforce" and various_artists_tagged(cleaned_album_artist, compilation):
        return VARIOUS_ARTISTS_TITLE if va_decided else None
    if various_original and cleaned_album_artist:
        return cleaned_album_artist
    generic = {"various artist", "various artists"}
    if cleaned_album_artist and cleaned_album_artist.casefold() not in generic:
        return cleaned_album_artist
    if cleaned_artist and cleaned_artist.casefold() not in generic:
        return cleaned_artist
    return cleaned_album_artist or cleaned_artist


# -- the inventory ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class InventoryTrack:
    record_id: int
    path: str
    artist: str | None
    album_artist: str | None
    album: str | None
    date: str | None
    various_original: bool = False
    # 0.7.89: plex_various_artists_tag_authority and the file's compilation flag (read only when
    # the album-artist tag is empty and a caller needed it; None: not read).
    va_authority: str = "allow_track_artist"
    compilation: bool | None = None
    # 0.7.90 (part A): whether the file's Various Artists album artist was decided (written,
    # researched or verified, or a convention album); True unless the decided_only scope found it
    # undecided (application/various_artists_decisions).
    va_decided: bool = True

    @property
    def expected_album_artist(self) -> str | None:
        return expected_album_artist(
            self.album_artist,
            self.artist,
            various_original=self.various_original,
            compilation=self.compilation,
            va_authority=self.va_authority,
            va_decided=self.va_decided,
        )

    @property
    def va_undecided(self) -> bool:
        """0.7.90: a Various Artists-tagged file whose Various Artists tags nobody decided."""

        return not self.va_decided and various_artists_tagged(self.album_artist, self.compilation)


@dataclass(slots=True)
class InventoryIndex:
    """Inventory files by normalized path (``repositories.normalize_path``)."""

    by_path: dict[str, InventoryTrack] = field(default_factory=dict)
    read_seconds: float = 0.0

    def get(self, path: PurePath | str) -> InventoryTrack | None:
        raw = str(path)
        for candidate in dict.fromkeys(
            (raw, unicodedata.normalize("NFC", raw), unicodedata.normalize("NFD", raw))
        ):
            found = self.by_path.get(os.path.normcase(os.path.abspath(candidate)))
            if found is not None:
                return found
        return None


def _date_text(date: object, year: object) -> str | None:
    if isinstance(date, str) and date.strip():
        return date.strip()
    if isinstance(year, int) and not isinstance(year, bool) and year > 0:
        return str(year)
    return None


def read_inventory_index(
    session_factory: sessionmaker[Session],
    *,
    normalized_paths: Iterable[str] | None = None,
    va_authority: str = "allow_track_artist",
    va_scope: str = "all",
    convention_albums: frozenset[str] = frozenset(),
    steps: CheckSteps | None = None,
    library_only: bool = False,
) -> InventoryIndex:
    """Current inventory rows (all, or those of ``normalized_paths``) with the VA originals;
    ``va_authority`` (0.7.89) is ``plex_various_artists_tag_authority``. 0.7.90 (part A):
    ``va_scope`` is ``plex_various_artists_split_repair_scope``; under ``decided_only`` (with
    enforce) each Various Artists-tagged row knows whether its tags were decided
    (``InventoryTrack.va_decided``; ``convention_albums`` are folded album titles).
    ``library_only`` (0.9.11): of ``normalized_paths`` only what the read of all rows has."""

    started = time.monotonic()
    index = InventoryIndex()
    wanted = None if normalized_paths is None else list(dict.fromkeys(normalized_paths))
    columns = (
        "SELECT id, path, normalized_path, artist, album_artist, album, date, year "
        "FROM inventory_records WHERE status NOT IN ('unavailable', 'error')"
    )
    marker_query = (
        "SELECT DISTINCT i.normalized_path FROM inventory_records i "
        "JOIN identification_candidates c ON c.inventory_record_id = i.id "
        "WHERE c.status = 'applied' AND instr(c.query_summary, :marker) > 0"
    )

    def read_some(paths: Sequence[str]) -> tuple[list[Any], list[str]]:
        names = ",".join(f":p{position}" for position in range(len(paths)))
        with session_factory() as session:
            library, values = library_sql(session) if library_only else ("1", {})
            found = session.execute(
                text(f"{columns} AND normalized_path IN ({names}) AND {library}"),  # nosec B608
                {**values, **{f"p{position}": value for position, value in enumerate(paths)}},
            ).all()
            # A few items' files (a preview): only their candidates, by the record ids.
            id_names = ",".join(f":r{position}" for position in range(len(found)))
            marked = session.execute(
                text(f"{marker_query} AND i.id IN ({id_names})"),  # nosec B608
                {
                    "marker": VA_ORIGINAL_MARKER,
                    **{f"r{position}": int(row[0]) for position, row in enumerate(found)},
                },
            )
            return list(found), [str(value) for (value,) in marked]

    rows: list[Any] = []
    originals: set[str] = set()
    if wanted is None:
        with session_factory() as session:
            # 0.8.35 (part QB): every library row, pausing for a busy window (gui_yield).
            library, values = library_sql(session)
            for row in session.execute(text(f"{columns} AND {library}"), values):
                gui_yield.pause_for_gui()
                if steps is not None and len(rows) % _STEP_ROWS == 0:
                    steps.at(len(rows) // 2, steps.songs)
                rows.append(row)
            if rows:
                for (value,) in session.execute(text(marker_query), {"marker": VA_ORIGINAL_MARKER}):
                    originals.add(str(value))
    else:
        # 0.9.11: several batches at once; on a cold start each file waits for the disk.
        batches = [
            wanted[start : start + _LANE_PATHS] for start in range(0, len(wanted), _LANE_PATHS)
        ]
        for some, marked in ordered_reads(read_some, batches):
            rows.extend(some)
            originals.update(marked)
    decided: frozenset[str] | None = None
    if va_authority == "enforce" and va_scope == "decided_only" and rows:
        from beatneat.application.various_artists_decisions import decided_paths

        decided = decided_paths(
            session_factory,
            normalized_paths=None if wanted is None else [str(row[2]) for row in rows],
        )
    for number, row in enumerate(rows):
        gui_yield.pause_for_gui()
        if steps is not None and number % _STEP_ROWS == 0:
            steps.at((len(rows) + number) // 2, len(rows))
        record_id, path, normalized, artist, album_artist, album, date, year = row
        cleaned_album = clean_spelling(album) or None
        index.by_path[str(normalized)] = InventoryTrack(
            record_id=int(record_id),
            path=str(path),
            artist=clean_spelling(artist) or None,
            album_artist=clean_spelling(album_artist) or None,
            album=clean_spelling(album) or None,
            date=_date_text(date, year),
            various_original=str(normalized) in originals,
            va_authority=va_authority,
            va_decided=(
                True
                if decided is None
                else str(normalized) in decided
                or str(normalized) in originals
                or (
                    cleaned_album is not None
                    and " ".join(cleaned_album.casefold().split()) in convention_albums
                )
            ),
        )
    index.read_seconds = round(time.monotonic() - started, 3)
    return index


# -- identities ---------------------------------------------------------------------------------


class IdentityResolver:
    """An album-artist spelling -> its artist identity (the artist-name authority's)."""

    def __init__(self, model: ArtistNameModel | None, aliases: AliasGraph | None = None) -> None:
        self._model = model
        self._aliases = aliases or AliasGraph()
        self._cache: dict[str, IdentityRef] = {}
        self.identities: dict[str, IdentityRef] = {}

    def artist_ids(self, name: str | None) -> frozenset[str]:
        found = self._aliases.unique_artist(name)
        return frozenset({found}) if found else frozenset()

    def resolve(self, value: str) -> IdentityRef:
        clean = clean_spelling(value)
        cached = self._cache.get(clean)
        if cached is not None:
            return cached
        reference = self._resolve(clean)
        self._cache[clean] = reference
        self.identities.setdefault(reference.key, reference)
        return reference

    def _resolve(self, clean: str) -> IdentityRef:
        own_key = artist_spelling_key(clean)
        if is_generic_artist(clean):
            key = _GENERIC_KEYS.get(own_key, own_key)
            canonical = _GENERIC_NAMES.get(key) or clean.title()
            return IdentityRef(key=key, canonical=canonical, source="generic", generic=True)
        model = self._model
        if model is None:
            return IdentityRef(key=own_key, canonical=None, status="unknown")
        key = own_key
        plan = model.target_for("album_artist", clean)
        if plan is not None and plan.variant_class in {"auto", "featured", "needs_decision"}:
            key = plan.identity_key
        identity = model.identities.get(key)
        if identity is None:
            credit = split_featured_credit(clean)
            primary = artist_spelling_key(credit.primary) if credit is not None else ""
            if primary and primary in model.identities:
                key, identity = primary, model.identities[primary]
        if identity is None:
            return IdentityRef(key=key, canonical=None, status="unknown")
        decision = identity.decision
        musicbrainz_name = decision.alternatives.get("musicbrainz")
        musicbrainz_ids = set(identity.musicbrainz_ids)
        if decision.musicbrainz_id:
            musicbrainz_ids.add(decision.musicbrainz_id)
        return IdentityRef(
            key=key,
            canonical=decision.canonical if decision.status == "ok" else None,
            source=decision.source,
            status=decision.status,
            musicbrainz_name=musicbrainz_name if isinstance(musicbrainz_name, str) else None,
            musicbrainz_id=decision.musicbrainz_id,
            plex_guid=decision.plex_guid,
            musicbrainz_ids=tuple(sorted(musicbrainz_ids)),
        )


# -- the Plex catalog ---------------------------------------------------------------------------


class MembershipClient(Protocol):
    def list_track_membership(
        self,
        library_key: str,
        *,
        page_size: int = ...,
        is_cancelled: Callable[[], bool] | None = ...,
        progress: Callable[[int, int | None, str], None] | None = ...,
    ) -> tuple[PlexTrackMembership, ...]: ...


class PathMapper(Protocol):
    def to_windows(self, plex_path: str) -> PurePath | None: ...


@dataclass(slots=True)
class ArtistCatalog:
    """Every artist item and the tracks Plex lists under each (read once, then cached)."""

    artists: tuple[PlexArtistItem, ...]
    membership: dict[str, list[PlexTrackMembership]]
    track_count: int
    tracks_without_artist: int
    read_seconds: float
    read_at: float = field(default_factory=time.time)


def read_artist_catalog(
    client: MembershipClient,
    library_key: str,
    artists: Sequence[PlexArtistItem],
    *,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int | None, str], None] | None = None,
) -> ArtistCatalog:
    started = time.monotonic()
    tracks = client.list_track_membership(library_key, is_cancelled=is_cancelled, progress=progress)
    membership: dict[str, list[PlexTrackMembership]] = {}
    orphans = 0
    for track in tracks:
        if track.artist_rating_key is None:
            orphans += 1
            continue
        membership.setdefault(track.artist_rating_key, []).append(track)
    return ArtistCatalog(
        artists=tuple(artists),
        membership=membership,
        track_count=len(tracks),
        tracks_without_artist=orphans,
        read_seconds=round(time.monotonic() - started, 3),
    )


class CatalogReading:
    """0.9.11: Plex's track list, read beside the rest of a check: nearly all of its time is
    waiting for Plex. Ending the ``with`` block before :meth:`result` gives the reading up."""

    def __init__(
        self,
        client: MembershipClient,
        library_key: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> None:
        self._done = 0
        self._given_up = Event()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="plex-tracks")
        self._reading = self._executor.submit(
            read_artist_catalog,
            client,
            library_key,
            (),
            is_cancelled=lambda: (
                self._given_up.is_set() or (is_cancelled is not None and is_cancelled())
            ),
            progress=self._note,
        )

    def _note(self, done: int, _total: int | None, _phase: str) -> None:
        self._done = done

    def __enter__(self) -> CatalogReading:
        return self

    def __exit__(self, *_ended: object) -> None:
        # A page still on its way is not waited for.
        self._given_up.set()
        self._executor.shutdown(wait=False)

    def result(
        self, artists: Sequence[PlexArtistItem], steps: CheckSteps, expected: int
    ) -> ArtistCatalog:
        """The catalog with these artist items, once Plex has given every page."""

        while True:
            try:
                catalog = self._reading.result(timeout=REPORT_SECONDS)
            except TimeoutError:
                if self._reading.done():
                    raise  # Plex's own time ran out, not this wait's
                steps.stop_if_cancelled()
                steps.at(self._done, expected)
                continue
            steps.stop_if_cancelled()
            return replace(catalog, artists=tuple(artists))


# -- the audit ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ItemAnalysis:
    """One artist item, its class and its repair plan."""

    facts: ItemFacts
    classification: Classification
    plan: RepairPlan
    other_items: tuple[PlexArtistItem, ...] = ()
    # 0.7.63: the merge of the item's identity when several items are titled for it.
    merge: MergePlan | None = None

    @property
    def item_class(self) -> str:
        return self.classification.item_class

    def document(self, *, include_track_keys: bool = False) -> dict[str, Any]:
        facts = self.facts
        classification = self.classification
        unknown = Counter(
            str(track.unknown_reason or "unknown") for track in classification.unknown
        )
        blockers = [code for code in self.plan.blockers if code != "nothing_to_repair"]
        next_action = (
            "plex.artists.repair.preview"
            if self.plan.repairable
            else next(
                (_BLOCKER_ACTIONS[code] for code in blockers if code in _BLOCKER_ACTIONS), None
            )
        )
        merge = self.merge
        taking_part = bool(
            merge is not None
            and merge.mergeable
            and facts.rating_key in {merge.primary, *merge.duplicates}
        )
        if next_action == "plex.artists.merge.preview" and not taking_part:
            # Not merged here: the tags first (the unification also merges the items), the
            # other artists' tracks first (a repair), else the artist-name review list.
            refusal = next(
                (
                    str(entry.get("code"))
                    for entry in (merge.refused if merge is not None else ())
                    if entry.get("rating_key") == facts.rating_key
                ),
                None,
            )
            next_action = {
                "tags_still_differ": "library.artist_names.unify.preview",
                "holds_other_artists": "plex.artists.repair.preview",
                "unknown_tracks_present": "library.scan",
            }.get(refusal or "", "library.artist_names.audit")
        single = classification.single
        if (
            next_action is None
            and single is not None
            and single.relation == "tag_spelling"
            and classification.item_class == "ok"
        ):
            # Plex mirrors a tag that is not the act's spelling (a featured album-artist
            # credit): the tag unification writes the act and re-files the track.
            next_action = "library.artist_names.unify.preview"
        document: dict[str, Any] = {
            "rating_key": facts.rating_key,
            "title": facts.title,
            "guid": facts.guid,
            "agent_matched": facts.agent_guid is not None,
            "album_count": facts.album_count,
            "class": classification.item_class,
            "class_message": CLASS_MESSAGES[classification.item_class],
            "relation": (
                classification.single.relation if classification.single is not None else None
            ),
            "track_count": len(facts.tracks),
            "known_track_count": len(facts.tracks) - len(classification.unknown),
            "unknown_track_count": len(classification.unknown),
            "unknown_reasons": dict(sorted(unknown.items())),
            "identities": [
                group.document(include_tracks=include_track_keys) for group in classification.groups
            ],
            "home_identity_id": (
                f"k:{classification.home.identity.key}" if classification.home else None
            ),
            "other_items": [
                {
                    "rating_key": other.rating_key,
                    "title": other.title,
                    "agent_matched": other.agent_guid is not None,
                }
                for other in self.other_items
            ],
            "plan": self.plan.document(),
            "repairable": self.plan.repairable,
            "merge": None if merge is None else merge.document(),
            # The item takes part in its artist's merge (the primary or a duplicate merged).
            "mergeable": taking_part,
            "next_action": next_action,
        }
        if include_track_keys:
            document["track_rating_keys"] = sorted(
                (track.rating_key for track in facts.tracks), key=rating_key_order
            )
        return document


def track_facts(
    tracks: Iterable[PlexTrackMembership],
    *,
    inventory: InventoryIndex,
    resolver: IdentityResolver,
    mapper: PathMapper,
) -> tuple[TrackFact, ...]:
    """What each track's file says (``unknown_reason`` when the inventory cannot tell)."""

    facts: list[TrackFact] = []
    for track in tracks:
        mapped = [
            local for path in track.file_paths if (local := mapper.to_windows(path)) is not None
        ]
        record = next(
            (found for local in mapped if (found := inventory.get(local)) is not None), None
        )
        if record is None:
            facts.append(
                TrackFact(
                    rating_key=track.rating_key,
                    path=str(mapped[0]) if mapped else (track.file_paths or (None,))[0],
                    identity=None,
                    value=None,
                    album_rating_key=track.album_rating_key,
                    unknown_reason="not_in_inventory" if mapped else "outside_mapping",
                )
            )
            continue
        value = record.expected_album_artist
        if not value:
            facts.append(
                TrackFact(
                    rating_key=track.rating_key,
                    path=record.path,
                    identity=None,
                    value=None,
                    album=record.album,
                    date=record.date,
                    album_rating_key=track.album_rating_key,
                    # 0.7.90: undecided Various Artists tags are left where Plex has them.
                    unknown_reason="va_undecided" if record.va_undecided else "untagged",
                )
            )
            continue
        identity = resolver.resolve(value)
        facts.append(
            TrackFact(
                rating_key=track.rating_key,
                path=record.path,
                identity=identity.key,
                value=clean_spelling(value),
                album=record.album,
                date=record.date,
                album_rating_key=track.album_rating_key,
                artist_ids=resolver.artist_ids(value),
            )
        )
    return tuple(facts)


def item_facts(
    artist: PlexArtistItem,
    tracks: Iterable[PlexTrackMembership],
    *,
    inventory: InventoryIndex,
    resolver: IdentityResolver,
    mapper: PathMapper,
    title: str | None = None,
    guid: str | None = None,
) -> ItemFacts:
    name = title if title is not None else artist.title
    return ItemFacts(
        rating_key=artist.rating_key,
        title=name,
        guid=guid if guid is not None else artist.guid,
        # By their keys: Plex lists one artist's tracks in another order than the library's.
        tracks=track_facts(
            sorted(tracks, key=lambda track: rating_key_order(track.rating_key)),
            inventory=inventory,
            resolver=resolver,
            mapper=mapper,
        ),
        album_count=artist.album_count,
        title_artist_ids=resolver.artist_ids(name),
    )


@dataclass(slots=True)
class AuditResult:
    """Every item's analysis, the identities' home items and the counts."""

    analyses: dict[str, ItemAnalysis]
    homes: dict[str, list[str]]
    counts: AuditCounts
    performance: dict[str, Any]
    # 0.7.63: identity key -> the merge of its duplicate items, and their counts.
    merges: dict[str, MergePlan] = field(default_factory=dict)
    merge_counts: MergeCounts = field(default_factory=MergeCounts)

    def summary(self) -> dict[str, Any]:
        """The audit's counts with the merge counts (0.7.63)."""

        return {**self.counts.document(), "merge": self.merge_counts.document()}

    def ordered(self) -> list[ItemAnalysis]:
        """Items needing attention first (by class order), then by title and key. Of those that
        agree, the ones with tracks that could not be compared come first (0.9.9)."""

        order = {
            "title_differs": 0,
            "unrelated": 1,
            "mixed": 2,
            "duplicate_items": 3,
            "unknown_tracks": 4,
            "empty": 5,
            "ok": 6,
        }
        return sorted(
            self.analyses.values(),
            key=lambda analysis: (
                order.get(analysis.item_class, 9),
                analysis.item_class == "ok" and not analysis.classification.unknown,
                analysis.facts.title.casefold(),
                rating_key_order(analysis.facts.rating_key),
            ),
        )


def audit_catalog(
    catalog: ArtistCatalog,
    *,
    inventory: InventoryIndex,
    resolver: IdentityResolver,
    mapper: PathMapper,
    settings: RepairSettings,
    merge: MergeSettings | None = None,
    stale_sorts: Mapping[str, tuple[str, str]] | None = None,
    steps: CheckSteps | None = None,
    only: Collection[str] | None = None,
) -> AuditResult:
    """Classify every artist item and plan its repair (pure over the read sources).

    0.7.63: the items of each identity with a duplicate item get one merge plan
    (``domain/plex_artist_merge``); ``stale_sorts`` (rating key -> (title set, previous
    title), from the repair journal) plans the sort title of an item an earlier retitle left
    sorting as its previous title.

    0.9.11: ``only`` these items (rating keys) are compared and counted; the catalog still lists
    every artist item, since the titles of the others decide what is a duplicate. The answer about
    an item is complete when the items titled for the same artist are among them.
    """

    started = time.monotonic()
    by_key = {artist.rating_key: artist for artist in catalog.artists}
    facts: dict[str, ItemFacts] = {}
    compared = [artist for artist in catalog.artists if only is None or artist.rating_key in only]
    for artist in compared:
        # The songs' identities take most of this pass; the plans of the items the rest.
        if steps is not None:
            steps.at(len(facts), 2 * len(compared))
        facts[artist.rating_key] = item_facts(
            artist,
            catalog.membership.get(artist.rating_key, ()),
            inventory=inventory,
            resolver=resolver,
            mapper=mapper,
        )
    # 0.7.95 (ruling cg): an item whose tracks bill the act shorter is ok.
    classifications: dict[str, Classification] = {}
    for key, item in facts.items():
        if steps is not None:
            steps.at(2 * len(facts) + len(classifications), 4 * len(facts))
        classifications[key] = classify(
            item, resolver.identities, release_billing=settings.release_billing
        )
    homes = title_homes(catalog.artists)
    for key, classification in classifications.items():
        if is_duplicate(classification, homes):
            classifications[key] = as_duplicate(classification)
    merges = _merge_plans(
        facts, classifications, homes, resolver=resolver, settings=merge or MergeSettings()
    )
    merge_of = {member: plan for plan in merges.values() for member in plan.members}
    merge_counts = MergeCounts()
    for merge_plan in merges.values():
        merge_counts.add(merge_plan)
    counts = AuditCounts()
    analyses: dict[str, ItemAnalysis] = {}
    for key, item in facts.items():
        if steps is not None:
            steps.at(3 * len(facts) + len(analyses), 4 * len(facts))
        classification = classifications[key]
        followup = (stale_sorts or {}).get(key)
        plan = plan_repair(
            item,
            classification,
            settings=settings,
            homes=homes,
            stale_sort=followup[1] if followup and followup[0] == item.title else None,
        )
        others: list[PlexArtistItem] = []
        single = classification.single or classification.home
        if single is not None:
            others = [
                by_key[other]
                for other in homes.get(single.identity.key, ())
                if other != key and other in by_key
            ]
        counts.add(item, classification, plan)
        analyses[key] = ItemAnalysis(
            item, classification, plan, tuple(others), merge=merge_of.get(key)
        )
    return AuditResult(
        analyses=analyses,
        homes=homes,
        counts=counts,
        performance={"classify_seconds": round(time.monotonic() - started, 3)},
        merges=merges,
        merge_counts=merge_counts,
    )


def title_identity(resolver: IdentityResolver, title: str, key: str) -> str:
    """The identity the authority resolves an item's title to (an inverted "Last, First"
    title as the name in order when that is the wanted identity)."""

    found = resolver.resolve(title).key
    if found != key:
        in_order = uninverted(title)
        if in_order is not None and resolver.resolve(in_order).key == key:
            return key
    return found


def merge_members(
    key: str,
    facts: Mapping[str, ItemFacts],
    classifications: Mapping[str, Classification],
    homes: Mapping[str, Sequence[str]],
    *,
    resolver: IdentityResolver,
) -> list[MergeMember]:
    """Every item titled for identity ``key`` as a merge sees it."""

    return [
        MergeMember(
            facts=facts[rating_key],
            classification=classifications[rating_key],
            title_identity=title_identity(resolver, facts[rating_key].title, key),
        )
        for rating_key in homes.get(key, ())
        if rating_key in facts
    ]


def _merge_plans(
    facts: Mapping[str, ItemFacts],
    classifications: Mapping[str, Classification],
    homes: Mapping[str, Sequence[str]],
    *,
    resolver: IdentityResolver,
    settings: MergeSettings,
) -> dict[str, MergePlan]:
    keys = sorted(
        {
            group.identity.key
            for classification in classifications.values()
            if classification.item_class == "duplicate_items"
            and (group := classification.single) is not None
        }
    )
    plans: dict[str, MergePlan] = {}
    for key in keys:
        identity = resolver.identities.get(key)
        if identity is None:
            continue
        members = merge_members(key, facts, classifications, homes, resolver=resolver)
        plans[key] = plan_merge(identity, members, settings=settings)
    return plans


def merge_spelling_choices(
    result: AuditResult, *, resolver: IdentityResolver, settings: MergeSettings
) -> dict[str, Any]:
    """0.7.68 (read-only measurement): what each ``plex_artist_merge_multi_match_spelling``
    choice would merge, over the audit's duplicate groups.

    ``multi_match_groups``: groups without a canonical spelling two or more of whose items are
    agent-matched. Per choice: the merge counts, ``merged_by_rule`` (mergeable groups whose
    spelling the rule chose) and the review reasons. The other settings stay as given.
    """

    facts = {key: analysis.facts for key, analysis in result.analyses.items()}
    classifications = {key: analysis.classification for key, analysis in result.analyses.items()}
    multi = 0
    for key, plan in result.merges.items():
        identity = resolver.identities.get(key)
        if identity is None or canonical_of(identity) is not None:
            continue
        matched = sum(1 for member in plan.members if facts[member].agent_guid is not None)
        multi += matched >= 2
    choices: dict[str, Any] = {}
    for choice in MULTI_MATCH_SPELLINGS:
        plans = _merge_plans(
            facts,
            classifications,
            result.homes,
            resolver=resolver,
            settings=replace(settings, multi_match_spelling=choice),
        )
        counts = MergeCounts()
        for plan in plans.values():
            counts.add(plan)
        rule_sources = set(MULTI_MATCH_SOURCES.values())
        merged = [
            plan
            for plan in plans.values()
            if plan.mergeable and plan.canonical_source in rule_sources
        ]
        choices[choice] = {
            **counts.document(),
            "merged_by_rule": len(merged),
            "duplicates_merged_by_rule": sum(len(plan.duplicates) for plan in merged),
            "identity_ids": sorted(f"k:{plan.identity.key}" for plan in merged),
        }
    return {
        "setting": "plex_artist_merge_multi_match_spelling",
        "current": settings.multi_match_spelling,
        "multi_match_groups": multi,
        "choices": choices,
    }


__all__ = [
    "ArtistCatalog",
    "AuditResult",
    "CatalogReading",
    "IdentityResolver",
    "InventoryIndex",
    "InventoryTrack",
    "ItemAnalysis",
    "audit_catalog",
    "expected_album_artist",
    "item_facts",
    "merge_members",
    "merge_settings",
    "merge_spelling_choices",
    "read_artist_catalog",
    "read_inventory_index",
    "repair_settings",
    "title_identity",
    "track_facts",
]
