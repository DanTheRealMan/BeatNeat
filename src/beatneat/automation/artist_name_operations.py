"""Artist-name authority, audit and unification for every automation interface (0.7.46).

``library.artist_names.audit`` builds (and caches for ten minutes) the read-only model of
``application/artist_names``: every artist and album-artist spelling of the library, the Plex
artist items, MusicBrainz evidence and the authority's overrides; it returns one page of
identities (or every identity streamed to a JSON Lines report) with their canonical spelling, its
source and alternatives, every variant with its class, and the identity's Plex artist items.

``library.artist_names.unify.preview`` plans 1-256 files (by path, or by identity): it reads
each file's tags again, writes only the artist and album-artist values (every other managed value
is the file's own), renders the saved filename template as every write does, and binds all of it
into a confirmation id. ``.execute`` re-plans and refuses on any change, records one approved
``artist-names`` decision per file (the authority of the unchanged metadata transaction: journal,
verified backup, staged copy, promotion, verification, projection, Undo), writes the files in one
bulk transaction, records the canonical spellings it wrote in the authority, synchronizes Plex for
the changed files and merges the duplicate Plex artist items that are left empty or hold only
files of the canonical spelling into the canonical item (journaled, verified; distinct agent
matches are never merged). Every renamed path and every Plex rating-key change is in the result.

The batch's file moves pass one seam, ``AutomationService._artist_unify_move_scope``, which opens
the 0.7.45 Plex playlist carry (``operation_kind`` ``artist.unify``) for the files that move.

0.9.9: the lines of local playlists (M3U, M3U8) that name a moved song follow it, in the same
transaction (``application/run_playlists``). The preview reads the playlists the last playlist
check found and lists no folder; the confirmation binds their exact bytes and lines.

0.7.49: after its Plex sync (which merges the album containers it split itself) and the artist
merges, ``.execute`` checks the albums of the files it wrote (``plex_album_splits``): a folder
whose tracks of one album sit in two or more containers of one Plex artist is reported, and with
``merge_album_splits`` (default) merged when every container to merge is provably this
unification's own (created after it started, not an agent match, holding only its files) and the
v0.7.44 keep-separate rules agree; journaled and verified like every album merge.

0.7.69: the artist merges and the album split check read an artist's albums from the library
catalog (``PlexClient.list_albums_of_artist``). The artist's ``/children``, read before, leaves
out the albums Plex files as compilations or live albums, which made a duplicate item whose
albums were all compilations look like a shell with no album ("albums_unlisted").
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import time
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from threading import Lock
from typing import TYPE_CHECKING, Any, ClassVar, Final, cast
from uuid import uuid4

from sqlalchemy.orm import Session

from beatneat.application import gui_yield, move_warnings, run_capacity
from beatneat.application.album_name_parts import album_namer
from beatneat.application.artist_alphabet import (
    ALPHABET_CLASS,
    AlphabetChoice,
    AlphabetNames,
    add_restores,
    alphabet_names,
    alphabet_summary,
    describe_alphabet,
    evidence_keys,
    invalidate_alphabet_names,
    library_names_to_look_up,
    name_evidence,
    names_from,
    restore_plans,
)
from beatneat.application.artist_name_merges import (
    ALREADY_GONE,
    CHANGED,
    CHANGED_MESSAGE,
    KEPT_CHANGED,
    NO_KEPT_ARTIST,
    NOT_CONFIRMED,
    NOT_CONFIRMED_MESSAGE,
    UNREAD_MESSAGE,
    UNREADABLE,
    BoundMerge,
    BoundMerges,
    ConfirmedMerges,
    PlannedMerge,
    RememberedMerges,
    bind_merges,
    read_merge_now,
    refused_item,
)
from beatneat.application.artist_name_slice import ArtistNameSlice, NameIndex
from beatneat.application.artist_names import (
    AliasGraph,
    ArtistNameModel,
    IdentityAnalysis,
    LibrarySpellings,
    ResearchEvidence,
    VariantPlan,
    build_model,
    canonical_plex_item,
    count_library_songs,
    plan_file,
    plex_items_by_key,
    read_alias_graph,
    read_library_spellings,
    read_research_evidence,
)
from beatneat.application.batch_reads import ordered_reads
from beatneat.application.bulk_metadata_mutation import (
    BulkMetadataMutationError,
)
from beatneat.application.check_steps import CheckStep, CheckSteps, CheckStopped
from beatneat.application.home_overview import plural
from beatneat.application.library_boundaries import containing_mutation_root
from beatneat.application.media_server_settings import navidrome_reads_first
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
)
from beatneat.application.mutation_plan import keep_artist_list_version
from beatneat.application.over_long_paths import (
    KeptPathRefused,
    WriteTarget,
    free_fitting_target,
)
from beatneat.application.path_readiness import (
    filename_limits,
    settings_backup_root,
    settings_max_path,
)
from beatneat.application.playlists_left import (
    PLAYLISTS_LEFT,
    playlists_left_from,
    playlists_left_in,
    playlists_left_sentences,
)
from beatneat.application.plex_fields import recording
from beatneat.application.plex_integration import (
    PlexClient,
    PlexIntegrationError,
    PlexPathMapper,
    PlexTrack,
    normalize_plex_path,
)
from beatneat.application.run_playlists import (
    TOO_MANY_PLAYLIST_LINES,
    RunPlaylistPlan,
    RunPlaylists,
    plan_run_playlists,
)
from beatneat.application.taken_names import TakenNames
from beatneat.application.tool_run_activity import record_left_out
from beatneat.application.write_readiness import (
    planned_path_refusal,
    stored_integrity,
    write_refusal,
)
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.audio.media import inspect_media
from beatneat.automation.chunked_runs import chunk_fields, chunked_write
from beatneat.automation.isolated_writes import (
    CHUNK_SIZE,
    IsolatedMetadataWriter,
    RoundFailed,
    WriteOutcome,
    check_unread_moves,
    failure_reason,
    stop_document,
    unwritten,
)
from beatneat.automation.plex_album_split_repair import (
    SplitTrack,
    album_watermark,
)
from beatneat.automation.plex_album_split_repair import (
    summarize as summarize_album_consolidation,
)
from beatneat.config import UserSettings
from beatneat.db import artist_alphabet as saved_alphabet
from beatneat.db.activity_repository import ActivityRepository
from beatneat.db.artist_name_repository import (
    ArtistNameAuthorityStore,
    ArtistNameEventStore,
    AuthorityEntry,
    UnifyDecisionValues,
    record_unify_decision,
)
from beatneat.db.bulk_write_runs import BulkWriteRuns
from beatneat.db.inventory_path_history import paths_left_since
from beatneat.db.repositories import InventoryRepository, RootRepository, normalize_path
from beatneat.domain.artist_names import (
    VARIANT_CLASSES,
    ArtistField,
    PlexArtistItem,
    PreferredSpellings,
    artist_spelling_key,
    clean_spelling,
    identity_id,
    parse_identity_id,
    split_featured_credit,
)
from beatneat.domain.curation_rules import preferred_spellings
from beatneat.domain.genre_policy import genre_write_fields
from beatneat.domain.naming import NamingMetadata, check_kept_path
from beatneat.domain.near_names import NameWords, NearNames, TypedName, could_be
from beatneat.domain.playlist_files import playlist_path_key

from .plex_post_write import failure_document
from .serialization import jsonable

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

MAX_AUDIT_LIMIT: Final = 500
# So many artists that are right are listed by name when a person looks for one.
MAX_LOOKED_UP: Final = 200
MAX_UNIFY_FILES: Final = 256
# Files read for one plan by identity: refused or already canonical files do not count toward
# the 256, but the plan reads at most this many.
MAX_PLAN_ATTEMPTS: Final = 1_024
MAX_IDENTITIES: Final = 100
MAX_PLEX_MERGES: Final = 64
# Plex artists whose songs a preview reads at once.
PLEX_MERGE_READ_WORKERS: Final = 8
REPORT_CHUNK: Final = 256
_MODEL_CACHE_SECONDS: Final = 600.0
EXECUTABLE_CLASSES: Final = frozenset({"auto", "featured", "review"})
DEFAULT_UNIFY_CLASSES: Final = ("auto", "featured")
_PREVIEW_ACTION: Final = "library.artist_names.unify.preview"
# The Plex fields of the unification's own sync: the artist fields it writes (before 0.7.59, and
# with the setting artist_unify_plex_sync_all_fields off), or every field Plex sync knows. Plex
# re-adds a renamed file as a new item and re-groups album containers, so the files' Plex albums
# lose their date and keep stale artwork (measured read-only: almost every file of nine batches
# differed in date or artwork after the unification's own sync, and the ledger ran a second
# full plex.sync per batch).
_ARTIST_PLEX_FIELDS: Final = ("album", "album_artist", "artist")
_ALL_PLEX_FIELDS: Final = ("album", "album_artist", "artist", "artwork", "date", "title")


def _plex_sync_fields(settings: UserSettings) -> list[str]:
    """The Plex fields the unification's sync changes under these settings (0.7.59)."""

    return list(
        _ALL_PLEX_FIELDS if settings.artist_unify_plex_sync_all_fields else _ARTIST_PLEX_FIELDS
    )


ORDER_NOTE: Final = (
    "Run artist-name unification before duplicate-album consolidation "
    "(plex.album_duplicates.*): once the album artists agree, Plex files the albums of "
    "'Eagles' and 'The Eagles' under one artist, and the duplicate-album audit groups them."
)
# 0.9.9: Artist names updates the local playlists (M3U, M3U8) of the songs it moves. It finds
# them through the last playlist check and lists no folder; these say when that isn't possible.
_FOLDER_NAME_SETTINGS: Final = "Settings > Tags and names > File and folder names"
PLAYLISTS_NOT_CHECKED: Final = (
    "Local playlists haven't been checked yet, so this change can't update the lines that name "
    "the songs it moves. Use Check for new playlists now in "
    f"{_FOLDER_NAME_SETTINGS}, then preview again."
)
PLAYLISTS_BUSY: Final = (
    "A playlist check is running, so this change can't update the lines of local playlists that "
    "name the songs it moves. Preview again when the check is done."
)
PLAYLISTS_INDEX_OFF: Final = (
    "Use the playlist index is off, so this change can't update the lines of local playlists "
    f"that name the songs it moves. Turn it on in {_FOLDER_NAME_SETTINGS}, use Check for new "
    "playlists now there, then preview again."
)
PLAYLISTS_SETTING_OFF: Final = (
    "Update playlist files when BeatNeat moves or removes files is off, so their lines will "
    "stop working."
)
_PLAYLIST_STATES: Final[dict[str, str]] = {
    "index_off": PLAYLISTS_INDEX_OFF,
    "not_checked": PLAYLISTS_NOT_CHECKED,
    "busy": PLAYLISTS_BUSY,
}
# A confirmed change waits this long for a running playlist check (it steps aside); the preview
# never waits.
PLAYLIST_WAIT_SECONDS: Final = 30.0
# The most playlist lines a preview lists (each playlist's ``line_count`` counts them all).
MAX_LISTED_PLAYLIST_LINES: Final = 2_000

UNDO_NOTE: Final = (
    "Undo artist-name unification restores every file of a unification from its verified "
    "backups, puts back the playlist lines it changed and synchronizes Plex again. "
    "A Plex artist merge has no automatic Undo: Split "
    "Apart for artists in Plex Web creates new items rather than restoring the merged one. "
    "The Plex artist journal keeps each merged item's Plex IDs, title, albums and tracks, so "
    "a merge can be checked or split by hand."
)
PLEX_EFFECTS: Final[dict[str, str]] = {
    "tracks": (
        "Tracks keep their Plex items (rating keys), so play counts, ratings, history and "
        "playlist entries stay; the tool verifies the rating keys after each artist merge."
    ),
    "artists": (
        "A merged duplicate artist item is removed; its artist-level edits (poster, bio, "
        "genres) are not carried over. Distinct agent matches are never merged."
    ),
    "albums": (
        "Albums of a merged artist move under the canonical artist. Check for duplicate "
        "albums if that artist already had an album of the same name."
    ),
}

# (database, settings digest) -> (expiry, model, sources)
_MODEL_CACHE: dict[tuple[str, str], tuple[float, ArtistNameModel, dict[str, Any]]] = {}
# 0.9.11: the model of the artists that a check asked about by name.
_SLICE_CACHE: dict[tuple[str, str], tuple[float, ArtistNameSlice]] = {}
_MODEL_LOCK = Lock()
# 0.9.9: the exact Plex merges of the last previews, for the write that follows.
_CONFIRMED_MERGES = RememberedMerges()


def invalidate_artist_name_model_cache() -> None:
    with _MODEL_LOCK:
        _MODEL_CACHE.clear()
        _SLICE_CACHE.clear()


@dataclass(slots=True)
class MoveRecorder:
    """What the batch's file moves report through the move seam (source, target).

    ``playlist_carry`` is the 0.7.45 Plex playlist scope the seam opened (``artist.unify``):
    every reported move is forwarded to its ``moved`` so the file's recorded playlist entries
    follow it to the renamed file.
    """

    sources: tuple[Path, ...]
    moving: bool
    moves: list[tuple[Path, Path | None]]
    playlist_carry: Any = None

    def moved(self, source: Path, target: Path | None) -> None:
        self.moves.append((source, target))
        if self.playlist_carry is not None:
            self.playlist_carry.moved(source, target)

    def playlist_summary(self) -> dict[str, Any] | None:
        """The playlist carry's summary once the scope closed (None: nothing recorded)."""

        if self.playlist_carry is None:
            return None
        return cast(dict[str, Any] | None, self.playlist_carry.summary())


@dataclass(frozen=True, slots=True)
class FilePlan:
    """One file of a unification: what it holds now and what it is written as."""

    record_id: int
    path: Path
    size_bytes: int
    modified_time_ns: int
    library_root: Path
    values: ManagedID3Values
    current_artist: str | None
    current_album_artist: str | None
    plans: dict[ArtistField, VariantPlan]
    target_relative: PureWindowsPath
    # 0.8.67: the standard place a file waits for until Navidrome has read its new tags.
    place_after_navidrome: Path | None = None
    # 0.9.9: a file that keeps its name, because this many local playlists name it: more than one
    # change can keep right.
    name_kept_for_playlists: int | None = None

    @property
    def target_path(self) -> Path:
        return self.library_root.joinpath(*self.target_relative.parts)

    @property
    def renamed(self) -> bool:
        return str(self.target_path) != str(self.path)

    def authority(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "size_bytes": self.size_bytes,
            "modified_time_ns": self.modified_time_ns,
            "artist": [self.current_artist, self.values.artist],
            "album_artist": [self.current_album_artist, self.values.album_artist],
            **({"keep_artist_list_version": True} if self.values.keep_artist_list_version else {}),
            "target": str(self.target_path),
        }

    def document(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "target_path": str(self.target_path),
            "place_after_navidrome": (
                None if self.place_after_navidrome is None else str(self.place_after_navidrome)
            ),
            "name_kept_for_playlists": self.name_kept_for_playlists,
            "path_change": (
                "none"
                if not self.renamed
                else "rename"
                if self.target_path.parent == self.path.parent
                else "move"
            ),
            "artist": {"current": self.current_artist, "written": self.values.artist},
            "album_artist": {
                "current": self.current_album_artist,
                "written": self.values.album_artist,
            },
            "album": self.values.album,
            "changes": [
                {
                    "field": field_name,
                    "from": plan.value,
                    "to": plan.target,
                    "class": plan.variant_class,
                    "kinds": list(plan.kinds),
                    "identity_id": identity_id(plan.identity_key),
                }
                for field_name, plan in sorted(self.plans.items())
            ],
        }


# 0.7.48 isolation, shared since 0.7.50 (``automation/isolated_writes``).
_RoundFailed = RoundFailed
_WriteOutcome = WriteOutcome
_failure_reason = failure_reason
_stop_document = stop_document
_unwritten = unwritten


# 0.8.34 (part SB): the audit was stopped (its caller's ``is_cancelled``); nothing was cached or
# written. 0.9.10: any check that builds the model stops this way.
ArtistNameAuditStopped = CheckStopped

# 0.9.10: the reads behind the model, by their share of a first check's time on a large library
# (0.9.11: research is read side by side, so the names in the files take as long on a cold start).
MODEL_STEPS: Final = (
    CheckStep("library", 8, "Reading the artist names in your files"),
    CheckStep("plex", 2, "Reading Plex's artists"),
    CheckStep("musicbrainz", 16, "Reading which artist research found for each file"),
    CheckStep("model", 12, "Comparing the spellings"),
)


@dataclass(frozen=True, slots=True)
class _NameChoices:
    """What decides an artist's spelling beside the files, Plex and MusicBrainz."""

    authority: dict[str, AuthorityEntry]
    converted: Mapping[str, saved_alphabet.ConvertedName]
    # The names in your alphabet (None: the setting is off).
    names: AlphabetNames | None


def _require_plex(settings: UserSettings, source: Mapping[str, Any], *, required: bool) -> None:
    if required and settings.plex_enabled and source["status"] != "read":
        raise ValueError(
            "Plex could not be read; a unification needs Plex's artist names. "
            + str(source.get("message") or "")
        )


def _built_model(
    settings: UserSettings,
    choices: _NameChoices,
    *,
    library: LibrarySpellings,
    plex_items: Sequence[PlexArtistItem],
    research: ResearchEvidence,
    aliases: AliasGraph,
    model_items: Callable[[Iterable[str]], Sequence[PlexArtistItem]] | None = None,
    steps: CheckSteps | None = None,
) -> tuple[ArtistNameModel, AlphabetNames | None]:
    """The model from what was read. ``model_items`` (a slice): only these of the Plex items can
    matter, with the ones of the artists it is given."""

    authority, converted, names = choices.authority, choices.converted, choices.names
    preferred = preferred_spellings_of(settings)
    # 0.9.8: the names in your alphabet, below the band's list: the library names research
    # ties to a looked-up artist join the saved ones, and only the pairs the library's own
    # evidence allows stand (research, confirmed conversions, Plex's agent matches).
    live: dict[str, str] = {}
    evidence = None
    if names is not None:
        values = [*library.counts["artist"], *library.counts["album_artist"]]
        live = library_names_to_look_up(
            values, research.by_value, aliases.unique_artist, names.choice
        )
        evidence = name_evidence(
            library,
            research,
            converted=converted,
            plex_items=plex_items,
            keys=evidence_keys(values, names.choice, names.artists),
        )
        names = names_from(names.choice, names.artists, {**names.library_names, **live}, evidence)
        # The model groups validated pairs before applying a personal spelling
        # with with_picks. Dropping the pair here makes that choice irreversible.
        preferred = names.preferred(preferred)
    model = build_model(
        library=library,
        plex_items=plex_items if model_items is None else model_items(preferred.alphabet),
        research=research,
        aliases=aliases,
        authority=authority,
        preference=settings.artist_name_canonical_source,
        featured_policy=settings.featured_artist_policy,
        join_style=settings.featured_artist_join_style,
        # 0.7.90 (ruling af): "98°", not "98 Degrees".
        preferred=preferred,
        blocked_pairs=frozenset(
            frozenset((preferred.key(pair.original), preferred.key(pair.name)))
            for pair in (names.pairs.blocked.values() if names else ())
        ),
        steps=steps,
    )
    if names is not None:
        describe_alphabet(model, names, live, evidence)
    elif converted:
        # 0.9.8, the setting off: exactly the files a confirmed conversion wrote, still
        # holding the written name, are offered their original name back.
        add_restores(model, restore_plans(library, converted, research))
    return model, names


class ArtistNameOperations:
    """Audit, overrides, unification (preview, execute, Undo) and journal of artist names."""

    verify_delays_seconds: ClassVar[tuple[float, ...]] = (0.0, 0.5, 1.0, 2.0, 4.0, 8.0)

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    # -- the model ----------------------------------------------------------------------------

    def _settings(self) -> UserSettings:
        return self._service._settings()

    def _authority(self) -> ArtistNameAuthorityStore:
        return ArtistNameAuthorityStore(self._service.session_factory)

    def _events(self) -> ArtistNameEventStore:
        return ArtistNameEventStore(self._service.session_factory)

    def _plex(self) -> tuple[UserSettings, PlexClient, PlexPathMapper] | None:
        settings = self._settings()
        if not settings.plex_enabled:
            return None
        return self._service._configured_plex()

    def _cache_key(self, settings: UserSettings) -> tuple[str, str]:
        entries = self._authority().entries()
        digest = _digest(
            {
                "preference": settings.artist_name_canonical_source,
                "intake_folders": settings.intake_folders,
                "featured": [settings.featured_artist_policy, settings.featured_artist_join_style],
                "plex": [
                    settings.plex_enabled,
                    settings.plex_server_url,
                    settings.plex_library_key,
                ],
                "authority": [
                    [entry.spelling_key, entry.canonical_name, entry.source] for entry in entries
                ],
                # 0.7.90 (ruling af): the band's preferred spellings.
                "preferred": preferred_spellings_of(settings).digest(),
                # 0.9.8: the names in your alphabet (saved MusicBrainz answers), and while the
                # setting is off what puts converted names back.
                "alphabet": _alphabet_digest(
                    alphabet_names(self._service.session_factory, settings)
                ),
                "alphabet_saved": self._saved_alphabet_mark(settings),
            }
        )
        return os.path.normcase(str(self._service.paths.database_path)), digest

    def _saved_alphabet_mark(self, settings: UserSettings) -> object:
        if settings.artist_names_alphabet:
            return None
        with self._service.session_factory() as session:
            return saved_alphabet.watermark(session)

    def _record_conversions(self, planned: dict[str, Any], written: dict[str, Any]) -> None:
        """0.9.8: the files written in your alphabet are recorded as that artist (proof without
        research, and the only files that go back when the setting is off). A record whose file
        no longer holds the written name proves and restores nothing. Local data; no tag."""

        done = {normalize_path(str(item.get("target"))) for item in written.get("files", [])}
        converted: dict[str, saved_alphabet.ConvertedName] = {}
        decisions = {decision["key"]: decision for decision in planned["decisions"]}
        for plan in cast(list[FilePlan], planned["files"]):
            if normalize_path(plan.target_path) not in done:
                continue
            for variant in plan.plans.values():
                decision = decisions.get(variant.identity_key)
                if decision is None or not variant.target:
                    continue
                if decision["source"] == "alphabet" and decision.get("alphabet_artist_id"):
                    key = artist_spelling_key(variant.target)
                    known = converted.get(key) or saved_alphabet.ConvertedName(
                        str(decision["alphabet_artist_id"]),
                        decision.get("alternatives", {}).get("original"),
                    )
                    converted[key] = known._replace(
                        paths=known.paths | {normalize_path(plan.target_path)},
                        records=known.records | {plan.record_id},
                    )
        if not converted:
            return
        with self._service.session_factory.begin() as session:
            saved_alphabet.record_converted(session, converted)
        invalidate_alphabet_names()

    def model(
        self,
        *,
        refresh: bool = False,
        require_plex: bool = False,
        is_cancelled: Callable[[], bool] | None = None,
        steps: CheckSteps | None = None,
    ) -> tuple[ArtistNameModel, dict[str, Any], bool]:
        """The cached model (ten minutes) or a fresh one; (model, sources, cached).

        0.9.10: ``steps`` (that hold :data:`MODEL_STEPS`) report each read and see Cancel within
        it; a cancelled read raises ``ArtistNameAuditStopped`` and keeps nothing."""

        settings = self._settings()
        key = self._cache_key(settings)
        now = time.monotonic()
        if not refresh:
            with _MODEL_LOCK:
                cached = _MODEL_CACHE.get(key)
            if cached is not None and cached[0] > now:
                if require_plex and settings.plex_enabled and cached[2]["plex"]["status"] != "read":
                    raise ValueError(
                        "Plex could not be read; a unification needs Plex's artist names. "
                        + str(cached[2]["plex"].get("message") or "")
                    )
                return cached[1], cached[2], True
        timings: dict[str, float] = {}
        started = time.monotonic()
        if steps is None:
            steps = CheckSteps(MODEL_STEPS, is_cancelled=is_cancelled)
        steps.begin("library")
        library = read_library_spellings(
            self._service.session_factory, intake_folders=settings.intake_folders, steps=steps
        )
        timings["library_seconds"] = round(time.monotonic() - started, 3)
        steps.begin("plex")
        started = time.monotonic()
        plex_items, plex_source = self.plex_artists(steps.is_cancelled)
        timings["plex_seconds"] = round(time.monotonic() - started, 3)
        _require_plex(settings, plex_source, required=require_plex)
        steps.begin("musicbrainz")
        started = time.monotonic()
        research = read_research_evidence(self._service.session_factory, library.rows, steps=steps)
        aliases = read_alias_graph(self._service.session_factory, steps=steps)
        timings["musicbrainz_seconds"] = round(time.monotonic() - started, 3)
        steps.begin("model")
        choices = self._choices(settings)
        model, names = _built_model(
            settings,
            choices,
            library=library,
            plex_items=plex_items,
            research=research,
            aliases=aliases,
            steps=steps,
        )
        authority = choices.authority
        timings.update(model.performance)
        sources = {
            "library_rows": len(library.rows),
            "manual_lane_rows_excluded": library.manual_lane_rows,
            "multi_valued_values_skipped": library.multi_valued,
            # 0.9.9: what the check did not compare, in files.
            "files_unread": library.unread,
            **library.left_out.document(),
            "files_with_several_artists": library.multi_valued_files,
            "distinct_spellings": {
                field_name: len(counter) for field_name, counter in library.counts.items()
            },
            "plex": plex_source,
            "musicbrainz": {
                "rows_with_research": research.rows_with_research,
                "research_rows_read": research.rows_read,
                "alias_graph_names": len(aliases.ids_by_alias),
            },
            "authority_entries": len(authority),
            "overrides": sum(entry.is_override for entry in authority.values()),
            "settings": {
                "artist_name_canonical_source": settings.artist_name_canonical_source,
                "featured_artist_policy": settings.featured_artist_policy,
                "featured_artist_join_style": settings.featured_artist_join_style,
                "artist_name_preferred_spellings": settings.artist_name_preferred_spellings,
                "artist_names_alphabet": settings.artist_names_alphabet,
            },
            "alphabet": None if names is None else alphabet_summary(model, names),
            "timings": timings,
        }
        steps.stop_if_cancelled()
        with _MODEL_LOCK:
            _MODEL_CACHE.clear()
            _MODEL_CACHE[key] = (time.monotonic() + _MODEL_CACHE_SECONDS, model, sources)
        return model, sources, False

    def plex_artists(
        self, is_cancelled: Callable[[], bool] | None = None
    ) -> tuple[list[PlexArtistItem], dict[str, Any]]:
        """Every Plex artist item, and whether Plex could be read."""

        try:
            configured = self._plex()
        except ValueError as exc:
            return [], {"status": "error", "message": str(exc)}
        if configured is None:
            return [], {"status": "not_configured"}
        plex_settings, client, _mapper = configured
        try:
            artists = client.list_artists(
                str(plex_settings.plex_library_key), is_cancelled=is_cancelled
            )
        except (PlexIntegrationError, ValueError) as exc:
            return [], {"status": "error", "message": str(exc) or type(exc).__name__}
        items = [
            PlexArtistItem(
                rating_key=artist.rating_key,
                title=artist.title or "",
                guid=artist.guid,
                album_count=artist.album_count,
            )
            for artist in artists
            if artist.title
        ]
        return items, {
            "status": "read",
            "artists": len(items),
            "agent_matched": sum(item.agent_guid is not None for item in items),
        }

    def _choices(self, settings: UserSettings) -> _NameChoices:
        """What decides the spellings beside the files, Plex and MusicBrainz, read once."""

        with self._service.session_factory() as session:
            converted = saved_alphabet.read_converted(session)
        return _NameChoices(
            authority={entry.spelling_key: entry for entry in self._authority().entries()},
            converted=converted,
            names=alphabet_names(self._service.session_factory, settings),
        )

    def cached_model(self) -> tuple[ArtistNameModel, dict[str, Any]] | None:
        """The model of the whole library, if a check of the last ten minutes left one."""

        with _MODEL_LOCK:
            cached = _MODEL_CACHE.get(self._cache_key(self._settings()))
        if cached is None or cached[0] <= time.monotonic():
            return None
        return cached[1], cached[2]

    def forget_slice(self) -> None:
        with _MODEL_LOCK:
            _SLICE_CACHE.clear()

    def model_slice(
        self, *, refresh: bool = False, is_cancelled: Callable[[], bool] | None = None
    ) -> ArtistNameSlice:
        """0.9.11: the model for a question about a few artists (``artist_name_slice``), from the
        same reads and rules as :meth:`model`. Plex has to answer. It is kept ten minutes, and
        what a question adds to it is there for the next."""

        settings = self._settings()
        key = self._cache_key(settings)
        if not refresh:
            with _MODEL_LOCK:
                kept = _SLICE_CACHE.get(key)
            if kept is not None and kept[0] > time.monotonic():
                return kept[1]
        plex_items, plex_source = self.plex_artists(is_cancelled)
        if is_cancelled is not None and is_cancelled():
            raise CheckStopped
        _require_plex(settings, plex_source, required=True)
        choices = self._choices(settings)
        names = choices.names

        def always(index: NameIndex) -> set[str]:
            # The names in your alphabet are decided together: every name outside it, and every
            # name of the artists that were looked up.
            if names is None:
                return set()
            outside = {
                key
                for value, keys in index.keys.items()
                if not names.choice.readable(value)
                for key in keys
            }
            return outside | evidence_keys((), names.choice, names.artists)

        def build(
            library: LibrarySpellings,
            research: ResearchEvidence,
            aliases: AliasGraph,
            part: ArtistNameSlice,
        ) -> ArtistNameModel:
            return _built_model(
                settings,
                choices,
                library=library,
                plex_items=plex_items,
                research=research,
                aliases=aliases,
                model_items=part.model_items,
            )[0]

        found = ArtistNameSlice(
            self._service.session_factory,
            plex_items=plex_items,
            build=build,
            intake_folders=settings.intake_folders,
            always=always,
            converted=[
                (written, artist_spelling_key(name.original))
                for written, name in choices.converted.items()
                if name.original
            ],
            every_file=names is not None or bool(choices.converted),
        )
        with _MODEL_LOCK:
            _SLICE_CACHE.clear()
            _SLICE_CACHE[key] = (time.monotonic() + _MODEL_CACHE_SECONDS, found)
        return found

    # -- audit ----------------------------------------------------------------------------------

    def audit(
        self,
        *,
        classes: Sequence[str] | None = None,
        query: str | None = None,
        identity_ids: Sequence[str] | None = None,
        limit: int = 100,
        offset: int = 0,
        report: bool = False,
        refresh: bool = False,
        progress: Callable[[int, int | None, str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        whole: bool = False,
    ) -> dict[str, Any]:
        """Read-only: one page of identities (or every identity streamed to a report).

        0.9.9, ``whole`` (the desktop's check, not an argument of the operation): every selected
        identity in one answer, each with ``files_by_spelling``."""

        # 0.9.8: "alphabet" lists the artists written in another alphabet than yours.
        selected_classes = _classes(classes, allowed={*VARIANT_CLASSES, ALPHABET_CLASS})
        if not 1 <= limit <= MAX_AUDIT_LIMIT or offset < 0:
            raise ValueError(f"Artist-name audit pages hold 1-{MAX_AUDIT_LIMIT} identities.")
        keys = _identity_keys(identity_ids)
        needle = " ".join((query or "").split()).casefold() or None
        typed = TypedName.of(needle) if needle is not None else None
        if needle is not None and len(needle) > 200:
            raise ValueError("query holds at most 200 characters.")
        started = time.monotonic()
        steps = CheckSteps(
            MODEL_STEPS,
            report=progress,
            is_cancelled=is_cancelled,
            songs=0 if progress is None else count_library_songs(self._service.session_factory),
            keys_only=whole,
        )
        model, sources, cached = self.model(refresh=refresh, steps=steps)
        keys = _now(model, keys)
        # 0.8.35 (part QB): one pause point per identity (gui_yield, as the model build).
        selected = [
            identity
            for identity in sorted(model.identities.values(), key=lambda item: item.key)
            if _pause_then(_selected(identity, classes=selected_classes, keys=keys, typed=typed))
        ]
        page = selected if whole else selected[offset : offset + limit]
        report_document = (
            self._write_report(selected, model, sources, selected_classes, needle)
            if report
            else None
        )
        items = [identity.document() for identity in (selected[:limit] if report else page)]
        if whole:
            for identity, item in zip(page, items, strict=True):
                gui_yield.pause_for_gui()
                names = {str(spelling["value"]) for spelling in item["spellings"]}
                names.update(v.value for v in identity.variants if v.variant_class == "review")
                names.update(str(name) for name in item["alternatives"].values() if name)
                if identity.listed:
                    names.add(identity.listed)
                if item["canonical"]:
                    names.add(str(item["canonical"]))
                item["files_by_spelling"] = model.files_by_spelling(identity, ("", *sorted(names)))
        next_offset = len(selected) if whole else offset + len(page)
        return {
            "summary": model.summary(),
            "filter": {
                "classes": sorted(selected_classes) if selected_classes else None,
                "query": needle,
                "identity_ids": None if keys is None else [identity_id(key) for key in keys],
            },
            "filtered_summary": model.summary(selected),
            "items": items,
            "count": len(items),
            "total": len(selected),
            "offset": 0 if report else offset,
            "limit": limit,
            "next_offset": None if report or next_offset >= len(selected) else next_offset,
            "report": report_document,
            "sources": sources,
            "performance": {
                "model_cached": cached,
                "elapsed_seconds": round(time.monotonic() - started, 3),
                **sources["timings"],
            },
            "classes_explained": {
                "auto": "Look-alikes, case, typography, 'The', '&'/'and', spacing: no research.",
                "featured": (
                    "A featured or guest credit: album artist -> the primary act; track artist "
                    "per the featured-artist setting."
                ),
                "review": (
                    "An alias, a typo, diacritics or an accompaniment credit: proof is listed; "
                    "unified only when named by identity with the review class."
                ),
                "needs_decision": "Choose the canonical spelling (an override).",
                "keep_separate": "Distinct artists (MusicBrainz or Plex); never unified.",
                ALPHABET_CLASS: (
                    "A filter, not a class: artists written in an alphabet you don't read, with "
                    "their name in your alphabet or why they keep their own."
                ),
            },
            "alphabet": sources.get("alphabet"),
            "order_note": ORDER_NOTE,
            "undo": {"available": True, "note": UNDO_NOTE},
            "read_only": True,
            "next_action": _PREVIEW_ACTION
            if any(
                identity.tag_values_to_change()
                for identity in (selected[:limit] if report else page)
            )
            else None,
        }

    def looked_up(
        self,
        text: str,
        *,
        listed: Collection[str] = (),
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """0.9.10: what a typed text finds beside the artists that :meth:`audit` ``listed`` (their
        IDs): those whose files all have one spelling (``right``), those left out because of the
        kind that was looked for (``other``), and, when the library has none by it, the names that
        look most like it (``near``). At most ``MAX_LOOKED_UP`` of each.

        For the check that was just made: it reads nothing a second time."""

        model, _sources, _cached = self.model(is_cancelled=is_cancelled)
        typed = TypedName.of(text)
        found: dict[bool, list[dict[str, Any]]] = {False: [], True: []}
        known, names = bool(listed), []
        for identity in sorted(model.identities.values(), key=lambda item: item.key):
            gui_yield.pause_for_gui()
            if not identity.distinct_files:
                continue  # Plex or a saved choice names it, no file does
            names.append(identity.display_name)
            if not _named_so(identity, typed):
                continue
            known = True
            kind = found[identity.reportable]
            if identity.identity_id not in listed and len(kind) < MAX_LOOKED_UP:
                kind.append(
                    {
                        "identity_id": identity.identity_id,
                        "name": identity.display_name,
                        "files": identity.distinct_files,
                    }
                )
        near = () if known else NearNames(names).of(text)
        return {"right": found[False], "other": found[True], "near": near}

    def _write_report(
        self,
        selected: Sequence[IdentityAnalysis],
        model: ArtistNameModel,
        sources: dict[str, Any],
        classes: set[str] | None,
        needle: str | None,
    ) -> dict[str, Any]:
        """Stream every selected identity to ``<data>/reports/artist-names-*.jsonl``."""

        directory = self._service.paths.data_dir / "reports"
        directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        path = directory / f"artist-names-{stamp}-{uuid4().hex[:8]}.jsonl"
        written = 0
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            header = {
                "kind": "header",
                "filter": {"classes": sorted(classes) if classes else None, "query": needle},
                "sources": sources,
            }
            stream.write(json.dumps(header, ensure_ascii=False, default=str) + "\n")
            for identity in selected:
                gui_yield.pause_for_gui()
                stream.write(
                    json.dumps(
                        {"kind": "identity", **identity.document()},
                        ensure_ascii=False,
                        default=str,
                    )
                    + "\n"
                )
                written += 1
            summary = model.summary(selected)
            stream.write(
                json.dumps(
                    {"kind": "summary", "identities_written": written, "summary": summary},
                    ensure_ascii=False,
                    default=str,
                )
                + "\n"
            )
        return {"path": str(path), "format": "jsonl", "identities_written": written}

    # -- overrides and the authority ------------------------------------------------------------

    def overrides(self) -> dict[str, Any]:
        entries = self._authority().entries(overrides_only=True)
        return {"items": [entry.document() for entry in entries], "count": len(entries)}

    def authority(self, *, limit: int = 1_000, offset: int = 0) -> dict[str, Any]:
        if not 1 <= limit <= 10_000 or offset < 0:
            raise ValueError("Authority pages hold 1-10000 entries.")
        entries = self._authority().entries()
        page = entries[offset : offset + limit]
        sources = Counter(entry.source for entry in entries)
        return {
            "items": [entry.document() for entry in page],
            "count": len(page),
            "total": len(entries),
            "offset": offset,
            "limit": limit,
            "source_counts": dict(sorted(sources.items())),
            "next_offset": offset + len(page) if offset + len(page) < len(entries) else None,
        }

    def set_override(
        self,
        canonical: str,
        *,
        identity: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        """Make ``canonical`` the identity's spelling (its spelling key must be the identity's).

        0.9.10: or another name of the same artist in the preferred spellings: your pick comes
        before the pair. It is kept under its own identity, which is the answer's ``identity_id``,
        and takes the place of the artist's earlier pick."""

        name = clean_spelling(canonical)
        if not name or len(name) > 500:
            raise ValueError("The canonical spelling holds 1-500 characters.")
        key = artist_spelling_key(name)
        named = parse_identity_id(identity) if identity else key
        names = self._names_of(named)
        if identity and (key not in names or name != _repair(name)):
            # Only exact alternatives still offered for this artist count. A reviewed
            # alias belongs to this row, never to another artist's automatic spelling.
            model, _, _ = self.model(refresh=True, require_plex=True)
            artist = model.identities.get(named)
            if artist and any(
                v.variant_class == "review" and v.value == name for v in artist.variants
            ):
                key = named
            elif name != _repair(name) and (not artist or name not in artist.spellings):
                raise ValueError("A stand-in character must match a listed spelling.")
        if key != named and key not in names:
            raise ValueError(
                "An override chooses a spelling of the same identity (look-alikes, case, "
                "typography, 'The', '&'/'and', spacing) or another name of the same artist in "
                "your preferred spellings; an alias is unified from the review list instead."
            )
        if not identity and name != _repair(name):
            raise ValueError("A look-alike stand-in is never canonical; use the real character.")
        previous, current = self._authority().set_override(key, name, note=note)
        others = [name for name in names if name != key] if key != named else []
        replaced = [entry for name in others if (entry := self._authority().remove_override(name))]
        operation_id = uuid4().hex
        self._events().append(
            operation_id=operation_id,
            operation_kind="override",
            event_type="SET",
            subject=key,
            message=f"Canonical spelling of {key} set to {name!r}.",
            details={
                "identity_id": identity_id(key),
                "canonical": name,
                "previous": None if previous is None else previous.document(),
                **({"replaced": [entry.document() for entry in replaced]} if replaced else {}),
                "note": current.note,
            },
        )
        invalidate_artist_name_model_cache()
        return {
            "identity_id": identity_id(key),
            "override": current.document(),
            "previous": None if previous is None else previous.document(),
            "operation_id": operation_id,
            "media_files_changed": False,
            "next_action": _PREVIEW_ACTION,
        }

    def _names_of(self, key: str) -> tuple[str, ...]:
        """The identity ``key`` and the others your preferred spellings name as that artist, in
        the order in which their picks count."""

        settings = self._settings()
        listed = PreferredSpellings.of(
            preferred_spellings(settings.artist_name_preferred_spellings)
        )
        names = alphabet_names(self._service.session_factory, settings)
        if names and key in names.preferred(listed).alphabet:
            # Revalidate both spellings against the current files and Plex before accepting
            # a choice across alphabets. A cached provider answer alone is insufficient.
            model, _, _ = self.model(refresh=True, require_plex=True)
            listed = model.preferred
        return tuple(dict.fromkeys((key, *listed.one_artist.get(key, ()))))

    def remove_override(self, identity: str) -> dict[str, Any]:
        """Take your pick back. 0.9.10: also when the artist has it under its other name in the
        preferred spellings (the answer's ``identity_id``); they decide again then."""

        store = self._authority()
        names = self._names_of(parse_identity_id(identity))
        removed = next((entry for name in names if (entry := store.remove_override(name))), None)
        if removed is None:
            raise ValueError(f"No override is set for {identity}.")
        key = removed.spelling_key
        operation_id = uuid4().hex
        self._events().append(
            operation_id=operation_id,
            operation_kind="override",
            event_type="REMOVED",
            subject=key,
            message=f"Override of {key} ({removed.canonical_name!r}) removed.",
            details={"identity_id": identity_id(key), "removed": removed.document()},
        )
        invalidate_artist_name_model_cache()
        return {
            "identity_id": identity_id(key),
            "removed": removed.document(),
            "operation_id": operation_id,
            "media_files_changed": False,
        }

    # -- unify: plan ----------------------------------------------------------------------------

    def _select_files(
        self,
        model: ArtistNameModel,
        *,
        paths: Sequence[Path] | None,
        keys: list[str] | None,
        classes: set[str],
    ) -> tuple[list[tuple[int, Path]], int, list[dict[str, Any]]]:
        """(record id, path) of the selected files, how many more wait, and refusals."""

        refused: list[dict[str, Any]] = []
        if paths is not None:
            wanted = {normalize_path(path.expanduser().absolute()): path for path in paths}
            with self._service.session_factory() as session:
                repository = InventoryRepository(session)
                selected: list[tuple[int, Path]] = []
                for normalized, path in wanted.items():
                    record = repository.get_by_path(path.expanduser().absolute())
                    if record is None or record.status in {"unavailable", "error"}:
                        refused.append(
                            {
                                "path": str(path),
                                "reason": "not_in_inventory",
                                "message": "The file is not a current inventory file.",
                            }
                        )
                        continue
                    del normalized
                    selected.append((int(record.id), Path(str(record.path))))
            return selected, 0, refused
        if keys is None:
            raise AssertionError("files are selected by paths or by keys")
        values: set[tuple[ArtistField, str]] = set()
        # 0.9.8: an original name going back is planned for the converted files only, never
        # for the other files of the written name.
        restore_variants = {
            (plan.identity_key, plan.field, plan.value)
            for fields in model.restore.values()
            for plan in fields.values()
        }
        for key in keys:
            identity = model.identities.get(key)
            if identity is None:
                refused.append(
                    {
                        "identity_id": identity_id(key),
                        "reason": "unknown_identity",
                        "message": "The library has no artist spelling of this identity.",
                    }
                )
                continue
            if identity.decision.status != "ok":
                refused.append(
                    {
                        "identity_id": identity_id(key),
                        "reason": identity.decision.status,
                        "message": "; ".join(identity.decision.reasons) or identity.decision.status,
                    }
                )
            for variant in identity.variants:
                if (
                    variant.changes
                    and variant.variant_class in classes
                    and (key, variant.field, variant.value) not in restore_variants
                ):
                    values.add((variant.field, variant.value))
        indices: set[int] = set()
        for value in sorted(values):
            indices.update(model.library.rows_by_value.get(value, []))
        restoring = {
            record_id
            for record_id, fields in model.restore.items()
            if any(
                plan.identity_key in keys and plan.variant_class in classes
                for plan in fields.values()
            )
        }
        if restoring:
            indices.update(
                index for index, row in enumerate(model.library.rows) if row.record_id in restoring
            )
        rows = sorted(
            (model.library.rows[index] for index in indices),
            key=lambda row: (row.path.casefold(), row.record_id),
        )
        # Every candidate file in path order; the plan takes up to 256 that can be written
        # (reading at most MAX_PLAN_ATTEMPTS), so refused files never stall the next batch.
        chosen = [(row.record_id, Path(row.path)) for row in rows]
        return chosen, 0, refused

    def _plan(
        self,
        *,
        paths: Sequence[Path] | None,
        identity_ids: Sequence[str] | None,
        classes: Sequence[str] | None,
        refresh: bool = False,
        playlist_wait_seconds: float = 0.0,
    ) -> dict[str, Any]:
        if (paths is None) == (identity_ids is None):
            raise ValueError("Choose either files or recording identities.")
        if paths is not None and not 1 <= len(paths) <= MAX_UNIFY_FILES:
            raise ValueError(f"A unification names 1-{MAX_UNIFY_FILES} files.")
        keys = None if identity_ids is None else _identity_keys(identity_ids)
        selected_classes = _classes(classes, allowed=set(EXECUTABLE_CLASSES)) or set(
            DEFAULT_UNIFY_CLASSES
        )
        if "review" in selected_classes and keys is None:
            raise ValueError(
                "The review class (aliases, typos, diacritics, accompaniment credits) is unified "
                "only for identities named in identity_ids."
            )
        settings = self._settings()
        if not settings.backup_directory:
            raise ValueError("Choose a backup directory in Safety settings first.")
        backup_root = Path(settings.backup_directory).expanduser().resolve(strict=False)
        model, sources, _cached = self.model(refresh=refresh, require_plex=True)
        from beatneat.automation.service import (
            _effective_naming_configuration,
            standardized_target_relative,
        )

        mode, template = _effective_naming_configuration(
            settings, naming_template=None, path_update_mode=None
        )
        keys = _now(model, keys)
        selection, remaining, refused = self._select_files(
            model, paths=paths, keys=keys, classes=selected_classes
        )
        with self._service.session_factory() as session:
            roots = RootRepository(session).list_roots()
        # 0.7.48: each file's stored integrity audit, for the damaged-source rule.
        integrity = stored_integrity(
            self._service.session_factory,
            (record_id for record_id, _path in selection[:MAX_PLAN_ATTEMPTS]),
        )
        files: list[FilePlan] = []
        skipped: list[dict[str, Any]] = []
        attempted = 0

        def plan_one(entry: tuple[int, Path]) -> FilePlan | dict[str, Any]:
            record_id, path = entry
            return self._plan_file(
                model,
                record_id=record_id,
                path=path,
                classes=selected_classes,
                keys=keys,
                roots=roots,
                settings=settings,
                mode=mode,
                template=template,
                target_relative=standardized_target_relative,
                integrity=integrity.get(record_id, (None, None)),
            )

        # 0.7.57: the files are read and rehearsed in bounded parallel lanes, a few ahead of the
        # plan; the outcomes are taken in the files' order and the plan stops exactly where the
        # serial loop stopped (256 files, or MAX_PLAN_ATTEMPTS files read).
        with contextlib.closing(
            ordered_reads(plan_one, selection[:MAX_PLAN_ATTEMPTS], thread_name_prefix="artists")
        ) as outcomes:
            for outcome in outcomes:
                if len(files) >= MAX_UNIFY_FILES:
                    break
                attempted += 1
                if isinstance(outcome, FilePlan):
                    files.append(outcome)
                elif outcome.get("reason") in {"already_canonical", "not_selected"}:
                    skipped.append(outcome)
                else:
                    refused.append(outcome)
        remaining += len(selection) - attempted
        targets = Counter(normalize_path(plan.target_path) for plan in files)
        sources_keys = {normalize_path(plan.path) for plan in files}
        clean_files: list[FilePlan] = []
        for plan in files:
            target_key = normalize_path(plan.target_path)
            if targets[target_key] > 1 or (
                plan.renamed
                and target_key in sources_keys
                and target_key != normalize_path(plan.path)
            ):
                refused.append(
                    {
                        "path": str(plan.path),
                        "reason": "target_collision",
                        "message": "Another selected file is written to the same path.",
                        "target_path": str(plan.target_path),
                    }
                )
                continue
            clean_files.append(plan)
        clean_files, playlists = self._plan_playlists(
            clean_files, settings, backup_root, refused, wait_seconds=playlist_wait_seconds
        )
        identities = sorted(
            {plan.identity_key for file_plan in clean_files for plan in file_plan.plans.values()}
            | set(keys or ())
        )
        decisions = [
            _identity_decision(model.identities[key])
            for key in identities
            if key in model.identities and model.identities[key].decision.canonical
        ]
        merges = [
            merge
            for key in identities
            if key in model.identities
            and (merge := _planned_merge(model.identities[key])) is not None
        ]
        authority = {
            "operation": "library.artist_names.unify",
            "classes": sorted(selected_classes),
            "identities": [identity_id(key) for key in identities],
            "naming": {"mode": mode, "template": template},
            "backup_root": str(backup_root),
            "files": [plan.authority() for plan in clean_files],
            "decisions": decisions,
        }
        # 0.9.9: the exact playlists and lines, only when there are any.
        if playlists is not None and (bound := playlists.authority()):
            authority["playlists"] = bound
        return {
            "files": clean_files,
            "playlists": playlists,
            "authority": authority,
            "confirmation_id": _digest(authority) if clean_files or decisions else None,
            "refused": refused,
            "skipped": skipped,
            "remaining": remaining,
            "merges": merges,
            "decisions": decisions,
            "backup_root": backup_root,
            "settings": settings,
            "model": model,
            "sources": sources,
        }

    def _plan_playlists(
        self,
        files: list[FilePlan],
        settings: UserSettings,
        backup_root: Path,
        refused: list[dict[str, Any]],
        *,
        wait_seconds: float,
    ) -> tuple[list[FilePlan], RunPlaylistPlan | None]:
        """0.9.9: the local playlists that name a song this moves, and the files left to write.
        A song in more playlists than one transaction can change keeps its place: its tags are
        written and its lines stay right. It is ``refused`` only when its path can't be kept."""

        factory = self._service.session_factory

        def former(checked_ns: int) -> list[Path]:
            # A playlist updated since the last check is known by the songs' names of then.
            since = datetime.fromtimestamp(checked_ns / 1e9, UTC)
            with factory() as session:
                return paths_left_since(session, [plan.record_id for plan in files], since)

        planned = plan_run_playlists(
            factory, settings, files, backup_root, former=former, wait_seconds=wait_seconds
        )
        if planned is None or planned.playlists is None:
            return files, planned
        too_large = planned.playlists.too_large()
        if not too_large:
            return files, planned
        kept: list[FilePlan] = []
        for plan in files:
            count = too_large.get(playlist_path_key(plan.path))
            if count is None:
                kept.append(plan)
                continue
            here = PureWindowsPath(*plan.path.relative_to(plan.library_root).parts)
            stays = replace(plan, target_relative=here, name_kept_for_playlists=count)
            refusal = planned_path_refusal(
                plan.path,
                target=plan.path,
                backup_root=backup_root,
                max_path=settings_max_path(settings),
            )
            limits = filename_limits(settings, plan.library_root)
            if refusal is None and check_kept_path(here, limits).ok:
                kept.append(stays)
                continue
            refused.append(
                {
                    "path": str(plan.path),
                    "reason": TOO_MANY_PLAYLIST_LINES,
                    "message": (
                        f"{count:,} local {'playlist names' if count == 1 else 'playlists name'} "
                        "this song in more lines than one change can keep right, and its present "
                        "path is too long to keep, so it stays as it is."
                    ),
                }
            )
        return kept, replace(planned, playlists=planned.playlists.without(too_large))

    def _plan_file(
        self,
        model: ArtistNameModel,
        *,
        record_id: int,
        path: Path,
        classes: set[str],
        keys: list[str] | None,
        roots: Sequence[Any],
        settings: UserSettings,
        mode: Any,
        template: str,
        target_relative: Callable[..., PureWindowsPath],
        integrity: tuple[str | None, str | None] = (None, None),
    ) -> FilePlan | dict[str, Any]:
        def refuse(reason: str, message: str) -> dict[str, Any]:
            return {"path": str(path), "reason": reason, "message": message}

        try:
            stat = path.stat()
        except OSError:
            return refuse("unavailable", "The file is not available.")
        inspection = inspect_media(path)
        if inspection.status == "error":
            return refuse("unreadable", inspection.error_message or "The tags could not be read.")
        try:
            if path.stat().st_mtime_ns != stat.st_mtime_ns or path.stat().st_size != stat.st_size:
                return refuse("changing", "The file changed while it was read; try again.")
        except OSError:
            return refuse("unavailable", "The file is not available.")
        metadata = inspection.metadata
        artist = clean_spelling("; ".join(metadata.artists)) or None
        album_artist = clean_spelling(metadata.album_artist) or None
        plans = plan_file(
            model, artist=artist, album_artist=album_artist, classes=classes, keys=keys
        )
        # 0.9.8: a file a confirmed conversion wrote goes back to its original name (the setting
        # off), only while its tag still holds the written name.
        current_values = {"artist": artist, "album_artist": album_artist}
        for field_name, restore in model.restore.get(record_id, {}).items():
            if restore.variant_class in classes and current_values[field_name] == restore.value:
                plans[field_name] = restore
        if keys is not None:
            plans = {name: plan for name, plan in plans.items() if plan.identity_key in keys}
        if not plans:
            return {
                "path": str(path),
                "reason": "already_canonical" if keys is None else "not_selected",
                "message": "Nothing of the selected classes to unify in this file's tags.",
            }
        written_artist = plans["artist"].target if "artist" in plans else artist
        written_album_artist = (
            plans["album_artist"].target if "album_artist" in plans else album_artist
        )
        if separate_list_in_another_alphabet(path, plans.values(), settings):
            return refuse(
                "separate_artists_list",
                "This song's separate list of artists is in another alphabet. It keeps its "
                "names, so the list and the Artist tag agree.",
            )
        if not metadata.title or not written_artist:
            return refuse(
                "missing_title_or_artist",
                "A unification write needs the file's title and artist tags.",
            )
        library_root = containing_mutation_root(path, roots, settings)
        if library_root is None:
            return refuse(
                "outside_library_root",
                "The file must belong to an available saved library root.",
            )
        try:
            values = ManagedID3Values(
                title=metadata.title,
                keep_artist_list_version=keep_artist_list_version(path, settings),
                artist=written_artist,
                album_artist=written_album_artist,
                album=metadata.album,
                track_number=metadata.track_number,
                track_total=metadata.track_total,
                disc_number=metadata.disc_number,
                disc_total=metadata.disc_total,
                date=metadata.date,
                **genre_write_fields(
                    self._service._genre_policy(),
                    metadata,
                    several_format=self._service._settings().genre_multi_value_format,
                ),
                composer=metadata.composer,
                producer=metadata.producer,
                publisher=metadata.publisher,
            )
            relative = target_relative(
                source=path,
                library_root=library_root,
                mode=mode,
                template=template,
                metadata=NamingMetadata(
                    album_artist=written_album_artist,
                    album=metadata.album,
                    title=metadata.title,
                    disc_number=metadata.disc_number,
                    disc_total=metadata.disc_total,
                    track_number=metadata.track_number,
                    track_total=metadata.track_total,
                    artist=written_artist,
                ),
                include_disc_when_single=settings.include_disc_when_single,
                limits=filename_limits(settings, library_root),
                over_long=settings.over_long_paths,
                album_names=album_namer(
                    self._service.session_factory,
                    source=path,
                    template=template,
                    library_root=library_root,
                    limits=filename_limits(settings, library_root),
                    date=values.date,
                    genre=values.genre,
                ),
            )
        except KeptPathRefused as kept_refusal:
            # 0.8.x (unreleased): a kept path too long to write under over_long_paths skip, or
            # an unsafe one: this file is left out, the rest written.
            return kept_refusal.document(path)
        except (TypeError, ValueError) as exc:
            return refuse(
                "not_writable",
                f"A current value cannot be written back exactly ({exc}); fix it in Review.",
            )
        if metadata.date is not None and not 4 <= len(metadata.date) <= 10:
            return refuse("not_writable", "The file's date cannot be recorded exactly.")
        # 0.7.48: never bind a file its format writer would refuse (a damaged source by its
        # stored audit, or the writer's own source preconditions, read-only): one such file
        # would stop the whole bulk write at execute time.
        # 0.7.55: and the staged copy's tag checks, rehearsed in memory with these values.
        refusal = write_refusal(
            path,
            integrity_state=integrity[0],
            integrity_findings=integrity[1],
            values=values,
            rehearse=settings.rehearse_tag_writes,
        )
        if refusal is not None:
            return refusal.document(path)
        plan = FilePlan(
            record_id=record_id,
            path=path,
            size_bytes=stat.st_size,
            modified_time_ns=stat.st_mtime_ns,
            library_root=library_root,
            values=values,
            current_artist=artist,
            current_album_artist=album_artist,
            plans=plans,
            target_relative=relative,
        )
        target = plan.target_path
        policy = TakenNames(self._service.session_factory, settings)
        if policy.explicit and plan.renamed and target.exists() and not _same_file(target, path):
            alternate = policy.alternative(path, target, library_root)
            if alternate is not None:
                relative = PureWindowsPath(*alternate.relative_to(library_root).parts)
                plan = replace(plan, target_relative=relative)
                target = alternate
        if plan.renamed and navidrome_reads_first(settings.media_server_navidrome, path):
            # New tags and a new place together lose the song's plays in Navidrome. The tags are
            # written now; Rename only… offers the new name once Navidrome has read them.
            here = PureWindowsPath(*path.relative_to(library_root).parts)
            if check_kept_path(here, filename_limits(settings, library_root)).ok:
                plan = replace(plan, target_relative=here, place_after_navidrome=target)
        if plan.renamed and target.exists() and not _same_file(target, path):
            # The standardized name is taken: the tags are still written, the file keeps its
            # current (visible) name, exactly as every metadata write does (0.7.27).
            from beatneat.domain.naming import with_visible_filename

            kept = with_visible_filename(PureWindowsPath(*path.relative_to(library_root).parts))
            limits = filename_limits(settings, library_root)
            if not check_kept_path(kept, limits).ok:
                # 0.8.x (unreleased): the current path is too long to keep, so the taken
                # standardized name is written numbered instead ("Name (2).mp3").
                try:
                    kept = free_fitting_target(
                        WriteTarget(relative, kept, renamed_to_fit=True),
                        source=path,
                        library_root=library_root,
                        limits=limits,
                        policy=policy,
                    ).relative
                except KeptPathRefused as kept_refusal:
                    return kept_refusal.document(path)
            plan = FilePlan(
                record_id=plan.record_id,
                path=plan.path,
                size_bytes=plan.size_bytes,
                modified_time_ns=plan.modified_time_ns,
                library_root=plan.library_root,
                values=plan.values,
                current_artist=plan.current_artist,
                current_album_artist=plan.current_album_artist,
                plans=plan.plans,
                target_relative=kept,
            )
        # 0.7.60: and every path the write would create (its target, staged copy, backup and
        # rollback and Undo copies) within the file-system limits. A 262-byte staged
        # name once failed after 24 files of a batch were written and rolled all of them back.
        backup_root = settings_backup_root(settings)
        if backup_root is not None:
            path_refusal = planned_path_refusal(
                path,
                target=plan.target_path,
                backup_root=backup_root,
                max_path=settings_max_path(settings),
            )
            if path_refusal is not None:
                return path_refusal.document(path)
        return plan

    # -- unify: preview, execute ----------------------------------------------------------------

    def preview(
        self,
        *,
        paths: Sequence[Path] | None = None,
        identity_ids: Sequence[str] | None = None,
        classes: Sequence[str] | None = None,
        synchronize_plex: bool = True,
        merge_plex_artists: bool = True,
        merge_album_splits: bool = True,
        refresh: bool = False,
    ) -> dict[str, Any]:
        """Plan 1-256 files and bind the plan into a confirmation id (read-only)."""

        planned = self._plan(
            paths=paths, identity_ids=identity_ids, classes=classes, refresh=refresh
        )
        document = self._preview_document(
            planned,
            synchronize_plex=synchronize_plex,
            merge_plex_artists=merge_plex_artists,
            merge_album_splits=merge_album_splits,
        )
        if token := run_capacity.repair_token(document):
            _CONFIRMED_MERGES.remember(token, planned["bound_merges"])
            document.update(
                _playlist_fields(
                    cast(RunPlaylistPlan | None, planned["playlists"]),
                    cast(list[FilePlan], planned["files"]),
                )
            )
        return document

    def _preview_document(
        self,
        planned: dict[str, Any],
        *,
        synchronize_plex: bool,
        merge_plex_artists: bool,
        merge_album_splits: bool = True,
        confirmed: BoundMerges | None = None,
    ) -> dict[str, Any]:
        """The preview's answer; ``confirmed`` (an execute) stands in for a new read of Plex."""

        files = cast(list[FilePlan], planned["files"])
        sizes = _backup_sizes(planned)
        capacity = self._service._recovery_capacity(
            cast(Path, planned["backup_root"]),
            planned_file_count=len(sizes),
            planned_bytes=sum(sizes),
            reserve=False,
        )
        authority = dict(planned["authority"])
        if planned["settings"].plex_sync_mode == "prepare":
            synchronize_plex = merge_plex_artists = merge_album_splits = False
        authority["synchronize_plex"] = synchronize_plex
        authority["merge_plex_artists"] = merge_plex_artists
        authority["merge_album_splits"] = merge_album_splits
        # 0.7.59: the Plex fields its sync changes (setting artist_unify_plex_sync_all_fields).
        plex_sync_fields = _plex_sync_fields(cast(UserSettings, planned["settings"]))
        if plex_sync_fields != list(_ARTIST_PLEX_FIELDS):
            authority["plex_sync_fields"] = plex_sync_fields
        # 0.9.9: Plex can't undo an artist merge, so the exact artists and their songs are part of
        # what is confirmed, only when there are any.
        bound = BoundMerges()
        if merge_plex_artists and planned["confirmation_id"] is not None:
            bound = self._bind_merges(planned) if confirmed is None else confirmed
        planned["bound_merges"] = bound
        if bound.merges:
            settings = cast(UserSettings, planned["settings"])
            authority["plex_artist_merges"] = {
                "library": [settings.plex_server_url, settings.plex_library_key],
                "merges": [merge.authority() for merge in bound.merges],
            }
        confirmation_id = _digest(authority) if planned["confirmation_id"] is not None else None
        renames = [plan for plan in files if plan.renamed]
        return {
            **run_capacity.repair_fields(planned, confirmation_id, capacity),
            "files": [plan.document() for plan in files],
            **move_warnings.preview_changes(
                planned["settings"],
                (
                    (
                        plan.path,
                        plan.place_after_navidrome or plan.target_path,
                        plan.current_album_artist != plan.values.album_artist,
                    )
                    for plan in files
                    if confirmation_id is not None
                ),
            ),
            "file_count": len(files),
            "rename_count": len(renames),
            "path_changes": [
                {"source": str(plan.path), "target": str(plan.target_path)} for plan in renames
            ],
            "navidrome_note": _navidrome_note(files),
            "remaining_files": planned["remaining"],
            "refused": planned["refused"],
            "refused_count": len(planned["refused"]),
            # 0.7.48: e.g. not_writable_codec_mismatch, damaged_source, target_collision.
            "refused_by_reason": dict(
                sorted(Counter(str(item.get("reason")) for item in planned["refused"]).items())
            ),
            "skipped": planned["skipped"][:256],
            "skipped_count": len(planned["skipped"]),
            "canonical_decisions": planned["decisions"],
            # 0.9.9: exactly these are confirmed, each artist with its ``track_count``; the ones
            # left out say why.
            "plex_artist_merges_planned": [merge.document() for merge in bound.merges],
            "plex_artist_merges_left_out": list(bound.left_out),
            "synchronize_plex": synchronize_plex,
            # 0.7.59: the Plex fields the sync changes for every written file.
            "plex_sync_fields": plex_sync_fields if synchronize_plex else [],
            "merge_plex_artists": merge_plex_artists,
            # 0.7.49: merge the album containers this unification provably split (after its
            # Plex sync); a split it did not create is only reported.
            "merge_album_splits": merge_album_splits,
            "recovery_capacity": jsonable(capacity),
            "fields_written": ["artist", "album_artist"],
            "format_keys": {
                "mp3": "ID3 TPE1 (artist), TPE2 (album artist)",
                "m4a": "MP4 ©ART, aART",
                "flac/ogg": "Vorbis ARTIST, ALBUMARTIST",
                "ape": "APE Artist, Album Artist",
                "wma": "ASF Author, WM/AlbumArtist",
            },
            "plex_effects": PLEX_EFFECTS,
            "undo": {"available": True, "note": UNDO_NOTE},
            "order_note": ORDER_NOTE,
            "sources": planned["sources"],
        }

    def _bind_merges(self, planned: dict[str, Any]) -> BoundMerges:
        """0.9.9: the planned Plex artist merges with the songs of each artist, read now."""

        merges = cast(list[PlannedMerge], planned["merges"])
        if not merges:
            return BoundMerges()
        try:
            configured = self._plex()
        except ValueError as exc:
            message = str(exc)

            def unavailable(_rating_key: str) -> Sequence[PlexTrack]:
                raise ValueError(message)

            list_tracks: Callable[[str], Sequence[PlexTrack]] = unavailable
        else:
            if configured is None:
                return BoundMerges()
            list_tracks = configured[1].list_artist_tracks
        return bind_merges(
            merges, list_tracks, limit=MAX_PLEX_MERGES, workers=PLEX_MERGE_READ_WORKERS
        )

    def execute(
        self,
        *,
        confirmation_id: str,
        paths: Sequence[Path] | None = None,
        identity_ids: Sequence[str] | None = None,
        classes: Sequence[str] | None = None,
        synchronize_plex: bool = True,
        merge_plex_artists: bool = True,
        merge_album_splits: bool = True,
        progress: Callable[[int, int, str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Re-plan, refuse on change, write, project, record, sync Plex and merge artists.

        0.8.23: with ``is_cancelled`` (an operation run, a desktop job with Stop) the
        files are written in chunks of 64, each its own bulk transaction, and a Stop ends the
        write between two chunks; the files written are recorded, synced and merged as usual,
        the rest listed as not written (``stopped``), and Undo reverses every chunk.

        0.7.48: a file whose write fails never sinks the batch. The bulk transaction restores
        every file it wrote, the failing file is excluded and the rest of the confirmed files are
        written again (at most ``MAX_ISOLATION_ROUNDS`` times, each excluding the file that just
        failed; every round re-verifies each file's identity). The result says ``partial`` (some
        written) or ``failed`` (none) with ``failed_files``, ``isolated_failures`` and
        ``not_written``; a write failure is never raised to the caller.
        """

        execute_started = time.monotonic()
        planned = self._plan(
            paths=paths,
            identity_ids=identity_ids,
            classes=classes,
            playlist_wait_seconds=PLAYLIST_WAIT_SECONDS,
        )
        preview = self._preview_document(
            planned,
            synchronize_plex=synchronize_plex,
            merge_plex_artists=merge_plex_artists,
            merge_album_splits=merge_album_splits,
            # The ID below proves it: any other merge gives another one.
            confirmed=_CONFIRMED_MERGES.get(confirmation_id),
        )
        # 0.7.59: seconds per phase, in the result and the journal's COMPLETED event.
        timing: dict[str, float] = {"plan_seconds": _seconds_since(execute_started)}
        if run_capacity.repair_token(preview) is None:
            raise ValueError("Nothing to unify; no file was written.")
        run_playlists = cast(RunPlaylistPlan | None, planned["playlists"])
        if confirmation_id != run_capacity.repair_token(preview):
            if run_playlists is not None and run_playlists.state == "busy":
                raise ValueError(
                    "A playlist check is running, so the local playlists could not be compared "
                    "with the preview. Nothing was written. Preview again when the check is done."
                )
            raise ValueError(
                "The files, the canonical spellings, Plex, a local playlist or the 'Save each "
                "song artist separately' option changed since the preview. Nothing was written. "
                "Preview again."
            )
        files = cast(list[FilePlan], planned["files"])
        check_unread_moves(self._service, files)
        sizes = _backup_sizes(planned)
        with run_capacity.allowed_for_run(preview.get("raise_limits")):
            self._service._require_recovery_capacity(
                self._service._recovery_capacity(
                    cast(Path, planned["backup_root"]),
                    planned_file_count=len(sizes),
                    planned_bytes=sum(sizes),
                )
            )
        playlists = None if run_playlists is None else run_playlists.playlists
        settings = cast(UserSettings, planned["settings"])
        model = cast(ArtistNameModel, planned["model"])
        synchronize_plex = preview["synchronize_plex"]
        merge_plex_artists = preview["merge_plex_artists"]
        merge_album_splits = preview["merge_album_splits"]
        operation_id = uuid4().hex
        # 0.7.49: the library's highest album rating key before anything is written; an album
        # container with a greater key was created after this unification started.
        start_watermark = (
            self._album_watermark() if synchronize_plex and settings.plex_enabled else None
        )
        # 0.7.59: and its highest track key: Plex indexes every renamed file as a new item above
        # it, so the sync finds them in one listing instead of one file= query per file.
        track_watermark = (
            self._track_watermark() if synchronize_plex and settings.plex_enabled else None
        )
        events = self._events()
        subject = _subject(planned["authority"]["identities"], len(files))
        events.append(
            operation_id=operation_id,
            operation_kind="unify",
            event_type="STARTED",
            subject=subject,
            message=f"Artist-name unification started: {plural(len(files), 'file')}.",
            details={
                "confirmation_id": confirmation_id,
                "identities": planned["authority"]["identities"],
                "decisions": planned["decisions"],
                "classes": planned["authority"]["classes"],
                "files": [plan.authority() for plan in files],
            },
        )
        outcome = _WriteOutcome()
        write_started = time.monotonic()
        if files:
            try:
                outcome = self._write_isolating(
                    files,
                    cast(Path, planned["backup_root"]),
                    settings,
                    progress,
                    is_cancelled=is_cancelled,
                    playlists=playlists,
                )
            except Exception as exc:
                # A refusal before anything was written (a file changed since it was planned)
                # or an error outside a file's write: the batch's files were restored, unless
                # the error says that they were not.
                stop = _stop_document(exc, recovery_required=False)
                events.append(
                    operation_id=operation_id,
                    operation_kind="unify",
                    event_type="FAILED",
                    subject=subject,
                    message=f"{_stopped_words(stop)}: {exc}",
                    details={"error": str(exc) or type(exc).__name__},
                )
                invalidate_artist_name_model_cache()
                if not isinstance(exc, MetadataMutationError | BulkMetadataMutationError):
                    raise
                outcome = _WriteOutcome(stop=stop)
                return self._failed_result(operation_id, planned, outcome, journaled=True)
        written = outcome.written
        timing["write_seconds"] = _seconds_since(write_started)
        if outcome.stop is not None and not written["files"]:
            return self._failed_result(operation_id, planned, outcome, journaled=False)
        record_started = time.monotonic()
        recorded = self._authority().record(
            (
                (
                    decision["key"],
                    decision["canonical"],
                    decision["source"],
                    decision["musicbrainz_id"],
                    decision["plex_guid"],
                )
                for decision in planned["decisions"]
                # 0.9.8: a name in your alphabet follows the setting and is never recorded.
                if decision["source"] not in {"user_override", "alphabet"}
                and "alphabet" not in decision.get("alternatives", {})
            ),
            operation_id=operation_id,
        )
        self._record_conversions(planned, written)
        invalidate_artist_name_model_cache()
        failures = outcome.failure_details()
        unwritten = len(outcome.failed_files) + len(outcome.not_written)
        stand = (
            "one needs recovery, the others were left unchanged"
            if failures["recovery_required"]
            else "all left unchanged"
        )
        playlists_updated = [] if playlists is None else playlists.updated
        events.append(
            operation_id=operation_id,
            operation_kind="unify",
            event_type="WRITTEN",
            subject=subject,
            message=(
                f"{plural(len(written['files']), 'file')} written, "
                f"{len(written['renames'])} renamed; "
                f"{plural(recorded, 'canonical spelling')} recorded."
                + (
                    f" {plural(len(outcome.failed_files), 'file')} failed and "
                    f"{len(outcome.not_written)} were not written; {stand}."
                    if unwritten
                    else ""
                )
            ),
            details={
                "file_operation_ids": written["file_operation_ids"],
                "bulk_operation_id": written.get("bulk_operation_id"),
                # 0.8.23: every chunk's receipt of a chunked run.
                "bulk_operation_ids": written.get("bulk_operation_ids"),
                # 0.9.9: every transaction of the run in order, a single file's included.
                "transaction_ids": _transaction_ids(written),
                "playlists_updated": playlists_updated[:100],
                "renames": written["renames"],
                "authority_recorded": recorded,
                **failures,
            },
        )
        timing["record_seconds"] = _seconds_since(record_started)
        plex_sync: dict[str, Any] | None = None
        # Only the files this unification wrote: never a failed or unwritten file.
        targets = [Path(item["target"]) for item in written["files"]]
        if synchronize_plex and targets and settings.plex_enabled:
            phase_started = time.monotonic()
            plex_sync = self._synchronize_plex(
                targets,
                apply_ids={Path(item["target"]): item["operation_id"] for item in written["files"]},
                scan_required=bool(written["renames"]),
                fields=_plex_sync_fields(settings),
                renamed=[Path(item["to"]) for item in written["renames"]],
                new_items_after=track_watermark,
            )
            timing["plex_sync_seconds"] = _seconds_since(phase_started)
            phase_started = time.monotonic()
            plex_sync["exact_credits"] = self._exact_plex_credits(written["files"], operation_id)
            timing["exact_credits_seconds"] = _seconds_since(phase_started)
        merges: list[dict[str, Any]] = []
        if merge_plex_artists and settings.plex_enabled:
            phase_started = time.monotonic()
            merges = self._merge_plex_artists(
                model,
                [cast(dict[str, Any], decision)["key"] for decision in planned["decisions"]],
                batch_id=operation_id,
                confirmed=cast(BoundMerges, planned["bound_merges"]),
                written=targets,
                renames={
                    normalize_path(Path(item["from"])): Path(item["to"])
                    for item in written["renames"]
                },
            )
            timing["artist_merges_seconds"] = _seconds_since(phase_started)
        album_splits: dict[str, Any] | None = None
        if synchronize_plex and targets and settings.plex_enabled:
            phase_started = time.monotonic()
            album_splits = self._check_album_splits(
                written["files"],
                watermark=start_watermark,
                merge=merge_album_splits,
                operation_id=operation_id,
                new_items_after=track_watermark,
            )
            timing["album_splits_seconds"] = _seconds_since(phase_started)
        left = _changed(merges)
        timing["total_seconds"] = _seconds_since(execute_started)
        events.append(
            operation_id=operation_id,
            operation_kind="unify",
            event_type="COMPLETED",
            subject=subject,
            message=(
                f"Unification completed: {plural(len(written['files']), 'file')}, "
                + plural(
                    sum(item.get("outcome") == "verified" for item in merges), "Plex artist merge"
                )
                + " verified"
                + (f", {left} left out (changed since the confirmation)." if left else ".")
                + (
                    f" {plural(unwritten, 'planned file')} not written (isolated)."
                    if unwritten
                    else ""
                )
            ),
            details={
                "plex_album_splits": _album_split_journal(album_splits),
                "plex_sync_status": None if plex_sync is None else plex_sync.get("status"),
                "plex_artist_merges": [
                    {key: item.get(key) for key in ("identity_id", "outcome", "operation_id")}
                    for item in merges
                ],
                "failed_count": len(outcome.failed_files),
                "not_written_count": len(outcome.not_written),
                "timing": timing,
            },
        )
        rating_key_changes = [
            {
                "kind": "artist_merged",
                "from": duplicate,
                "to": merge.get("canonical_rating_key"),
                "identity_id": merge.get("identity_id"),
            }
            for merge in merges
            if merge.get("outcome") in {"verified", "unverified"}
            for duplicate in merge.get("duplicate_rating_keys", [])
        ]
        return {
            "operation_id": operation_id,
            "status": "partial" if unwritten else _status(written, plex_sync, merges, album_splits),
            "files": written["files"],
            "file_count": len(written["files"]),
            "renamed_paths": written["renames"],
            "rename_count": len(written["renames"]),
            "navidrome_note": preview["navidrome_note"],
            # 0.7.45: the renamed files' Plex playlist entries, recorded before the write and
            # carried by the Plex sync below once Plex indexed the renamed files.
            "playlist_carry": written.get("playlist_carry"),
            # 0.9.9: the local playlists whose lines this run changed.
            "playlists_updated": playlists_updated,
            "file_operation_ids": written["file_operation_ids"],
            "bulk_operation_id": written.get("bulk_operation_id"),
            **chunk_fields(outcome),
            **failures,
            "refused": planned["refused"],
            # 0.8.x (unreleased, migration 0086): Activity's row of the files left out.
            "activity_operation_id": record_left_out(
                self._service.session_factory,
                tool="Artist-name unification",
                items=[*planned["refused"], *outcome.failed_files],
            ),
            "skipped_count": len(planned["skipped"]),
            "remaining_files": planned["remaining"],
            "authority_recorded": recorded,
            "canonical_decisions": planned["decisions"],
            "plex_sync": plex_sync,
            "plex_artist_merges": merges,
            "plex_rating_key_changes": rating_key_changes,
            # 0.7.49: the albums of the written files after the Plex sync and the artist merges.
            "plex_album_splits": album_splits,
            "backup_retained": settings.backup_strategy == "full_file",
            "undo": {
                "available": bool(written["files"]),
                "operation_id": operation_id,
                "note": UNDO_NOTE,
            },
            "order_note": ORDER_NOTE,
            # 0.7.59: seconds per phase (plan, write, record, Plex sync, exact credits, artist
            # merges, album splits, total); the Plex sync's own breakdown is in plex_sync.
            "timing": timing,
        }

    def _failed_result(
        self,
        operation_id: str,
        planned: dict[str, Any],
        outcome: _WriteOutcome,
        *,
        journaled: bool,
    ) -> dict[str, Any]:
        """Nothing was written: journal ``FAILED`` (once) and return the structured failure."""

        stop = outcome.stop or {}
        failures = outcome.failure_details()
        if not journaled:
            self._events().append(
                operation_id=operation_id,
                operation_kind="unify",
                event_type="FAILED",
                subject=_subject(planned["authority"]["identities"], len(planned["files"])),
                message=f"{_stopped_words(stop)}: "
                + str(stop.get("message") or "every planned file failed."),
                details={"error": stop.get("message"), **failures},
            )
            invalidate_artist_name_model_cache()
        settings = cast(UserSettings, planned["settings"])
        return {
            "operation_id": operation_id,
            "status": "failed",
            "message": stop.get("message"),
            "files": [],
            "file_count": 0,
            "renamed_paths": [],
            "rename_count": 0,
            "playlist_carry": None,
            "playlists_updated": [],
            "file_operation_ids": [],
            "bulk_operation_id": None,
            **failures,
            "refused": planned["refused"],
            # 0.8.x (unreleased, migration 0086): Activity's row of the files left out.
            "activity_operation_id": record_left_out(
                self._service.session_factory,
                tool="Artist-name unification",
                items=[*planned["refused"], *outcome.failed_files],
            ),
            "skipped_count": len(planned["skipped"]),
            "remaining_files": planned["remaining"],
            "authority_recorded": 0,
            "canonical_decisions": planned["decisions"],
            "plex_sync": None,
            "plex_artist_merges": [],
            "plex_rating_key_changes": [],
            "plex_album_splits": None,
            "backup_retained": settings.backup_strategy == "full_file",
            "undo": {"available": False, "operation_id": operation_id, "note": UNDO_NOTE},
            "order_note": ORDER_NOTE,
        }

    def _writer(self) -> IsolatedMetadataWriter:
        """The 0.7.48 isolating writer with this unification's decisions and move seam."""

        def record(
            session: Session, plan: FilePlan, batch_id: str, decision_id: str, candidate_id: str
        ) -> None:
            values = plan.values
            record_unify_decision(
                session,
                path=plan.path,
                values=UnifyDecisionValues(
                    title=cast(str, values.title),
                    artist=cast(str, values.artist),
                    album=values.album,
                    date=values.date,
                    genre=values.genre,
                    composer=values.composer,
                    producer=values.producer,
                    publisher=values.publisher,
                ),
                batch_id=batch_id,
                decision_id=decision_id,
                candidate_id=candidate_id,
            )

        def move_scope(sources: Sequence[Path], moving: bool) -> Any:
            # Through the service at call time: the one seam every unification move passes.
            return self._service._artist_unify_move_scope(sources, moving=moving)

        return IsolatedMetadataWriter(
            self._service,
            candidate_prefix="artist-names:",
            record_decision=record,
            move_scope=move_scope,
        )

    def _write_isolating(
        self,
        files: Sequence[FilePlan],
        backup_root: Path,
        settings: UserSettings,
        progress: Callable[[int, int, str], None] | None,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        playlists: RunPlaylists | None = None,
    ) -> _WriteOutcome:
        """Write the batch; on a file's failure write the rest again without it (bounded);
        with ``is_cancelled``, in chunks (0.8.23). 0.9.9: also in chunks when one transaction
        can't hold the files' playlist lines."""

        if (
            is_cancelled is None
            and playlists is not None
            and playlists.transactions(files, MAX_UNIFY_FILES) > 1
        ):
            is_cancelled = _never
        return self._writer().write_isolating(
            files,
            backup_root,
            settings,
            progress,
            chunk_size=CHUNK_SIZE,
            playlists=playlists,
            **chunked_write(self._service, "artist-names", is_cancelled),
        )

    # -- Plex ---------------------------------------------------------------------------------

    def _synchronize_plex(
        self,
        targets: list[Path],
        *,
        apply_ids: Mapping[Path, str] | None = None,
        scan_required: bool,
        fields: Sequence[str] = _ARTIST_PLEX_FIELDS,
        renamed: Sequence[Path] = (),
        new_items_after: str | None = None,
    ) -> dict[str, Any]:
        """The existing Plex sync for the written files.

        0.7.58: its Plex reads are retried while Plex is busy (``plex_read_retry_*``). When it
        still fails, the result is ``unavailable`` (Plex did not answer) or ``failed`` and its
        ``retry`` holds exactly this sync's arguments for exactly these files:
        ``plex.sync.preview`` with them, then ``plex.sync.execute`` with its confirmation id
        and the same arguments (which also carries the files' waiting playlist entries).

        0.7.59: ``fields`` are every Plex field by default (setting
        ``artist_unify_plex_sync_all_fields``; artist, album artist and album when off). The
        preview does not look up the ``renamed`` files (Plex cannot have indexed them before
        the targeted scan; each lookup was a ``file=`` query, a pass over every media part,
        0.6 s per file on production), and with ``new_items_after`` (the library's highest
        track rating key before the write) every later comparison of the sync finds them in
        one listing of the items Plex created since. The retry covers the same files and fields
        (without these two lookup hints, which only save Plex lookups).
        """

        scan_roots = sorted({path.parent for path in targets}) if scan_required else None
        fields = list(fields)
        pending = list(renamed) if scan_required else []
        try:
            preview_started = time.monotonic()
            preview = self._service.preview_plex_sync(
                targets,
                scan_roots=scan_roots,
                scan_required=scan_required,
                new_items_after=new_items_after,
                pending_discovery=pending,
            )
            preview_seconds = _seconds_since(preview_started)
            result = self._service.execute_plex_sync(
                targets,
                _apply_ids=apply_ids,
                confirmation_id=cast(str, preview["confirmation_id"]),
                allowed_fields=set(fields),
                scan_roots=scan_roots,
                scan_required=scan_required,
                new_items_after=new_items_after,
                pending_discovery=pending,
            )
        except Exception as exc:  # the committed writes stay valid; Plex is best effort
            arguments: dict[str, Any] = {
                "paths": [str(path) for path in targets],
                "fields": fields,
                "scan_required": scan_required,
            }
            if scan_roots is not None:
                arguments["scan_roots"] = [str(root) for root in scan_roots]
            return {
                **failure_document(
                    exc,
                    files=targets,
                    client=None,
                    retry={
                        "operation": "plex.sync.preview",
                        "then": "plex.sync.execute",
                        "preview_arguments": {k: v for k, v in arguments.items() if k != "fields"},
                        "arguments": arguments,
                    },
                    note=(
                        "The files were written. Preview and confirm a Plex sync with the "
                        "same selection to synchronize these files and transfer waiting "
                        "playlist entries."
                    ),
                ),
                "message": str(exc) or type(exc).__name__,
                "media_apply_retained": True,
            }
        summary = {
            key: result.get(key)
            for key in (
                "operation_id",
                "status",
                "allowed_fields",
                "metadata_update_count",
                "targeted_scan_count",
                "library_scan_fallback_count",
                "item_refresh_count",
                "artist_metadata_refresh_count",
                "tracks_repaired_count",
                "artist_repaired_count",
                "field_repaired_counts",
                "attention_count",
                "album_identity_repaired_paths",
                "repaired_paths",
                # 0.7.45: entries of renamed files carried once this sync found them in Plex.
                "playlist_carry",
                # 0.7.49: the album containers the sync split and merged (journaled), and the
                # splits it left. 0.7.48 left these out, so a split was invisible here.
                "album_consolidation_group_count",
                "album_container_merge_count",
                "held_split_albums",
                "album_consolidation_skipped_count",
                "album_consolidation_checked",
                "album_consolidation_split_count",
                "album_consolidation_verified_count",
                "album_consolidation_unverified_count",
                "album_consolidation_failed_count",
                "album_consolidation_kept_separate_count",
                "album_consolidation_remaining_count",
                "album_consolidation_own_split_remaining_count",
                "album_consolidation_items",
                "album_consolidation_remaining",
                "album_consolidation_cross_artist",
                "failed_items",
                # 0.7.59: where the sync's time went: the scan waits (0.7.21/22), how its
                # comparisons found the tracks, seconds per stage and in all.
                "scan_wait_seconds",
                "scan_wait_count",
                "scan_wait_converged_early_count",
                "scan_wait_shared_count",
                "scan_wait_probe_count",
                "scan_wait_probed_track_count",
                "scan_wait_extended_count",
                "lookup_telemetry",
                "stage_seconds",
                "elapsed_seconds",
            )
        }
        summary["preview_seconds"] = preview_seconds
        summary["preview_pending_discovery_count"] = cast(
            dict[str, Any], preview.get("preview") or {}
        ).get("pending_discovery_count", 0)
        return summary

    def _album_watermark(self) -> str | None:
        """The library's highest album rating key now (``None`` when Plex cannot say)."""

        try:
            configured = self._plex()
        except ValueError:
            return None
        if configured is None:
            return None
        settings, client, _mapper = configured
        return album_watermark(client, str(settings.plex_library_key or ""))

    def _track_watermark(self) -> str | None:
        """The library's highest track rating key now (0.7.59; ``None`` when Plex cannot say).

        Only a lookup hint: without it the sync looks every file up by its path, as before.
        """

        try:
            configured = self._plex()
        except ValueError:
            return None
        if configured is None:
            return None
        settings, client, _mapper = configured
        reader = getattr(client, "latest_track_rating_key", None)
        if not callable(reader) or not settings.plex_library_key:
            return None
        try:
            value = reader(str(settings.plex_library_key))
        except (PlexIntegrationError, ValueError, TypeError):
            return None
        return value if isinstance(value, str) and value.isascii() and value.isdigit() else None

    def _check_album_splits(
        self,
        files: Sequence[dict[str, Any]],
        *,
        watermark: str | None,
        merge: bool,
        operation_id: str,
        new_items_after: str | None = None,
    ) -> dict[str, Any]:
        """The albums of the written files: same-folder splits, merged when provably ours.

        Reads each written file's Plex track (a fresh comparison), groups the tracks by Plex
        artist, folder, album artist and album title, and lists every group Plex holds in two or
        more album containers. A container is this unification's own only when its rating key
        is greater than the library's highest album key before the first write, it is not an
        online agent match and every track it holds is one of the written files; only those are
        merged (``merge``), after the v0.7.44 keep-separate rules, journaled and verified.
        """

        try:
            configured = self._plex()
        except ValueError as exc:
            return {"status": "failed", "message": str(exc)}
        if configured is None:
            return {"status": "skipped"}
        settings, client, mapper = configured
        targets = [Path(str(item["target"])) for item in files if item.get("target")]
        try:
            comparison = self._service.compare_plex(
                targets,
                verify_artwork_content=False,
                allow_artist_aliases=False,
                new_items_after=new_items_after,
            )
        except (PlexIntegrationError, ValueError) as exc:
            return {
                **failure_document(
                    exc,
                    files=targets,
                    client=client,
                    retry={
                        "operation": "plex.album_duplicates.audit",
                        "arguments": {"status": "consolidate"},
                        "covers": "the whole library, these files included",
                    },
                    note=(
                        "The files were written. The Plex duplicate-album check can find "
                        "any split albums when Plex answers."
                    ),
                ),
                "message": str(exc) or type(exc).__name__,
            }
        tracks = [
            track
            for item in cast(list[Any], comparison.get("items", []))
            if isinstance(item, dict) and (track := SplitTrack.from_comparison(item)) is not None
        ]
        repair = self._service._plex_album_split_repair(
            client,
            mapper,
            settings,
            origin="library.artist_names.unify",
            batch_id=operation_id,
            is_cancelled=None,
        )
        report = repair.same_folder_splits(
            tracks,
            reparented={track.rating_key for track in tracks},
            pre_edit_parents=set(),
            watermark=watermark,
            require_watermark=True,
            merge=merge,
        )
        return {
            "status": "checked" if report.get("checked") else "skipped",
            "merge_requested": merge,
            "track_count": len(tracks),
            **summarize_album_consolidation([], report),
            "note": (
                "Only containers created since this unification started and holding only "
                "its files are merged. Review other splits in the Plex duplicate-album "
                "check."
            ),
        }

    def _exact_plex_credits(
        self, files: Sequence[dict[str, Any]], operation: str
    ) -> dict[str, Any]:
        """Write the exact track-artist credit where Plex shows a folded-equal spelling.

        Plex sync compares artist credits folded ("Bachman-Turner Overdrive" and the en-dash
        spelling are equal there), so a credit Plex holds in another punctuation or case is
        never rewritten by it. For the files this unification wrote, Plex's track credit
        (``originalTitle``, when set) is compared exactly with the written artist and, where
        only the spelling differs, written (and locked) exactly; no track is reparented.

        0.7.59: the tracks the sync just resolved are read by their cached path identities
        (fresh reads by rating key, 64 per request, each item's exact path re-checked); only the
        files without one get the exact-path lookup (before: every file, one ``file=`` query
        each or per folder, 15-30 s per batch on production).
        """

        try:
            configured = self._plex()
        except ValueError as exc:
            return {"status": "failed", "message": str(exc)}
        if configured is None:
            return {"status": "skipped"}
        settings, client, mapper = configured
        written = {
            mapper.to_plex(Path(str(item["target"]))): item
            for item in files
            if isinstance(item.get("artist"), dict) and item["artist"].get("written")
        }
        if not written:
            return {"status": "skipped", "updates": []}
        identity_reads = 0
        path_lookups = 0
        try:
            cached = self._service._cached_plex_identity_tracks(
                client, settings, mapper, list(written)
            )
            identity_reads = len(cached)
            cached_paths = {
                normalize_plex_path(track.matched_path)
                for track in cached
                if track.matched_path is not None
            }
            rest = {path: None for path in written if normalize_plex_path(path) not in cached_paths}
            path_lookups = len(rest)
            tracks = (
                *cached,
                *(
                    client.list_tracks_for_paths(
                        str(settings.plex_library_key),
                        path_titles=rest,
                        allow_catalog_fallback=False,
                    )
                    if rest
                    else ()
                ),
            )
        except (PlexIntegrationError, ValueError) as exc:
            return {
                **failure_document(
                    exc,
                    files=[Path(str(item["target"])) for item in files if item.get("target")],
                    client=client,
                    retry=None,
                    note=(
                        "The files hold the exact credits; Plex's track credits of these files "
                        "were not compared. A Plex sync matches them folded, so only a credit "
                        "Plex spells differently stays until these files are unified again."
                    ),
                ),
                "message": str(exc) or type(exc).__name__,
            }
        updates: list[dict[str, Any]] = []
        failures: list[dict[str, Any]] = []
        wanted = {normalize_plex_path(path): item for path, item in written.items()}
        for track in tracks:
            matched = next(
                (
                    wanted[key]
                    for key in (
                        normalize_plex_path(path) for path in track.file_paths or (track.file_path,)
                    )
                    if key in wanted
                ),
                None,
            )
            if matched is None:
                continue
            artist = str(matched["artist"]["written"])
            if (
                track.artist is None
                or track.artist == artist
                or artist_spelling_key(track.artist) != artist_spelling_key(artist)
            ):
                continue
            try:
                from beatneat.db.plex_fields import apply_owner

                self._service._run_plex_mutation(
                    recording(
                        client,
                        self._service.session_factory,
                        operation,
                        owner=apply_owner(
                            self._service.session_factory,
                            Path(matched["target"]),
                            matched.get("operation_id", ""),
                        ),
                        path=track.file_path,
                        expected={"originalTitle": track.artist},
                    ).update_track_metadata,
                    str(settings.plex_library_key),
                    track.rating_key,
                    values={"artist": artist},
                )
            except Exception as exc:
                failures.append(
                    {"rating_key": track.rating_key, "message": str(exc) or type(exc).__name__}
                )
                continue
            updates.append({"rating_key": track.rating_key, "from": track.artist, "to": artist})
        return {
            "status": "attention" if failures else "completed",
            "updates": updates,
            "update_count": len(updates),
            "failures": failures,
            # 0.7.59: tracks read by their cached identities, and files looked up by path.
            "identity_reads": identity_reads,
            "path_lookups": path_lookups,
        }

    def _merge_plex_artists(
        self,
        model: ArtistNameModel,
        keys: Sequence[str],
        *,
        batch_id: str,
        confirmed: BoundMerges,
        written: Sequence[Path],
        renames: dict[str, Path] | None = None,
    ) -> list[dict[str, Any]]:
        """Merge each identity's duplicate Plex artist items into its canonical item.

        Runs after the files are written: any failure here is reported per identity and never
        hides the committed writes. 0.9.9: only the ``confirmed`` merges run, each compared with
        Plex once more just before it (an artist merge has no Undo, and those before it can take
        long). What differs or wasn't confirmed is left out and named; no confirmed merge ends
        without an entry in the result.
        """

        try:
            configured = self._plex()
        except ValueError as exc:
            return [{"outcome": "failed", "message": f"Plex is not available: {exc}"}]
        if configured is None:
            return []
        settings, client, mapper = configured
        try:
            artists = client.list_artists(str(settings.plex_library_key))
        except (PlexIntegrationError, ValueError) as exc:
            return [{"outcome": "failed", "message": f"Plex artists unreadable: {exc}"}]
        items = [
            PlexArtistItem(rating_key=a.rating_key, title=a.title or "", guid=a.guid)
            for a in artists
            if a.title
        ]
        own_items, featured_items = plex_items_by_key(items)
        expected = ConfirmedMerges(
            {merge.key: merge for merge in confirmed.merges},
            frozenset(normalize_path(path) for path in written),
            mapper.to_windows,
        )
        outcomes: list[dict[str, Any]] = []
        for key in dict.fromkeys([*keys, *expected.merges]):
            identity = model.identities.get(key)
            if identity is None or identity.decision.status != "ok":
                if (merge := expected.merge(key)) is not None:
                    outcomes.append(_undecided_merge(merge))
                continue
            try:
                plan = plan_artist_merge(
                    client,
                    mapper,
                    identity,
                    [*own_items.get(key, []), *featured_items.get(key, [])],
                    confirmed=expected,
                    library_key=str(settings.plex_library_key),
                    current_album_artists=self._current_album_artists,
                    renames=renames or {},
                )
                if plan is None:
                    continue
                outcomes.append(self._execute_artist_merge(client, plan, batch_id=batch_id))
            except Exception as exc:  # one identity's failure never stops the others
                outcomes.append(
                    {
                        "identity_id": identity_id(key),
                        "outcome": "failed",
                        "message": str(exc) or type(exc).__name__,
                    }
                )
        return outcomes

    def _execute_artist_merge(
        self, client: PlexClient, plan: dict[str, Any], *, batch_id: str
    ) -> dict[str, Any]:
        """Journal, merge and verify one identity's eligible duplicate Plex artist items."""

        key = str(plan["key"])
        canonical = str(plan["canonical"])
        eligible = cast(list[dict[str, Any]], plan["eligible"])
        canonical_item = cast(PlexArtistItem, plan["canonical_item"])
        outcome: dict[str, Any] = {
            "identity_id": identity_id(key),
            "canonical": canonical,
            "canonical_rating_key": canonical_item.rating_key if canonical_item else None,
            "canonical_guid": canonical_item.guid if canonical_item else None,
            "duplicate_rating_keys": [item["rating_key"] for item in eligible],
            "empty_shells": [item["rating_key"] for item in eligible if item["shell"] == "empty"],
            "refused": plan["refused"],
        }
        if plan.get("already_gone"):
            outcome["already_gone"] = plan["already_gone"]
        if plan.get("reason"):
            return outcome | {
                "outcome": plan.get("outcome", "skipped"),
                "reason": plan["reason"],
                "message": plan.get("message"),
            }
        if not eligible:
            return outcome | {"outcome": "skipped", "reason": "nothing_eligible"}
        operation_id = uuid4().hex
        events = self._events()
        expected = sorted({value for item in eligible for value in item["track_rating_keys"]})
        try:
            events.append(
                operation_id=operation_id,
                operation_kind="plex_artist_merge",
                event_type="STARTED",
                subject=key,
                message=(
                    f"Merging {plural(len(eligible), 'duplicate Plex artist item')} into "
                    f"{canonical_item.rating_key} ({canonical})."
                ),
                details={
                    "batch_id": batch_id,
                    "identity_id": identity_id(key),
                    "canonical": canonical_item.document(),
                    "duplicates": eligible,
                    "expected_track_rating_keys": expected,
                    "undo": UNDO_NOTE,
                },
            )
        except ValueError as exc:
            return outcome | {"outcome": "failed", "message": f"Not journaled, not merged: {exc}"}
        try:
            self._service._run_plex_mutation(
                client.merge_metadata_items,
                canonical_item.rating_key,
                [item["rating_key"] for item in eligible],
            )
        except Exception as exc:
            message = str(exc) or type(exc).__name__
            events.append(
                operation_id=operation_id,
                operation_kind="plex_artist_merge",
                event_type="FAILED",
                subject=key,
                message=f"Plex refused the artist merge: {message}",
                details={"error": message},
            )
            return outcome | {"operation_id": operation_id, "outcome": "failed", "message": message}
        events.append(
            operation_id=operation_id,
            operation_kind="plex_artist_merge",
            event_type="MERGED",
            subject=key,
            message="Plex accepted the artist merge.",
        )
        verified = False
        findings: dict[str, Any] = {}
        for delay in type(self).verify_delays_seconds:
            if delay > 0:
                time.sleep(delay)
            verified, findings = _verify_artist_merge(
                client,
                canonical_item=canonical_item,
                duplicate_keys=[item["rating_key"] for item in eligible],
                expected_tracks=expected,
            )
            if verified:
                break
        events.append(
            operation_id=operation_id,
            operation_kind="plex_artist_merge",
            event_type="VERIFIED" if verified else "UNVERIFIED",
            subject=key,
            message=(
                f"One artist item ({canonical_item.rating_key}) holds all "
                f"{plural(len(expected), 'track')} with unchanged rating keys."
                if verified
                else "Plex accepted the artist merge but it was not verified."
            ),
            details={"verification": findings},
        )
        return outcome | {
            "operation_id": operation_id,
            "outcome": "verified" if verified else "unverified",
            "verification": findings,
            "track_rating_keys_unchanged": bool(findings.get("tracks_kept_rating_keys")),
        }

    def _current_album_artists(self, paths: Sequence[Any]) -> dict[str, str | None]:
        """Each file's current album artist (else artist) from its inventory row."""

        wanted = [normalize_path(Path(str(path))) for path in paths]
        found: dict[str, str | None] = {}
        if not wanted:
            return found
        from sqlalchemy import text

        with self._service.session_factory() as session:
            for start in range(0, len(wanted), 400):
                batch = wanted[start : start + 400]
                placeholders = ",".join(f":p{index}" for index in range(len(batch)))
                for normalized, album_artist, artist in session.execute(
                    text(
                        "SELECT normalized_path, album_artist, artist FROM "  # nosec B608
                        f"inventory_records WHERE normalized_path IN ({placeholders})"
                    ),
                    {f"p{index}": value for index, value in enumerate(batch)},
                ):
                    found[str(normalized)] = clean_spelling(album_artist or artist) or None
        return found

    # -- Undo and journal -----------------------------------------------------------------------

    def undo(self, operation_id: str, *, synchronize_plex: bool = True) -> dict[str, Any]:
        """Restore every file of one unification from its backups; forget its recorded names.

        0.8.23: a run in chunks goes back chunk by chunk, newest first, up to the first one that
        refuses. 0.9.9: the result then says why and names the files that stay as they are, and
        a later Undo goes on there. The recorded names are forgotten once every file is back."""

        events = self._events()
        operation = events.operation(operation_id)
        if operation is None or operation.operation_kind != "unify":
            raise ValueError("Undo names the operation id of an artist-name unification.")
        if operation.state not in {"WRITTEN", "COMPLETED"}:
            raise ValueError("Only a unification whose files were written can be undone.")
        details = operation.details
        file_ids = [str(value) for value in details.get("file_operation_ids", [])]
        # 0.9.9: every transaction in order, a single file's included. A record of 0.9.8 or
        # older has its chunks, its one bulk transaction or its one file.
        transactions = [
            str(value)
            for value in details.get("transaction_ids")
            or details.get("bulk_operation_ids")
            or [details.get("bulk_operation_id") or next(iter(file_ids), None)]
            if value
        ]
        runs = BulkWriteRuns(self._service.session_factory)
        already = runs.undone_operations(transactions)
        waiting = [chunk for chunk in reversed(transactions) if chunk not in already]
        forgotten = 0
        if transactions and not waiting:
            forgotten = self._authority().forget(operation_id)
            if not forgotten:
                raise ValueError("This unification was already undone.")
        undo_id = uuid4().hex
        settings = self._settings()
        synchronize_plex = synchronize_plex and settings.plex_sync_mode != "prepare"
        events.append(
            operation_id=undo_id,
            operation_kind="unify_undo",
            event_type="STARTED",
            subject=operation.subject,
            message=f"Undo of unification {operation_id} started.",
            details={"unify_operation_id": operation_id},
        )
        chunks_not_undone: list[str] = []
        receipts: list[dict[str, Any]] = []
        undone: list[dict[str, Any]] = []
        refusal: str | None = None
        try:
            if not transactions:
                raise ValueError("The unification wrote no file.")
            for position, chunk_id in enumerate(waiting):
                try:
                    if chunk_id in file_ids:
                        restored = self._service.undo_review_apply(chunk_id)
                        receipts.append(restored)
                    else:
                        restored = self._service.undo_bulk_review_apply(chunk_id)
                        receipts.extend(
                            cast(list[dict[str, Any]], restored.get("member_receipts", []))
                        )
                    undone.append(restored)
                except Exception as exc:
                    if not receipts:
                        raise
                    refusal = str(exc) or type(exc).__name__
                    chunks_not_undone = waiting[position:]
                    break
        except Exception as exc:
            events.append(
                operation_id=undo_id,
                operation_kind="unify_undo",
                event_type="FAILED",
                subject=operation.subject,
                message=f"Undo refused: {exc}",
                details={"error": str(exc) or type(exc).__name__},
            )
            raise
        restored_paths = _restored_paths(receipts)
        not_restored = self._still_written(runs, chunks_not_undone)
        if not chunks_not_undone:
            forgotten += self._authority().forget(operation_id)
        invalidate_artist_name_model_cache()
        plex_sync = None
        if synchronize_plex and settings.plex_enabled and restored_paths:
            # No general re-sync here. It would overwrite later edits and re-lock old fields.
            try:
                plex_sync = self._service.undo_plex_file_fields(
                    [(Path(item["to"]), Path(item["from"])) for item in restored_paths]
                )
            except (PlexIntegrationError, ValueError, OSError) as error:
                plex_sync = {"status": "attention", "message": str(error)}
        playlists = playlists_left_in(undone)
        left = playlists_left_from(playlists.get(PLAYLISTS_LEFT))
        message = f"Undo restored {plural(len(restored_paths), 'file')}."
        if refusal is not None:
            message += (
                f" {plural(len(not_restored), 'file')} "
                f"{'stays' if len(not_restored) == 1 else 'stay'} as the unification left "
                f"{'it' if len(not_restored) == 1 else 'them'}, because the Undo refused: {refusal}"
            )
        if left:
            message += f" {playlists_left_sentences(left)}"
        events.append(
            operation_id=undo_id,
            operation_kind="unify_undo",
            event_type="COMPLETED",
            subject=operation.subject,
            message=message[:4_000],
            details={
                "restored": restored_paths,
                "authority_forgotten": forgotten,
                **playlists,
                **(
                    {}
                    if refusal is None
                    else {
                        "refusal": refusal[:4_000],
                        "chunks_not_undone": chunks_not_undone,
                        "files_not_undone_count": len(not_restored),
                    }
                ),
            },
        )
        return {
            "operation_id": undo_id,
            "unify_operation_id": operation_id,
            "status": "completed" if refusal is None else "partial",
            "restored": restored_paths,
            "restored_count": len(restored_paths),
            # 0.8.23: a chunked run's chunks the Undo did not reverse; 0.9.9: why, and the files
            # that stay as they are. The next Undo of this unification goes on with them.
            "chunks_not_undone": chunks_not_undone,
            "refusal": refusal,
            "files_not_undone": not_restored,
            "files_not_undone_count": len(not_restored),
            "authority_forgotten": forgotten,
            **playlists,
            # The restored files' playlist entries (the Undo's own 0.7.45 carry scope).
            "playlist_carry": undone[-1].get("playlist_carry") if undone else None,
            "plex_sync": plex_sync,
            "plex_artist_merges_undone": False,
            "undo_note": UNDO_NOTE,
        }

    def _still_written(self, runs: BulkWriteRuns, transactions: list[str]) -> list[dict[str, str]]:
        """0.9.9: the files of these transactions that no Undo put back."""

        if not transactions:
            return []
        members = runs.member_operations(transactions)
        undone = runs.undone_operations(members)
        members = [member for member in members if member not in undone]
        with self._service.session_factory() as session:
            paths = ActivityRepository(session).member_paths(members)
        files = []
        for member in members:
            source, target = paths.get(member, (None, None))
            files.append({"path": target or source or "", "original_path": source or ""})
        return files

    def journal(self, *, limit: int = 100, kinds: Sequence[str] | None = None) -> dict[str, Any]:
        operations = self._events().list_recent(limit=limit, kinds=kinds)
        return {
            "items": [operation.document() for operation in operations],
            "count": len(operations),
            "interrupted_operation_ids": [
                operation.operation_id for operation in operations if operation.interrupted
            ],
            "undo": {"available": True, "note": UNDO_NOTE},
        }


# -- helpers --------------------------------------------------------------------------------------


def _never() -> bool:
    """The stop hook of a run in chunks that nothing stops."""

    return False


def _transaction_ids(written: Mapping[str, Any]) -> list[str]:
    """Every transaction that wrote files, in order: a bulk one's id, or a single file's."""

    return [
        str(chunk.get("bulk_operation_id") or chunk["file_operation_ids"][0])
        for chunk in written.get("chunks") or [written]
        if chunk.get("file_operation_ids")
    ]


def _backup_sizes(planned: Mapping[str, Any]) -> list[int]:
    """The size of every backup the write makes: the songs' and (0.9.9) the playlists'."""

    files = cast(list[FilePlan], planned["files"])
    plan = cast(RunPlaylistPlan | None, planned["playlists"])
    sizes = [item.size_bytes for item in files]
    if plan is not None and plan.playlists is not None:
        sizes.extend(plan.playlists.backup_sizes(files, CHUNK_SIZE))
    return sizes


def _playlist_fields(plan: RunPlaylistPlan | None, files: Sequence[FilePlan]) -> dict[str, Any]:
    """0.9.9: what the preview says about the local playlists (nothing when no song moves):
    the lines the write changes, the playlists that stay as they are with why, and
    ``playlist_warning`` for lines that will stop working or could not be looked for."""

    if plan is None:
        return {}
    playlists = () if plan.playlists is None else plan.playlists.playlists
    changes: list[dict[str, Any]] = []
    room = MAX_LISTED_PLAYLIST_LINES
    for playlist in playlists:
        lines = [
            {"line": entry.line, "before": entry.before, "after": entry.after}
            for _song, entry in playlist.lines[:room]
        ]
        room -= len(lines)
        changes.append(
            {"path": str(playlist.path), "line_count": len(playlist.lines), "lines": lines}
        )
    fields: dict[str, Any] = {
        "playlist_changes": changes,
        "playlist_count": len(playlists),
        "playlist_line_count": sum(len(playlist.lines) for playlist in playlists),
        "playlists_checked": plan.state == "checked",
        "playlists_not_updated": [
            *plan.named,
            *(str(problem.path) for problem in plan.problems if problem.path is not None),
        ][:100],
        "playlist_problems": [problem.display_document() for problem in plan.problems],
        "playlist_notes": [note.display_document() for note in plan.notes],
    }
    if plan.checked_ns is not None:
        fields["playlists_checked_at"] = datetime.fromtimestamp(plan.checked_ns / 1e9).strftime(
            "%Y-%m-%d %H:%M"
        )
    warnings = []
    if plan.state in _PLAYLIST_STATES:
        warnings.append(_PLAYLIST_STATES[plan.state])
    if plan.named:
        count = len(plan.named)
        warnings.append(
            f"{count:,} local {'playlist names' if count == 1 else 'playlists name'} songs this "
            f"moves: {_names(Path(name).name for name in plan.named)}. {PLAYLISTS_SETTING_OFF}"
        )
    if plan.problems:
        count = len(plan.problems)
        warnings.append(
            f"{count:,} local {'playlist' if count == 1 else 'playlists'} can't be updated. "
            "Lines there that name these songs will stop working: "
            + _names(
                problem.reason
                if problem.path is None
                else f"{problem.path.name} ({problem.reason.rstrip('.')})"
                for problem in plan.problems
            )
            + "."
        )
    staying = [item for item in files if item.name_kept_for_playlists is not None]
    if staying:
        count = len(staying)
        warnings.append(
            f"{count:,} {'song gets its' if count == 1 else 'songs get their'} new tags but not a "
            "new file name: more local playlists name "
            f"{'it' if count == 1 else 'each of them'} than one change can keep right. "
            + _names(
                f"{item.path.name} ({item.name_kept_for_playlists:,} playlists)" for item in staying
            )
            + "."
        )
    if warnings:
        fields["playlist_warning"] = " ".join(warnings)
    return fields


def _names(values: Iterable[str]) -> str:
    listed = list(values)
    more = f" and {len(listed) - 5:,} more" if len(listed) > 5 else ""
    return ", ".join(listed[:5]) + more


def _repair(value: str) -> str:
    from beatneat.domain.artist_names import repair_lookalikes

    return repair_lookalikes(value)


def _classes(values: Sequence[str] | None, *, allowed: set[str]) -> set[str] | None:
    if values is None:
        return None
    clean = {str(value).strip() for value in values if str(value).strip()}
    unknown = clean - allowed
    if not clean or unknown:
        raise ValueError(f"classes are among: {', '.join(sorted(allowed))}.")
    return clean


def _identity_keys(values: Sequence[str] | None) -> list[str] | None:
    if values is None:
        return None
    keys = list(dict.fromkeys(parse_identity_id(value) for value in values))
    if not 1 <= len(keys) <= MAX_IDENTITIES:
        raise ValueError(f"identity_ids hold 1-{MAX_IDENTITIES} identities.")
    return keys


def _now(model: ArtistNameModel, keys: list[str] | None) -> list[str] | None:
    """0.9.10: ``keys`` as the model names them now: picking the other name of an artist in your
    preferred spellings (or taking that pick back) moves the artist to that name's identity."""

    if keys is None:
        return None
    listed = model.preferred
    return list(
        dict.fromkeys(
            listed.remap.get(key, key) if key in listed.one_artist else key for key in keys
        )
    )


def _pause_then(value: bool) -> bool:
    """``value``, after a pause point for a busy GUI thread (``gui_yield``; 0.8.35)."""

    gui_yield.pause_for_gui()
    return value


def _selected(
    identity: IdentityAnalysis,
    *,
    classes: set[str] | None,
    keys: list[str] | None,
    typed: TypedName | None,
) -> bool:
    if keys is not None and identity.key not in keys:
        return False
    # 0.9.8: the alphabet filter also lists an artist with nothing to change yet (one that still
    # needs a lookup, or has no name in your languages).
    wants_alphabet = classes is not None and ALPHABET_CLASS in classes
    if (
        keys is None
        and not identity.reportable
        and not (wants_alphabet and identity.alphabet is not None)
    ):
        return False
    if classes is not None and not (
        classes.intersection(identity.classes)
        or (ALPHABET_CLASS in classes and identity.alphabet is not None)
    ):
        return False
    return typed is None or _named_so(identity, typed)


def _named_so(identity: IdentityAnalysis, typed: TypedName) -> bool:
    """Whether a typed name is one of the artist's names, or a part of one. Accents, "The", "&"
    and "and" and punctuation make no difference (0.9.10)."""

    names = [
        identity.key,
        *identity.spellings,
        *(item.title for item, _ in identity.plex_items),
        *(variant.value for variant in identity.variants),
    ]
    if any(typed.text in name.casefold() for name in names):
        return True
    longest = typed.longest
    names = [name for name in names if could_be(name, longest)]
    return bool(names) and NameWords.of(names).has(typed)


def _identity_decision(identity: IdentityAnalysis) -> dict[str, Any]:
    decision = identity.decision
    return {
        "key": identity.key,
        "identity_id": identity.identity_id,
        "canonical": decision.canonical,
        "source": decision.source,
        "musicbrainz_id": decision.musicbrainz_id,
        "plex_guid": decision.plex_guid,
        "alternatives": dict(decision.alternatives),
        # 0.9.8: the MusicBrainz artist a name in your alphabet belongs to.
        **(
            {"alphabet_artist_id": (identity.alphabet or {}).get("artist_id")}
            if decision.source == "alphabet"
            else {}
        ),
    }


def _undecided_merge(merge: BoundMerge) -> dict[str, Any]:
    """The outcome of a confirmed merge whose artist has no spelling to keep any more."""

    return {
        "identity_id": identity_id(merge.key),
        "canonical": merge.canonical,
        "canonical_rating_key": merge.kept.item.rating_key,
        "duplicate_rating_keys": [],
        "refused": [refused_item(item.item, CHANGED, CHANGED_MESSAGE) for item in merge.joining],
        "outcome": "changed",
        "reason": CHANGED,
        "message": CHANGED_MESSAGE,
    }


def _planned_merge(identity: IdentityAnalysis) -> PlannedMerge | None:
    """The identity's Plex artists that would join another, or None."""

    joining = tuple(item for item, role in identity.plex_items if role == "duplicate")
    if not joining or not identity.decision.canonical:
        return None
    kept = next((item for item, role in identity.plex_items if role == "canonical"), None)
    return PlannedMerge(identity.key, identity.decision.canonical, kept, joining)


def plan_artist_merge(
    client: PlexClient,
    mapper: PlexPathMapper,
    identity: IdentityAnalysis,
    items: Sequence[PlexArtistItem],
    *,
    confirmed: ConfirmedMerges,
    library_key: str,
    current_album_artists: Callable[[Sequence[Any]], Mapping[str, str | None]],
    renames: Mapping[str, Path] | None = None,
) -> dict[str, Any] | None:
    """Which of an identity's Plex artist items merge into its canonical item (read-only).

    The canonical item is the agent match with the identity's guid, else the local item titled
    exactly the canonical spelling. A duplicate is a local item of the identity (or one with
    the canonical item's guid), or a local featured-credit item of its primary act; a distinct
    agent match is never one. A duplicate merges only when every track Plex lists under it is a
    file whose album artist is the canonical spelling (a file the batch renamed counts under its
    new path); otherwise Plex would split it again.

    A duplicate's albums are the library catalog's (``list_albums_of_artist``, 0.7.69), recorded in
    the journal. A shell is named explicitly: ``"empty"`` (no track, no album: Plex's empty trash
    would remove it eventually; the merge removes it now); it merges too. Until 0.7.69 the albums
    came from the artist's ``/children``, which Plex limits to its "Albums" hub, so an item whose
    albums were all compilations looked like a shell whose tracks point at it while no album is
    listed ("albums_unlisted": about a quarter of the duplicates merged in one week, such as
    "Bachman<U+2013>Turner Overdrive", "Alan O<U+2019>Day" and several "Various Artists" items;
    read-only, each of their albums Plex still holds carried the Subformat "Compilation" while
    ``/children`` left it out, and the catalog lists them). With the catalog's listing a track's
    album is always listed unless Plex changed the item between the two reads, so such a duplicate
    is refused (``albums_not_in_catalog``) until a later unification reads it again. Returns
    ``None`` when the identity has no duplicate item.

    0.9.9: only a merge of ``confirmed`` is planned: the same artist to keep, the same artists
    that join it (by their rating keys: a preferred spelling joins one of another name) and no song
    that came since, except those of files this run wrote. Exactly these artists are read again
    here, so the plan belongs right before its merge. ``items`` are the identity's artists as they
    were listed before the first merge; one that wasn't confirmed is named and stays.
    """

    key = identity.key
    canonical = identity.decision.canonical
    own = [item for item in items if artist_spelling_key(item.title) == key]
    featured = [
        item
        for item in items
        if item.agent_guid is None
        and (credit := split_featured_credit(item.title)) is not None
        and artist_spelling_key(credit.primary) == key
        and artist_spelling_key(item.title) != key
    ]
    canonical_item = canonical_plex_item(own, identity.decision)
    merge = confirmed.merge(key)
    if merge is not None:
        return _confirmed_merge_plan(
            client,
            mapper,
            merge,
            canonical_item,
            [*own, *featured],
            confirmed=confirmed,
            library_key=library_key,
            canonical=canonical,
            current_album_artists=current_album_artists,
            renames=renames or {},
        )
    candidates = [
        item
        for item in [*own, *featured]
        if canonical_item is None or item.rating_key != canonical_item.rating_key
    ]
    if canonical_item is None:
        if not candidates or canonical is None:
            return None
        return {
            "key": key,
            "canonical": canonical,
            "canonical_item": None,
            "eligible": [],
            "refused": [],
            "reason": NO_KEPT_ARTIST,
            "message": f"Plex has no artist item named {canonical!r} yet.",
        }
    duplicates = [
        item
        for item in candidates
        if item.agent_guid is None or item.agent_guid == canonical_item.agent_guid
    ]
    if not duplicates:
        return None
    return {
        "key": key,
        "canonical": canonical,
        "canonical_item": canonical_item,
        "eligible": [],
        "refused": [
            refused_item(item, NOT_CONFIRMED, NOT_CONFIRMED_MESSAGE) for item in duplicates
        ],
        "reason": NOT_CONFIRMED,
        "message": NOT_CONFIRMED_MESSAGE,
    }


def _unconfirmed_items(merge: BoundMerge, items: Sequence[PlexArtistItem]) -> list[dict[str, Any]]:
    """The identity's other artists in Plex: they stay, each with the reason."""

    guid = merge.kept.item.agent_guid
    others = [item for item in items if item.rating_key not in merge.rating_keys]
    return [
        refused_item(item, NOT_CONFIRMED, NOT_CONFIRMED_MESSAGE)
        if item.agent_guid is None or item.agent_guid == guid
        else refused_item(
            item,
            "distinct_agent_match",
            "Plex matched this artist to another online artist; never merged.",
        )
        for item in others
    ]


def _confirmed_merge_plan(
    client: PlexClient,
    mapper: PlexPathMapper,
    merge: BoundMerge,
    listed_kept: PlexArtistItem | None,
    items: Sequence[PlexArtistItem],
    *,
    confirmed: ConfirmedMerges,
    library_key: str,
    canonical: str | None,
    current_album_artists: Callable[[Sequence[Any]], Mapping[str, str | None]],
    renames: Mapping[str, Path],
) -> dict[str, Any]:
    """The confirmed merge as Plex shows its artists now; what differs is named and left out."""

    kept_key = merge.kept.item.rating_key
    plan: dict[str, Any] = {
        "key": merge.key,
        "canonical": canonical,
        "canonical_item": merge.kept.item,
        "eligible": [],
        "refused": _unconfirmed_items(merge, items),
    }

    def left_out(outcome: str, reason: str, message: str, detail: str) -> dict[str, Any]:
        named = [refused_item(item.item, reason, detail) for item in merge.joining]
        return plan | {
            "refused": [*plan["refused"], *named],
            "outcome": outcome,
            "reason": reason,
            "message": message,
        }

    def unread(message: str) -> dict[str, Any]:
        return left_out("failed", UNREADABLE, UNREAD_MESSAGE.format(message=message), message)

    if listed_kept is None or listed_kept.rating_key != kept_key:
        # Another entry is the one to keep now: nobody was asked about that.
        why = confirmed.kept_difference(merge, None) or CHANGED_MESSAGE
        return left_out("changed", KEPT_CHANGED, CHANGED_MESSAGE, why)
    try:
        now = read_merge_now(client, library_key, merge, workers=PLEX_MERGE_READ_WORKERS)
    except (PlexIntegrationError, ValueError) as exc:
        return unread(str(exc) or type(exc).__name__)
    kept_tracks = now.tracks[kept_key]
    if isinstance(kept_tracks, str):
        if kept_key in now.items:
            return unread(kept_tracks)
        kept_tracks = ()
    difference = confirmed.kept_difference(merge, now.items.get(kept_key), kept_tracks)
    if difference is not None:
        return left_out("changed", KEPT_CHANGED, CHANGED_MESSAGE, difference)
    eligible, refused = plan["eligible"], plan["refused"]
    gone: list[dict[str, Any]] = []
    moved = renames
    for bound in merge.joining:
        item = now.items.get(bound.item.rating_key)
        if item is None:
            gone.append({"rating_key": bound.item.rating_key, "title": bound.item.title})
            continue
        tracks, albums = now.tracks[item.rating_key], now.albums[item.rating_key]
        if isinstance(tracks, str) or isinstance(albums, str):
            why = tracks if isinstance(tracks, str) else str(albums)
            refused.append(refused_item(item, UNREADABLE, why))
            continue
        changed = confirmed.joining_difference(merge, bound, item, tracks)
        if changed is not None:
            refused.append(refused_item(item, CHANGED, changed))
            continue
        mapped = [mapper.to_windows(track.file_path) for track in tracks]
        local = [
            None if path is None else moved.get(normalize_path(Path(str(path))), Path(str(path)))
            for path in mapped
        ]
        spellings = current_album_artists([path for path in local if path is not None])
        differing = [
            str(path)
            for path in local
            if path is None or spellings.get(normalize_path(Path(str(path)))) != canonical
        ]
        if differing:
            refused.append(
                {
                    "rating_key": item.rating_key,
                    "title": item.title,
                    "reason": "tags_still_differ",
                    "message": (
                        f"{plural(len(differing), 'track')} of this Plex artist "
                        f"{'has' if len(differing) == 1 else 'have'} an album artist in the file "
                        "that is not the canonical spelling; Plex would split them again."
                    ),
                    "paths": differing[:20],
                }
            )
            continue
        listed = {album.rating_key: album.title for album in albums}
        unlisted = {
            str(track.parent_rating_key): track.album
            for track in tracks
            if track.parent_rating_key and str(track.parent_rating_key) not in listed
        }
        if unlisted:
            # The catalog lists every album of the artist, compilations included; an album a
            # track points at that it does not list means Plex changed the item while it was
            # read. An artist merge has no automatic Undo, so it waits for a consistent read.
            refused.append(
                {
                    "rating_key": item.rating_key,
                    "title": item.title,
                    "reason": "albums_not_in_catalog",
                    "message": (
                        f"{plural(len(unlisted), 'album')} of this Plex artist's tracks "
                        f"{'is' if len(unlisted) == 1 else 'are'} not in the library catalog's "
                        "albums of the artist; Plex changed it while it was "
                        "read, so it is not merged now."
                    ),
                    "albums": [
                        {"rating_key": album_key, "title": title}
                        for album_key, title in unlisted.items()
                    ],
                }
            )
            continue
        eligible.append(
            {
                **item.document(),
                "shell": "empty" if not tracks and not albums else None,
                "track_count": len(tracks),
                "albums": [
                    {"rating_key": album_key, "title": title, "listed": True}
                    for album_key, title in listed.items()
                ],
                "track_rating_keys": sorted(track.rating_key for track in tracks),
            }
        )
    if gone:
        plan["already_gone"] = gone
    if eligible:
        return plan
    if len(gone) == len(merge.joining):
        names = ", ".join(repr(item["title"]) for item in gone)
        return plan | {
            "outcome": None,
            "reason": ALREADY_GONE,
            "message": f"Plex no longer lists {names}, so nothing was left to merge.",
        }
    if any(item["reason"] == CHANGED for item in refused):
        return plan | {"outcome": "changed", "reason": CHANGED, "message": CHANGED_MESSAGE}
    return plan


def _verify_artist_merge(
    client: PlexClient,
    *,
    canonical_item: PlexArtistItem,
    duplicate_keys: Sequence[str],
    expected_tracks: Sequence[str],
) -> tuple[bool, dict[str, Any]]:
    """The duplicates are gone; the canonical item holds every track with its rating key."""

    try:
        present = {
            artist.rating_key: artist
            for artist in client.read_artists([canonical_item.rating_key, *duplicate_keys])
        }
        tracks = client.list_artist_tracks(canonical_item.rating_key)
    except (PlexIntegrationError, ValueError) as exc:
        return False, {"error": str(exc) or type(exc).__name__}
    current = present.get(canonical_item.rating_key)
    held = {track.rating_key for track in tracks}
    missing = sorted(set(expected_tracks) - held)
    findings = {
        "canonical_present": current is not None,
        "canonical_title": None if current is None else current.title,
        "canonical_guid_unchanged": current is not None and current.guid == canonical_item.guid,
        "duplicates_remaining": [key for key in duplicate_keys if key in present],
        "track_count": len(held),
        "expected_track_count": len(expected_tracks),
        "missing_track_rating_keys": missing[:100],
        "tracks_kept_rating_keys": not missing,
    }
    verified = bool(
        findings["canonical_present"]
        and findings["canonical_guid_unchanged"]
        and not findings["duplicates_remaining"]
        and not missing
    )
    return verified, findings


def _restored_paths(receipts: Iterable[dict[str, Any]]) -> list[dict[str, str]]:
    restored: list[dict[str, str]] = []
    for receipt in receipts:
        parent = receipt.get("parent_receipt") if isinstance(receipt, dict) else None
        if isinstance(parent, dict):
            source = parent.get("target_path")
            target = parent.get("source_path")
            if source and target:
                restored.append({"from": str(source), "to": str(target)})
    return restored


def _navidrome_note(files: Sequence[FilePlan]) -> str | None:
    waiting = sum(plan.place_after_navidrome is not None for plan in files)
    if not waiting:
        return None
    return (
        f"{'1 file keeps its' if waiting == 1 else f'{waiting:,} files keep their'} place for now, "
        "so Navidrome keeps the plays. Once Navidrome has read the new tags, "
        "use Review > More > Rename only… to move the files."
    )


def _stopped_words(stop: Mapping[str, Any]) -> str:
    """How the files stand after a unification that wrote nothing."""

    if stop.get("recovery_required"):
        return "Unification stopped; a file requires transaction recovery"
    return "Unification stopped; no file was left half-written"


def _subject(identities: Sequence[str], file_count: int) -> str:
    text = ", ".join(identities[:8])
    more = f" and {len(identities) - 8} more" if len(identities) > 8 else ""
    files = plural(file_count, "file")
    return (f"{files}: {text}{more}" if text else files)[:1100]


def _status(
    written: dict[str, Any],
    plex_sync: dict[str, Any] | None,
    merges: Sequence[dict[str, Any]],
    album_splits: dict[str, Any] | None = None,
) -> str:
    if plex_sync is not None and plex_sync.get("status") not in {None, "accepted"}:
        return "attention"
    if any(item.get("outcome") in {"failed", "unverified"} for item in merges) or _changed(merges):
        return "attention"
    if album_splits is not None and (
        album_splits.get("status") in {"failed", "unavailable"}
        or int(album_splits.get("album_consolidation_failed_count", 0) or 0)
        or int(album_splits.get("album_consolidation_unverified_count", 0) or 0)
        or int(album_splits.get("album_consolidation_own_split_remaining_count", 0) or 0)
    ):
        return "attention"
    return "completed"


def _changed(merges: Sequence[dict[str, Any]]) -> int:
    """How many merges left an artist out because Plex changed after the confirmation."""

    return sum(
        merge.get("outcome") == "changed"
        or any(item.get("reason") == CHANGED for item in merge.get("refused", []))
        for merge in merges
    )


def _album_split_journal(album_splits: dict[str, Any] | None) -> dict[str, Any] | None:
    """The counts of the album split check kept in the unification's COMPLETED event."""

    if album_splits is None:
        return None
    return {
        key: album_splits.get(key)
        for key in (
            "status",
            "album_consolidation_split_count",
            "album_consolidation_verified_count",
            "album_consolidation_unverified_count",
            "album_consolidation_failed_count",
            "album_consolidation_remaining_count",
            "album_consolidation_own_split_remaining_count",
        )
    } | {
        "merge_operation_ids": [
            item.get("operation_id")
            for item in cast(list[Any], album_splits.get("album_consolidation_items") or [])
            if isinstance(item, dict)
        ]
    }


def _same_file(left: Path, right: Path) -> bool:
    try:
        return os.path.samefile(left, right)
    except OSError:
        return False


def separate_list_in_another_alphabet(
    path: Path, plans: Iterable[VariantPlan], settings: UserSettings
) -> bool:
    """0.9.8: a write converts a name into your alphabet, and the song's separate list of
    artists (0.9.5) holds a name outside it: the two would disagree, so the song is left out."""

    if not settings.artist_names_alphabet:
        return False
    choice = AlphabetChoice.of(settings)
    if not any(
        plan.target and not choice.readable(plan.value) and choice.readable(plan.target)
        for plan in plans
    ):
        return False
    from beatneat.audio.song_artists import read_song_artists

    stored = read_song_artists(path)
    return any(not choice.readable(name) for name in stored.names)


def _alphabet_digest(names: AlphabetNames | None) -> object:
    if names is None:
        return None
    return [names.choice.digest(), sorted(names.spelling_pairs())]


def preferred_spellings_of(settings: UserSettings) -> PreferredSpellings:
    """0.7.90 (ruling af): ``artist_name_preferred_spellings`` as the authority reads them."""

    return PreferredSpellings.of(preferred_spellings(settings.artist_name_preferred_spellings))


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(jsonable(value), sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _seconds_since(started: float) -> float:
    return round(max(0.0, time.monotonic() - started), 3)


__all__ = [
    "ORDER_NOTE",
    "PLEX_EFFECTS",
    "UNDO_NOTE",
    "ArtistNameAuditStopped",
    "ArtistNameOperations",
    "FilePlan",
    "MoveRecorder",
    "invalidate_artist_name_model_cache",
]
