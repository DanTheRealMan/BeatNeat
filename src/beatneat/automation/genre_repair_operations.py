"""Restore the real genres: ``library.genres.repair.*`` (0.8.21; rulings dm
and dn).

* ``library.genres.repair.plan`` (read-only) plans every current file whose genre is junk
  (``junk_genres``), missing (``genre_repair_scope``) or a minority spelling (``genre_spelling``)
  with its proposed genre, its source and its evidence (``application/genre_repair``). The plan
  is kept under the app's data folder (``genre-repair/plan-<id>.json.gz``): ``plan_id`` pages
  through it again (``reasons``, ``sources``, ``limit``, ``offset``) without planning again.
* ``library.genres.repair.preview`` binds the plan's fillable rows (all, or those of ``reasons``,
  ``sources``, ``paths``, the first ``limit`` for a pilot) into a ``confirmation_id``: each row's
  record, path, size, modification time, current and proposed genre, source and evidence, and the
  settings the plan depends on. The bound rows are kept (``genre-repair/preview-<id>.json.gz``),
  so a paused or interrupted run resumes with the same confirmation. It reports the counts by
  reason and source, a sample per source (MusicBrainz rows name their release), the backups'
  size and the recovery folder's capacity.
* ``library.genres.repair.execute`` writes the bound rows in batches (``batch_size``, 1-256): a
  file whose bytes, size, modification time or genre changed since the preview is skipped
  (``changed_since_preview``; ``already_repaired`` only with an exact matching repair receipt),
  every other value is the file's own, read again, and only the genre changes, through the
  metadata transaction (one approved ``genre-repair`` decision per file, journal, verified backup
  kept under ``frames_only_backup`` = ``retain``, staged copy, verification, projection, Undo),
  a failing file isolated. Each batch is one Activity row; the written files are re-synchronized
  with Plex (``plex.check.resync``'s engine) when ``synchronize_plex``. It stops between batches
  (pause, cancel, a drain) and a resume continues with the same confirmation; a batch the recovery
  folder cannot hold stops the run (``recovery_capacity``).
* ``library.genres.repair.undo`` restores one batch (its ``undo`` operation id) from its backups.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final, cast
from uuid import uuid4

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from beatneat.application import genre_repair, run_capacity
from beatneat.application.album_name_parts import album_namer
from beatneat.application.batch_reads import ordered_reads
from beatneat.application.bulk_metadata_mutation import (
    BulkMetadataMutationError,
    BulkMetadataMutationExecutor,
)
from beatneat.application.exact_edition import discogs_release_track_position
from beatneat.application.external_edits import external_edit
from beatneat.application.field_policies import operation_refusal, refusal_message
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.genre_hierarchy_audit import audit_genre_hierarchy, genre_order_hold
from beatneat.application.genre_policy import forget_spellings, genre_policy
from beatneat.application.genre_style_evidence import (
    ReviewedStyleName,
    StyleReview,
    StyleTrack,
    exact_discogs_style_editions,
    review_style_names,
    style_track,
)
from beatneat.application.genre_taxonomy import bundled_genre_taxonomy
from beatneat.application.library_boundaries import (
    available_mutation_roots,
    containing_mutation_root,
)
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    capture_source_identity,
    receipt_from_event,
)
from beatneat.application.mutation_plan import SourceIdentity, keep_artist_list_version
from beatneat.application.over_long_paths import PLEX_NOTE as OVER_LONG_PLEX_NOTE
from beatneat.application.over_long_paths import (
    REASON_MESSAGES,
    KeptPathRefused,
    RootIndex,
    classify_current_path,
    containing_root,
    free_fitting_target,
    kept_write_target,
    naming_metadata,
    over_long_policy,
    renamed_to_fit_rows,
    write_target,
)
from beatneat.application.path_readiness import (
    filename_limits,
    settings_backup_root,
    settings_max_path,
)
from beatneat.application.playlists_left import playlists_left_in
from beatneat.application.provider_runtime import (
    create_discogs_release_gateway,
    create_lastfm_top_tags_gateway,
)
from beatneat.application.taken_names import FILENAME_PREVIEW_CHANGED, TakenNames
from beatneat.application.tool_run_activity import record_left_out
from beatneat.application.write_readiness import (
    planned_path_refusal,
    stored_integrity,
    write_refusal,
)
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.audio.media import inspect_media
from beatneat.automation.isolated_writes import (
    IsolatedMetadataWriter,
    WriteOutcome,
    no_move_scope,
    stop_document,
)
from beatneat.automation.plex_split_merge import (
    FolderSyncGate,
    folder_batches,
    merge_split_albums_after_writes,
)
from beatneat.config import UserSettings
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.genre_repair_repository import (
    GENRE_REPAIR_CANDIDATE_PREFIX,
    genre_repair_decision_ids,
    latest_genre_repair_decision,
    record_genre_repair_decision,
)
from beatneat.db.inventory_scope import library_filter, normalize_path
from beatneat.db.left_out_files import left_out_files
from beatneat.db.repositories import RootRepository
from beatneat.domain.genre_hierarchy import HIERARCHY_REASON, HIERARCHY_SOURCE
from beatneat.domain.genre_policy import GenrePolicy, compact_genre, genre_key
from beatneat.domain.genre_restore import REASON_LABELS, SOURCE_LABELS
from beatneat.domain.genre_values import MAX_GENRE_NAME_LENGTH
from beatneat.domain.library import InventoryFilter
from beatneat.domain.naming import NamingError, with_visible_filename
from beatneat.providers import lastfm_credit
from beatneat.providers.discogs_release import DISCOGS_RELEASE_LOOKUP_ERRORS
from beatneat.providers.lastfm_top_tags import (
    LASTFM_TAGS_ATTRIBUTION_HOLD,
    lastfm_tags_attribution_ready,
)
from beatneat.providers.outgoing import LOOKUPS_OFF
from beatneat.ui.messages_review import RUN_HISTORY_UNDO

from .serialization import jsonable

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

SCHEMA: Final = "mp3-cleaner-genre-repair-v1"
MAX_BATCH: Final = 256
DEFAULT_BATCH: Final = 128
MAX_PAGE: Final = 1_000
DEFAULT_PAGE: Final = 200
SAMPLE_PER_SOURCE: Final = 8
KEEP_FILES: Final = 6
STYLE_EVIDENCE_AGE: Final = timedelta(hours=6)
_FOLDER: Final = "genre-repair"
UNDO_NOTE: Final = RUN_HISTORY_UNDO.text
PLEX_NOTE: Final = (
    "After each batch, re-synchronization scans the written files' folders in Plex so "
    "Plex reads the restored genres."
)


def keeps_genre_backups(settings: UserSettings) -> bool:
    return settings.frames_only_backup == "retain" or settings.backup_strategy == "full_file"


def _digest(value: object) -> str:
    text_value = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text_value.encode("ascii")).hexdigest()


def _same_genre(left: str | None, right: str | None) -> bool:
    a, b = compact_genre(left), compact_genre(right)
    return a == b


@dataclass(frozen=True, slots=True)
class GenreWritePlan:
    """One file of a batch: its own values with only the genre changed."""

    record_id: int
    path: Path
    size_bytes: int
    modified_time_ns: int
    library_root: Path
    values: ManagedID3Values
    target_relative: PureWindowsPath
    row: Mapping[str, Any]
    kind: str = "genre_only"

    def document(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "path": str(self.path),
            "current": self.row.get("current"),
            "genre": self.values.genre,
            "genres": list(
                self.values.genres or ([self.values.genre] if self.values.genre else [])
            ),
            "source": self.row.get("source"),
            "reason": self.row.get("reason"),
        }


class MirrorGenres:
    """MusicBrainz's genres from the configured mirror (never the public service: one request a
    second would take a day for the library)."""

    def __init__(self, service: AutomationService, settings: UserSettings) -> None:
        from beatneat.application.provider_runtime import (
            TransactionalProviderCache,
            musicbrainz_fixed_id_cache_days,
            musicbrainz_http_client,
            musicbrainz_web_service,
        )
        from beatneat.providers.http import RetryPolicy
        from beatneat.providers.musicbrainz import MusicBrainzGateway

        factory = service.session_factory
        self._gateway = MusicBrainzGateway(
            http_client=musicbrainz_http_client(
                settings, factory, retry_policy=RetryPolicy(max_attempts=1)
            ),
            cache=TransactionalProviderCache(factory),
            now=lambda: datetime.now(UTC),
            cache_days=settings.cache_ttl_days,
            fixed_id_cache_days=musicbrainz_fixed_id_cache_days(settings),
            base_url=musicbrainz_web_service(settings).base_url,
            browse_time_limit_seconds=float(settings.musicbrainz_browse_time_limit_seconds),
        )
        self.failures = 0

    def recording_genres(self, recording_id: str) -> tuple[str, ...] | None:
        try:
            return tuple(self._gateway.recording(recording_id).genres)
        except Exception:
            self.failures += 1
            return None

    def release_group_genres(self, release_group_id: str) -> tuple[str, ...] | None:
        try:
            return self._gateway.release_group_genres(release_group_id)
        except Exception:
            self.failures += 1
            return None


class GenreRepairOperations:
    """Plan, preview, execute and undo the genre repair (see the module)."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    # -- storage ---------------------------------------------------------------------------------

    def _folder(self) -> Path:
        folder = Path(self._service.paths.data_dir) / _FOLDER
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def _store(self, kind: str, identifier: str, document: Mapping[str, Any]) -> Path:
        folder = self._folder()
        target = folder / f"{kind}-{identifier}.json.gz"
        staging = folder / f".{kind}-{identifier}.{uuid4().hex}.tmp"
        payload = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        with gzip.open(staging, "wb") as handle:
            handle.write(payload.encode("ascii"))
        os.replace(staging, target)
        kept = sorted(
            folder.glob(f"{kind}-*.json.gz"), key=lambda item: item.stat().st_mtime, reverse=True
        )
        for old in kept[KEEP_FILES:]:
            if old != target:
                old.unlink(missing_ok=True)  # the tool's own plan files, not user data
        return target

    def _load(self, kind: str, identifier: str) -> dict[str, Any]:
        clean = str(identifier).strip().lower()
        if len(clean) not in (32, 64) or any(char not in "0123456789abcdef" for char in clean):
            raise ValueError(f"A {kind} id is the hexadecimal id a genre repair {kind} returned.")
        path = self._folder() / f"{kind}-{clean}.json.gz"
        if not path.is_file():
            raise ValueError(
                f"No genre repair {kind} {clean} is kept (plans and previews are kept until "
                f"{KEEP_FILES} newer ones replace them); plan or preview again."
            )
        with gzip.open(path, "rb") as handle:
            document = json.loads(handle.read().decode("ascii"))
        if not isinstance(document, dict) or document.get("schema") != SCHEMA:
            raise ValueError(f"The kept genre repair {kind} is not readable; plan again.")
        return document

    def review_discogs_styles(self, path: Path) -> dict[str, Any]:
        """Return fresh, linked styles for a single track and keep them in memory."""
        review = self._discogs_style_review(path, self._service._settings())
        return {
            "path": review.track.path,
            "release_url": review.release_url,
            "attribution": "Data provided by Discogs",
            "styles": [jsonable(style) for style in review.styles],
            "expires_at": (review.retrieved_at + STYLE_EVIDENCE_AGE).isoformat()
            if review.retrieved_at
            else None,
            "message": review.message,
        }

    def review_lastfm_tags(self, path: Path, scope: str) -> dict[str, Any]:
        """Use one saved track's names for an explicit, attributed evidence lookup."""
        if not lastfm_tags_attribution_ready():
            raise ValueError(LASTFM_TAGS_ATTRIBUTION_HOLD)
        settings = self._service._settings()
        if not settings.genre_lastfm_tags:
            raise ValueError("Enable Last.fm genre evidence in Settings before looking up tags.")
        if not settings.online_lookup_enabled:
            raise ValueError("Enable online lookups in Network privacy before using Last.fm.")
        if scope not in {"album", "artist"}:
            raise ValueError("Choose album or artist for the Last.fm lookup.")
        library_scope = self._genre_scope()
        with self._service.session_factory() as session:
            track = style_track(session, path, library_scope)
            if track is None:
                raise ValueError("Choose a current track from a saved library root.")
            policy = genre_policy(session, settings)
        album = (track.album or "").strip() if scope == "album" else None
        credited_album_artist = (track.album_artist or "").strip() if album is not None else ""
        artist = credited_album_artist or (track.artist or "").strip()
        if artist in {"", ".", ".."} or album in {"", ".", ".."}:
            raise ValueError("The track needs an artist and, for an album lookup, an album title.")
        if album is not None and artist.casefold() == "various artists":
            raise ValueError("Choose a track with a named album artist for an album lookup.")
        result = create_lastfm_top_tags_gateway(settings, self._service.session_factory).lookup(
            artist=artist, album=album
        )
        styles = self._review_style_names(
            tuple(tag.name for tag in result.tags), track, policy, settings
        )
        source_url = lastfm_credit.music_page(artist, album)
        return {
            "path": track.path,
            "scope": scope,
            "source_url": source_url,
            **lastfm_credit.document(source_url),
            "tags": [
                {
                    "name": tag.name,
                    "weighted_count": tag.weighted_count,
                    "genre": style.genre,
                    "note": style.note,
                }
                for tag, style in zip(result.tags, styles, strict=True)
            ],
            "message": "" if result.tags else "Last.fm returned no tags for this lookup.",
        }

    def _discogs_style_review(
        self, path: Path, settings: UserSettings, *, is_cancelled: Callable[[], bool] | None = None
    ) -> StyleReview:
        if not settings.genre_discogs_styles:
            raise ValueError(
                "Enable Offer genres from Discogs styles in Settings to look up styles."
            )
        if not settings.discogs_search_enabled:
            raise ValueError("Enable Discogs search in Settings to look up styles.")
        if not settings.online_lookup_enabled:
            raise ValueError(LOOKUPS_OFF)
        scope = self._genre_scope()
        with self._service.session_factory() as session:
            track = style_track(session, path, scope)
            if track is None:
                raise ValueError("Choose a current track from a saved library root.")
            proofs = exact_discogs_style_editions(session, (track.record_id,)).get(
                track.record_id, ()
            )
            release_ids = {proof.release_id for proof in proofs}
            if len(release_ids) != 1:
                message = (
                    "Exact Discogs release proofs disagree for this track."
                    if release_ids
                    else "This track needs an exact Discogs release match."
                )
                return StyleReview(track, message)
            policy = genre_policy(session, settings)
        release_id = next(iter(release_ids))
        release_url = proofs[0].source_url
        if not track.title or not track.artist or not track.duration:
            return StyleReview(
                track,
                "The exact track match needs a title, artist and length.",
                release_url=release_url,
            )
        try:
            gateway = create_discogs_release_gateway(
                self._service.session_factory, settings, service="discogs_styles"
            )
            release = gateway.release_with_styles(release_id, is_cancelled=is_cancelled)
        except DISCOGS_RELEASE_LOOKUP_ERRORS:
            release = None
        if (
            release is None
            or release.release_id != release_id
            or release.from_cache
            or not release.source_edition_tracklist_verified
            or not _style_evidence_is_fresh(release.retrieved_at)
            or discogs_release_track_position(track.title, track.artist, track.duration, release)
            is None
        ):
            return StyleReview(
                track,
                "Discogs could not confirm fresh style evidence for this track.",
                release_url=release_url,
            )
        allowed = self._review_style_names(release.styles, track, policy, settings)
        return StyleReview(
            track,
            "" if allowed else "Discogs lists no styles for this release.",
            release_id=release_id,
            release_url=release_url,
            proof_ids=tuple(proof.evidence_id for proof in proofs),
            retrieved_at=release.retrieved_at,
            styles=allowed,
        )

    def _review_style_names(
        self,
        styles: tuple[str, ...],
        track: StyleTrack,
        policy: GenrePolicy,
        settings: UserSettings,
    ) -> tuple[ReviewedStyleName, ...]:
        names = review_style_names(
            styles,
            track.genres,
            bundled_genre_taxonomy().hierarchy,
            policy,
            album=track.album,
            title=track.title,
        )
        allowed: list[ReviewedStyleName] = []
        for name in names:
            if name.genre is not None:
                current = track.genres or ()
                decision = operation_refusal(
                    settings,
                    {"genre": "; ".join(current) or None},
                    {"genre": "; ".join((*current, name.genre))},
                )
                if decision is not None:
                    name = ReviewedStyleName(name.style, None, refusal_message(decision))
            allowed.append(name)
        return tuple(allowed)

    # -- plan ------------------------------------------------------------------------------------

    def plan(
        self,
        *,
        plan_id: str | None = None,
        paths: Sequence[Path] | None = None,
        reasons: Sequence[str] | None = None,
        sources: Sequence[str] | None = None,
        limit: int = DEFAULT_PAGE,
        offset: int = 0,
        compare_sources: bool = False,
        compare_hierarchy: bool = False,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
        groups: bool = False,
        group: str | None = None,
    ) -> dict[str, Any]:
        """``library.genres.repair.plan`` (read-only; see the module).

        0.9.9, for the desktop's page only: ``groups`` adds what each group of the plan holds,
        and ``group`` reads one group's page of a kept plan (without measuring the recovery
        folder again)."""

        if not 1 <= limit <= MAX_PAGE or offset < 0:
            raise ValueError(f"A genre repair page holds 1-{MAX_PAGE} rows.")
        if group is not None and plan_id is None:
            raise ValueError("Name the plan whose group to read.")
        if plan_id is not None:
            document = self._load("plan", plan_id)
        elif compare_hierarchy:
            if compare_sources:
                raise ValueError("Choose either genre order or restoration sources for the audit.")
            document = self._new_hierarchy_plan(
                paths=paths, is_cancelled=is_cancelled, progress=progress
            )
        else:
            document = self._new_plan(
                paths=paths,
                compare_sources=compare_sources,
                is_cancelled=is_cancelled,
                progress=progress,
            )
        rows = cast(list[dict[str, Any]], document["rows"])
        total, page = genre_repair.page(
            rows, reasons=reasons, sources=sources, group=group, limit=limit, offset=offset
        )
        writable = [row for row in rows if row.get("proposed") and not row.get("held")]
        labels = {"sources": SOURCE_LABELS, "reasons": REASON_LABELS}
        if document.get("kind") == "hierarchy":
            labels = {"sources": HIERARCHY_SOURCE, "reasons": HIERARCHY_REASON}
        return {
            **({"kind": "hierarchy"} if document.get("kind") == "hierarchy" else {}),
            **({"groups": genre_repair.groups(rows)} if groups else {}),
            "recovery": None if group is not None else self._recovery(writable),
            "plan_id": document["plan_id"],
            "created_at": document["created_at"],
            "status": "stopped" if document.get("stopped") else "planned",
            "counts": document["counts"],
            "samples": document["samples"],
            "settings": document["settings"],
            "timings": document.get("timings", {}),
            "stats": document.get("stats", {}),
            "disagreements": document.get("disagreements"),
            "labels": labels,
            "rows_total": total,
            "rows": page,
            "limit": limit,
            "offset": offset,
        }

    def _new_plan(
        self,
        *,
        paths: Sequence[Path] | None,
        compare_sources: bool,
        is_cancelled: Callable[[], bool] | None,
        progress: Callable[[int, int, str], None] | None,
        records_only: bool = False,
    ) -> dict[str, Any]:
        service = self._service
        settings = service._settings()
        lookup = (
            MirrorGenres(service, settings)
            if not records_only and settings.musicbrainz_mirror_url and settings.musicbrainz_enabled
            else None
        )
        plan = genre_repair.plan_genre_repair(
            service.session_factory,
            settings,
            paths=None if paths is None else [str(_absolute(path)) for path in paths],
            lookup=lookup,
            compare_sources=compare_sources,
            is_cancelled=is_cancelled,
            progress=progress,
            records_only=records_only,
        )
        rows = [row.document(considered=compare_sources) for row in plan.rows]
        with service.session_factory() as session:
            policy = genre_policy(session, settings)
        body = {
            "schema": SCHEMA,
            "settings": plan.settings,
            "rows": rows,
            "stopped": plan.stopped,
        }
        if records_only:
            body["records_only"] = True
        plan_id = _digest(body)[:32]
        document = {
            **body,
            "plan_id": plan_id,
            "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "counts": plan.counts(),
            "samples": plan.samples(SAMPLE_PER_SOURCE),
            "timings": plan.timings,
            "stats": {
                **plan.stats,
                "mirror_lookup_failures": 0 if lookup is None else lookup.failures,
                "mirror_lookups_enabled": lookup is not None,
            },
            "disagreements": (
                genre_repair.disagreements(plan, policy) if compare_sources else None
            ),
        }
        self._store("plan", plan_id, document)
        return document

    def _new_hierarchy_plan(
        self,
        *,
        paths: Sequence[Path] | None,
        is_cancelled: Callable[[], bool] | None,
        progress: Callable[[int, int, str], None] | None,
    ) -> dict[str, Any]:
        service = self._service
        settings = service._settings()
        if settings.genre_hierarchy != "prefer_specific":
            raise ValueError("Enable the genre order setting before running this audit.")
        with service.session_factory() as session:
            policy = genre_policy(session, settings)
            named = None if paths is None else [str(_absolute(path)) for path in paths]
            files_unread = genre_repair.unread_files(session, named)
            left_out = left_out_files(session, tracks=named)
        audit = audit_genre_hierarchy(
            service.session_factory,
            policy,
            self._genre_scope(),
            paths=paths,
            is_cancelled=is_cancelled,
            progress=progress,
        )
        plan = genre_repair.GenreRepairPlan(
            rows=[
                genre_repair.PlanRow(
                    genre_repair.RepairTarget(
                        row.record_id,
                        row.path,
                        row.size_bytes,
                        row.modified_time_ns,
                        row.current[0],
                        "hierarchy",
                        genres=row.current,
                    ),
                    row.proposed[0],
                    "musicbrainz_hierarchy",
                    evidence={
                        "kind": "genre_hierarchy",
                        "snapshot": audit.snapshot,
                        "note": "The MusicBrainz tree places the more specific genres first.",
                    },
                    values=list(row.proposed),
                    held=row.hold,
                )
                for row in audit.findings
            ],
            settings=genre_repair.settings_snapshot(settings, policy),
            stats={
                "examined": audit.examined,
                "total": audit.total,
                "read_required": audit.unread,
                "unwritable": audit.unwritable,
                "files_unread": files_unread,
                **left_out.document(),
                "taxonomy_snapshot": audit.snapshot,
                "taxonomy_sha256": audit.taxonomy_sha256,
            },
            stopped=audit.stopped,
        )
        body = {
            "schema": SCHEMA,
            "kind": "hierarchy",
            "settings": plan.settings,
            "rows": [row.document() for row in plan.rows],
            "stopped": plan.stopped,
            "stats": plan.stats,
        }
        plan_id = _digest(body)[:32]
        document = {
            **body,
            "plan_id": plan_id,
            "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "counts": plan.counts(),
            "samples": plan.samples(SAMPLE_PER_SOURCE),
            "disagreements": None,
        }
        self._store("plan", plan_id, document)
        return document

    def _genre_scope(self) -> InventoryFilter:
        with self._service.session_factory() as session:
            return library_filter(session)

    def _new_discogs_style_plan(
        self,
        path: Path,
        genre: str,
        settings: UserSettings,
        *,
        is_cancelled: Callable[[], bool] | None,
    ) -> dict[str, Any]:
        review = self._discogs_style_review(path, settings, is_cancelled=is_cancelled)
        track = review.track
        if (
            track.genres is None
            or review.release_id is None
            or review.retrieved_at is None
            or all(item.genre != genre for item in review.styles)
        ):
            raise ValueError("This MusicBrainz genre is no longer available to add.")
        taxonomy = bundled_genre_taxonomy()
        with self._service.session_factory() as session:
            policy = genre_policy(session, settings)
        row = genre_repair.PlanRow(
            genre_repair.RepairTarget(
                track.record_id,
                track.path,
                track.size_bytes,
                track.modified_time_ns,
                track.genres[0] if track.genres else None,
                "discogs_style",
                genres=track.genres,
            ),
            genre,
            "discogs_styles",
            evidence={
                "source_url": review.release_url,
                "note": "A style on the exact Discogs release matches this MusicBrainz genre.",
                "local_title": track.title,
                "local_artist": track.artist,
            },
            values=[*track.genres, genre],
        ).document()
        body = {
            "schema": SCHEMA,
            "kind": "discogs_style",
            "settings": genre_repair.settings_snapshot(settings, policy),
            "rows": [row],
            "style_edition": {
                "release_id": review.release_id,
                "proof_ids": list(review.proof_ids),
                "retrieved_at": review.retrieved_at.isoformat(),
            },
            "taxonomy_sha256": taxonomy.sha256,
        }
        return {**body, "plan_id": _digest(body)[:32], "counts": {"no_source": 0}}

    # -- preview ---------------------------------------------------------------------------------

    def preview(
        self,
        *,
        plan_id: str | None = None,
        paths: Sequence[Path] | None = None,
        reasons: Sequence[str] | None = None,
        sources: Sequence[str] | None = None,
        limit: int | None = None,
        genre_choices: Mapping[str, Sequence[str]] | None = None,
        discogs_style: str | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
        records_only: bool = False,
        every_row: bool = False,
    ) -> dict[str, Any]:
        """``library.genres.repair.preview`` (changes no file; see the module).

        ``genre_choices`` (0.8.36 part LM, the pre-review's picks): per record id, the genres
        to write instead of the row's own, in order: each one of the row's values or choices.
        ``every_row`` (0.9.9, desktop only): ``samples`` and ``renamed_to_fit`` name every file,
        for a question about changes that nothing can undo.
        """

        if limit is not None and limit < 1:
            raise ValueError("limit is at least 1.")
        service = self._service
        settings = service._settings()
        if records_only and (not paths or plan_id is not None):
            raise ValueError("Name the exact files for a new preview using stored evidence.")
        if records_only and settings.frames_only_backup != "retain":
            raise ValueError("Choose to retain backups in Safety settings for this repair.")
        if discogs_style is not None:
            if (
                paths is None
                or len(paths) != 1
                or plan_id is not None
                or genre_choices
                or records_only
                or not discogs_style.strip()
                or len(discogs_style) > MAX_GENRE_NAME_LENGTH
            ):
                raise ValueError("Choose one exact track and one MusicBrainz genre to add.")
            document = self._new_discogs_style_plan(
                _absolute(paths[0]), discogs_style, settings, is_cancelled=is_cancelled
            )
        else:
            document = (
                self._load("plan", plan_id)
                if plan_id is not None
                else self._new_plan(
                    paths=paths,
                    compare_sources=False,
                    is_cancelled=is_cancelled,
                    progress=progress,
                    records_only=records_only,
                )
            )
        hierarchy = document.get("kind") == "hierarchy"
        reviewed_edit = hierarchy or discogs_style is not None
        taxonomy_sha256 = None
        backup_root = settings_backup_root(settings)
        if hierarchy:
            reviewed_body = {key: document[key] for key in _HIERARCHY_PLAN_FIELDS}
            if str(plan_id).strip().lower() != _digest(reviewed_body)[:32]:
                raise ValueError("The saved genre order audit changed. Run the audit again.")
            if document.get("stopped") or settings.genre_hierarchy != "prefer_specific":
                raise ValueError("Enable the genre order setting and finish the audit first.")
            taxonomy_sha256 = bundled_genre_taxonomy().sha256
            if taxonomy_sha256 != document["stats"].get("taxonomy_sha256"):
                raise ValueError("The genre tree changed. Run the audit again.")
            if genre_choices:
                raise ValueError("Genre order keeps all existing genres in the audited list.")
        if discogs_style is not None:
            taxonomy_sha256 = document["taxonomy_sha256"]
        if reviewed_edit and (backup_root is None or settings.frames_only_backup != "retain"):
            raise ValueError("Choose a backup directory and retain backups in Safety settings.")
        with service.session_factory() as session:
            policy = genre_policy(session, settings)
        current = genre_repair.settings_snapshot(settings, policy)
        if _comparable(current) != _comparable(document["settings"]):
            raise ValueError(
                "The 'Save each song artist separately' option or the genre settings changed "
                "since this plan was made. Plan again before the preview."
            )
        wanted = (
            None if paths is None else {os.path.normcase(str(_absolute(path))) for path in paths}
        )
        rows = [
            row
            for row in cast(list[dict[str, Any]], document["rows"])
            if row.get("proposed")
            and not row.get("held")
            and (not reasons or row["reason"] in reasons)
            and (not sources or row["source"] in sources)
            and (wanted is None or os.path.normcase(str(row["path"])) in wanted)
        ]
        if limit is not None:
            rows = rows[:limit]
        rows = _with_choices(rows, genre_choices, several=settings.genre_values == "multiple")
        stale = set() if reviewed_edit else self._stale_rows(rows)
        # 0.8.x (unreleased; over_long_paths): every path a write could not keep is flagged
        # now, never discovered at batch 126: an over-long one is renamed to fit (shorten) or
        # left out (skip); an unsafe or hidden one is left out with its reason.
        path_skipped, renamed_to_fit = self._path_flags(
            [row for row in rows if int(row["record_id"]) not in stale],
            settings,
            keep_paths=reviewed_edit,
        )
        if records_only and renamed_to_fit:
            raise ValueError("A named file would have to be renamed. Open Genres to review it.")
        left_out = {int(item["record_id"]) for item in path_skipped}
        bound: list[dict[str, Any]] = [
            {key: row.get(key) for key in _BOUND_FIELDS}
            for row in rows
            if int(row["record_id"]) not in stale and int(row["record_id"]) not in left_out
        ]
        # Keep the exact proposed path inside the confirmation, including its number.
        if renamed_to_fit:
            targets = {item["record_id"]: item["target_path"] for item in renamed_to_fit}
            for row in bound:
                if (planned := targets.get(int(row["record_id"]))) is not None:
                    row["reviewed_target"] = planned
        hierarchy_held: list[dict[str, Any]] = []
        if hierarchy:
            bound, hierarchy_held = self._bind_hierarchy_rows(
                bound, settings, policy, is_cancelled=is_cancelled, progress=progress
            )
        elif discogs_style is not None and bound:
            row = bound[0]
            identity = _capture_reviewed_genres(row, policy)
            if identity is None or (is_cancelled is not None and is_cancelled()):
                raise ValueError(
                    "The selected track changed. Refresh Review before adding this genre."
                )
            bound = [{**row, "source_identity": jsonable(identity)}]
        elif bound:
            # A tag edit can keep both the length and the timestamp. Bind the
            # bytes here, not when the writer first sees a confirmed row.
            with closing(
                ordered_reads(_genre_source, bound, thread_name_prefix="genre-preview")
            ) as checks:
                for index, (row, source) in enumerate(zip(bound, checks, strict=True), 1):
                    if is_cancelled is not None and is_cancelled():
                        bound = []
                        break
                    if source is None:
                        stale.add(int(row["record_id"]))
                    else:
                        row["source_identity"] = jsonable(source)
                    if progress is not None and (index % 32 == 0 or index == len(bound)):
                        progress(index, len(bound), Path(row["path"]).name)
            bound = [row for row in bound if "source_identity" in row]
            renamed_to_fit = [item for item in renamed_to_fit if item["record_id"] not in stale]
        body = {
            "schema": SCHEMA,
            "plan_id": document["plan_id"],
            "settings": document["settings"],
            "rows": bound,
        }
        if records_only or reviewed_edit:
            body.update(keep_paths=True, genre_multi_value_format=settings.genre_multi_value_format)
        if reviewed_edit:
            body.update(
                kind=document["kind"],
                taxonomy_sha256=taxonomy_sha256,
                backup_root=str(backup_root),
                field_policy_genre=settings.field_policy_genre,
            )
        if discogs_style is not None:
            body["style_edition"] = document["style_edition"]
        confirmation_id = _digest(body) if bound else None
        planned_bytes = sum(int(row["size_bytes"]) for row in bound)
        capacity = (
            service._recovery_capacity(
                backup_root,
                planned_file_count=len(bound),
                planned_bytes=planned_bytes,
                reserve=False,
            )
            if backup_root is not None and bound
            else None
        )
        room = run_capacity.proposal(backup_root, capacity) if backup_root and capacity else None
        if room:
            body["room"] = room
            confirmation_id = _digest(body)
        if confirmation_id is not None:
            # A new preview of a restored file must not revive its discarded plan.
            if (self._folder() / f"left-out-{confirmation_id}.json.gz").is_file():
                body["new_preview"] = uuid4().hex
                confirmation_id = _digest(body)
            self._store(
                "preview",
                confirmation_id,
                {**body, "created_at": datetime.now(UTC).isoformat(timespec="seconds")},
            )
        by_reason = Counter(str(row["reason"]) for row in bound)
        by_source = Counter(str(row["source"]) for row in bound)
        samples: dict[str, list[dict[str, Any]]] = {}
        for row in bound:
            bucket = samples.setdefault(str(row["source"]), [])
            if every_row or records_only or len(bucket) < SAMPLE_PER_SOURCE:
                bucket.append(
                    row
                    if reviewed_edit
                    else {k: v for k, v in row.items() if k != "source_identity"}
                )
        return {
            **(
                {
                    "kind": "hierarchy",
                    "hierarchy_held": hierarchy_held[:500],
                    "hierarchy_held_count": len(hierarchy_held),
                }
                if hierarchy
                else {}
            ),
            **({"kind": "discogs_style"} if discogs_style is not None else {}),
            "recovery": self._recovery(bound),
            **run_capacity.confirmation_fields(confirmation_id, room),
            "preview_id": confirmation_id,
            "plan_id": document["plan_id"],
            "file_count": len(bound),
            "by_reason": dict(sorted(by_reason.items())),
            "by_source": dict(sorted(by_source.items())),
            "proposed_genres": dict(Counter(str(row["proposed"]) for row in bound).most_common(25)),
            # 0.8.36 part LM: files written with several genres, and in which form.
            "several_genres": sum(1 for row in bound if len(row.get("values") or ()) > 1),
            "genre_multi_value_format": settings.genre_multi_value_format,
            "samples": samples,
            "changed_since_plan": len(stale),
            "no_source": int(document["counts"].get("no_source", 0)),
            "backup_bytes": planned_bytes,
            "backup_root": None if backup_root is None else str(backup_root),
            "recovery_capacity": None if capacity is None else jsonable(capacity),
            "fields_written": ["genre"],
            "labels": {
                "sources": HIERARCHY_SOURCE
                if hierarchy
                else (
                    {"discogs_styles": "Discogs style match"}
                    if discogs_style is not None
                    else SOURCE_LABELS
                ),
                "reasons": HIERARCHY_REASON
                if hierarchy
                else (
                    {"discogs_style": "MusicBrainz genre supported by Discogs"}
                    if discogs_style is not None
                    else REASON_LABELS
                ),
            },
            "undo": {"available": True, "note": UNDO_NOTE},
            "plex_note": None if settings.plex_sync_mode == "prepare" else PLEX_NOTE,
            "plex_sync_mode": settings.plex_sync_mode,
            # 0.8.x (unreleased; over_long_paths): the files whose path is too long to keep,
            # renamed to fit as part of their genre write (shorten) or left out (skip), and the
            # files left out for an unsafe or hidden path; none of them is found mid-run.
            "over_long_paths": over_long_policy(settings),
            "renamed_to_fit": renamed_to_fit if every_row else renamed_to_fit[:500],
            "renamed_to_fit_count": len(renamed_to_fit),
            "path_skipped": path_skipped[:500],
            "path_skipped_count": len(path_skipped),
            "rename_note": OVER_LONG_PLEX_NOTE if renamed_to_fit else None,
        }

    def _bind_hierarchy_rows(
        self,
        rows: list[dict[str, Any]],
        settings: UserSettings,
        policy: GenrePolicy,
        *,
        is_cancelled: Callable[[], bool] | None,
        progress: Callable[[int, int, str], None] | None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        if not rows:
            return [], []
        audit = audit_genre_hierarchy(
            self._service.session_factory,
            policy,
            self._genre_scope(),
            paths=[Path(str(row["path"])) for row in rows],
            is_cancelled=is_cancelled,
        )
        if audit.stopped:
            return [], []
        current = {finding.record_id: finding for finding in audit.findings}
        eligible: list[dict[str, Any]] = []
        held: list[dict[str, Any]] = []
        for row in rows:
            finding = current.get(int(row["record_id"]))
            if (
                finding is None
                or finding.hold is not None
                or finding.path != row["path"]
                or finding.size_bytes != row["size_bytes"]
                or finding.modified_time_ns != row["modified_time_ns"]
                or list(finding.current) != row["current_genres"]
                or list(finding.proposed) != row["values"]
                or finding.proposed[0] != row["proposed"]
            ):
                held.append({"path": row["path"], "message": "The track changed since the audit."})
                continue
            decision = operation_refusal(
                settings,
                {"genre": "; ".join(finding.current)},
                {"genre": "; ".join(finding.proposed)},
            )
            if decision is not None:
                held.append({"path": row["path"], "message": refusal_message(decision)})
            else:
                eligible.append(row)

        bound: list[dict[str, Any]] = []
        with closing(
            ordered_reads(
                lambda row: _capture_reviewed_genres(row, policy),
                eligible,
                thread_name_prefix="genre-order-preview",
            )
        ) as checks:
            for index, (row, identity) in enumerate(zip(eligible, checks, strict=True), start=1):
                if is_cancelled is not None and is_cancelled():
                    return [], held
                if identity is None:
                    held.append(
                        {
                            "path": row["path"],
                            "message": "The file's exact genre list could not be verified.",
                        }
                    )
                else:
                    bound.append({**row, "source_identity": jsonable(identity)})
                if progress is not None:
                    progress(index, len(eligible), "binding genre order changes")
        return bound, held

    def _path_flags(
        self, rows: Sequence[Mapping[str, Any]], settings: UserSettings, *, keep_paths: bool = False
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """The rows whose path a genre-only write could not keep (0.8.x, unreleased).

        Returns the rows left out (``skip``, or an unsafe or hidden path: path, reason,
        message, length, limit) and the rows renamed to fit (``shorten``: path, the expected
        target from the Library's tags, old and new name). The same rules as the write
        (``over_long_paths.classify_current_path``); string checks only, then the tags of the
        few over-long rows.
        """

        factory = self._service.session_factory
        with factory() as session:
            roots = RootIndex.of(
                available_mutation_roots(RootRepository(session).list_roots(), settings)
            )
        policy = over_long_policy(settings)
        skipped: list[dict[str, Any]] = []
        to_fit: list[tuple[Mapping[str, Any], Path, int, int]] = []
        for row in rows:
            outcome = classify_current_path(str(row["path"]), roots, settings)
            if outcome is None:
                continue
            reason, length, limit = outcome
            if reason == "path_too_long" and policy == "shorten" and not keep_paths:
                root = containing_root(str(row["path"]), roots)
                if root is not None:
                    to_fit.append((row, root, length, limit))
                    continue
            skipped.append(
                {
                    "record_id": int(row["record_id"]),
                    "path": str(row["path"]),
                    "reason": reason,
                    "message": REASON_MESSAGES.get(reason, reason),
                    "length": length,
                    "limit": limit,
                }
            )
        renamed: list[dict[str, Any]] = []
        if not to_fit:
            return skipped, renamed
        record_ids = [int(row["record_id"]) for row, *_rest in to_fit]
        tags = self._inventory_tags(record_ids)
        shared = self._album_values(record_ids)
        names = TakenNames(factory, settings)
        for row, root, length, limit in to_fit:
            path = Path(str(row["path"]))
            values = tags.get(int(row["record_id"]), {})
            try:
                target = write_target(
                    source=path,
                    library_root=root,
                    mode="keep_current",
                    template=settings.naming_template,
                    metadata=naming_metadata(**values),
                    include_disc_when_single=settings.include_disc_when_single,
                    limits=filename_limits(settings, root),
                    over_long="shorten",
                    album_names=album_namer(
                        factory,
                        source=path,
                        template=settings.naming_template,
                        library_root=root,
                        limits=filename_limits(settings, root),
                        date=shared.get(int(row["record_id"]), (None, None))[0],
                        genre=shared.get(int(row["record_id"]), (None, None))[1],
                    ),
                )
                target = free_fitting_target(
                    target,
                    source=path,
                    library_root=root,
                    limits=filename_limits(settings, root),
                    policy=names,
                )
            except (KeptPathRefused, NamingError, ValueError) as exc:
                skipped.append(
                    {
                        "record_id": int(row["record_id"]),
                        "path": str(path),
                        "reason": getattr(exc, "reason", "no_fitting_name"),
                        "message": str(exc) or REASON_MESSAGES["no_fitting_name"],
                        "length": length,
                        "limit": limit,
                    }
                )
                continue
            document = target.fit_document(root) or {}
            renamed.append({"record_id": int(row["record_id"]), **document, "limit": limit})
        return skipped, renamed

    def _inventory_tags(self, record_ids: Sequence[int]) -> dict[int, dict[str, Any]]:
        """The naming fields the Library holds for ``record_ids`` (read-only)."""

        found: dict[int, dict[str, Any]] = {}
        with self._service.session_factory() as session:
            for start in range(0, len(record_ids), 900):
                batch = list(record_ids[start : start + 900])
                for row in session.execute(
                    text(
                        "SELECT id, title, artist, album_artist, album, track_number, "
                        "track_total, disc_number, disc_total FROM inventory_records "
                        "WHERE id IN :ids"
                    ).bindparams(bindparam("ids", expanding=True)),
                    {"ids": batch},
                ):
                    found[int(row[0])] = {
                        "title": row[1],
                        "artist": row[2],
                        "album_artist": row[3],
                        "album": row[4],
                        "track_number": _position(row[5]),
                        "track_total": _position(row[6]),
                        "disc_number": _position(row[7]),
                        "disc_total": _position(row[8]),
                    }
        return found

    def _album_values(self, record_ids: Sequence[int]) -> dict[int, tuple[Any, str | None]]:
        """The date and genre the Library holds for ``record_ids`` (0.9.2, for their names)."""

        found: dict[int, tuple[Any, str | None]] = {}
        with self._service.session_factory() as session:
            for start in range(0, len(record_ids), 900):
                for row in session.execute(
                    text(
                        "SELECT id, coalesce(date, year), genre FROM inventory_records "
                        "WHERE id IN :ids"
                    ).bindparams(bindparam("ids", expanding=True)),
                    {"ids": list(record_ids[start : start + 900])},
                ):
                    found[int(row[0])] = (row[1], row[2])
        return found

    def _recovery(self, rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """What the rows' backups need in the recovery folder (the user's pre-review): the
        bytes needed, the folder's current use, its limit, the volume's free space, whether it
        fits, and how older backups could make room."""

        service = self._service
        settings = service._settings()
        root = settings_backup_root(settings)
        needed = sum(int(row["size_bytes"]) for row in rows)
        document: dict[str, Any] = {
            "files": len(rows),
            "backup_bytes_needed": needed,
            "backups_kept": keeps_genre_backups(settings),
            "undo_available": True,
            "folder": None if root is None else str(root),
            "make_room": (
                "Preview pruning older backups to see what would be removed for the "
                "chosen retention period. You can also preview clearing all backups. "
                "Removing a backup ends Undo for the write that used it."
            ),
        }
        if root is None or not rows:
            return document
        try:
            capacity = service._recovery_capacity(
                root, planned_file_count=len(rows), planned_bytes=needed, reserve=False
            )
        except Exception as error:  # an unreachable share: say so, never fail the plan
            document["error"] = f"{type(error).__name__}: {error}"[:300]
            return document
        document.update(
            {
                "folder_bytes_now": capacity.current_bytes,
                "folder_files_now": capacity.current_file_count,
                "limit_bytes": capacity.maximum_bytes,
                "limit_files": capacity.maximum_file_count,
                "volume_free_bytes": capacity.disk_free_bytes,
                "volume_total_bytes": capacity.disk_total_bytes,
                "projected_volume_free_bytes": capacity.projected_disk_free_bytes,
                "fits": capacity.allowed,
                "message": capacity.message,
            }
        )
        return document

    def _stale_rows(self, rows: Sequence[Mapping[str, Any]]) -> set[int]:
        """Rows whose inventory record moved, changed or is no longer current since the plan."""

        stale: set[int] = set()
        ids = [int(row["record_id"]) for row in rows]
        known: dict[int, tuple[str, int, int, str | None]] = {}
        with self._service.session_factory() as session:
            for start in range(0, len(ids), 900):
                batch = ids[start : start + 900]
                for record_id, path, size, mtime, genre in session.execute(
                    text(
                        "SELECT id, path, size_bytes, modified_time_ns, genre FROM "
                        "inventory_records WHERE status = 'ok' AND id IN :ids"
                    ).bindparams(bindparam("ids", expanding=True)),
                    {"ids": list(batch)},
                ):
                    known[int(record_id)] = (str(path), int(size), int(mtime), genre)
        for row in rows:
            record = known.get(int(row["record_id"]))
            if (
                record is None
                or os.path.normcase(record[0]) != os.path.normcase(str(row["path"]))
                or record[1] != int(row["size_bytes"])
                or record[2] != int(row["modified_time_ns"])
                or not _same_genre(record[3], row.get("current"))
            ):
                stale.add(int(row["record_id"]))
        return stale

    # -- execute ---------------------------------------------------------------------------------

    def execute(
        self,
        *,
        confirmation_id: str,
        batch_size: int = DEFAULT_BATCH,
        synchronize_plex: bool = True,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """``library.genres.repair.execute`` (writes genres; see the module)."""

        if not 1 <= batch_size <= MAX_BATCH:
            raise ValueError(f"batch_size is 1-{MAX_BATCH}.")
        service = self._service
        document = self._load("preview", confirmation_id)
        body = {key: document[key] for key in ("schema", "plan_id", "settings", "rows")}
        keep_paths = document.get("keep_paths") is True
        hierarchy = document.get("kind") == "hierarchy"
        style_addition = document.get("kind") == "discogs_style"
        reviewed_edit = hierarchy or style_addition
        if keep_paths:
            body.update(
                keep_paths=True, genre_multi_value_format=document["genre_multi_value_format"]
            )
        if reviewed_edit:
            body.update({key: document[key] for key in _REVIEWED_GENRE_CONFIRM_FIELDS})
        if style_addition:
            body["style_edition"] = document["style_edition"]
        if "room" in document:
            body["room"] = document["room"]
        if "new_preview" in document:
            body["new_preview"] = document["new_preview"]
        if _digest(body) != str(confirmation_id).strip().lower():
            raise ValueError("The kept preview does not match its confirmation id; preview again.")
        settings = service._settings()
        if keep_paths and (
            settings.genre_multi_value_format != body["genre_multi_value_format"]
            or settings.frames_only_backup != "retain"
        ):
            raise ValueError(
                "The genre format or backup settings changed. Preview the repair again."
            )
        with service.session_factory() as session:
            policy = genre_policy(session, settings)
        if _comparable(genre_repair.settings_snapshot(settings, policy)) != _comparable(
            document["settings"]
        ):
            raise ValueError(
                "The 'Save each song artist separately' option or the genre settings changed "
                "since the preview. Nothing was written. Plan and preview again."
            )
        backup_root = settings_backup_root(settings)
        if backup_root is None:
            raise ValueError("Choose a backup directory in Safety settings first.")
        if reviewed_edit and (
            not keep_paths
            or str(backup_root) != document["backup_root"]
            or settings.field_policy_genre != document["field_policy_genre"]
            or bundled_genre_taxonomy().sha256 != document["taxonomy_sha256"]
        ):
            raise ValueError(
                "The genre tree or its write settings changed. Preview the change again."
            )
        if hierarchy and settings.genre_hierarchy != "prefer_specific":
            raise ValueError("The genre order setting changed. Preview the order again.")
        rows = cast(list[dict[str, Any]], document["rows"])
        if style_addition:
            self._verify_discogs_style_preview(settings, rows, document["style_edition"])
        reviewed_sources = _reviewed_genre_sources(rows)
        total = len(rows)
        outcomes: Counter[str] = Counter()
        refused: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        batches: list[dict[str, Any]] = []
        stop_reason: str | None = None
        recovery_required = False
        message: str | None = None
        done = 0
        started = time.perf_counter()
        # 0.8.x (unreleased): the files an earlier segment of this run left out, by path. A
        # Continue never reopens a source mismatch. Other refusals may be transient.
        left_out = self._load_left_out(str(confirmation_id).strip().lower())
        newly_left_out: list[dict[str, Any]] = []
        renamed_to_fit: list[dict[str, Any]] = []
        # 0.8.x (unreleased; part Y9): batches never cut a folder, and a folder's Plex re-sync
        # waits until every file of it in this run is written or left out (Plex split a folder
        # re-synchronized half-written into several albums, e.g. Kitaro "Dream").
        plex_sync = (
            synchronize_plex and settings.plex_enabled and settings.plex_sync_mode != "prepare"
        )
        gate = FolderSyncGate(str(row["path"]) for row in rows)
        synced: list[Path] = []

        def updating_plex() -> None:
            if progress is not None:
                progress(done, total, "updating Plex")

        for index, chunk in enumerate(
            folder_batches(rows, batch_size, lambda row: str(row["path"])), start=1
        ):
            if is_cancelled is not None and is_cancelled():
                stop_reason = "stopped"
                break
            processed = [str(row["path"]) for row in chunk]
            if progress is not None:
                progress(done, total, f"batch {index}: reading {len(chunk)} files")
            chunk, earlier = _split_left_out(chunk, left_out)
            for item in earlier:
                outcomes[str(item["reason"])] += 1
                refused.append(item)
            done += len(earlier)
            plans, skipped = self._plan_batch(
                chunk, settings, backup_root, keep_paths=keep_paths, exact_genres=reviewed_edit
            )
            for item in skipped:
                outcomes[str(item["reason"])] += 1
                if item["reason"] not in {"already_repaired"}:
                    refused.append(item)
                    newly_left_out.append(item)
            done += len(chunk) - len(plans)
            if not plans:
                self._remember_left_out(str(confirmation_id), left_out, skipped)
                ready = gate.done(processed, ())
                if plex_sync and ready:
                    updating_plex()
                    self._plex_step(ready)
                    synced.extend(ready)
                continue
            with run_capacity.allowed_for_run(body.get("room")):
                capacity = service._recovery_capacity(
                    backup_root,
                    planned_file_count=len(plans),
                    planned_bytes=sum(plan.size_bytes for plan in plans),
                )
            if not capacity.allowed:
                stop_reason = "recovery_capacity"
                message = (
                    "The recovery folder cannot hold the next batch's backups; free space or "
                    "raise the limit, then resume."
                )
                break
            if progress is not None:
                progress(done, total, f"batch {index}: writing {len(plans)} files")
            try:
                writer = self._writer()
                batch_keys = [normalize_path(plan.path) for plan in plans]
                reviewed_batch = {key: reviewed_sources[key] for key in batch_keys}
                outcome = writer.write_isolating(
                    plans, backup_root, settings, None, reviewed_sources=reviewed_batch
                )
            except (MetadataMutationError, BulkMetadataMutationError) as exc:
                outcome = WriteOutcome(stop=stop_document(exc, recovery_required=False))
            written = outcome.written
            details = outcome.failure_details()
            recovery_required = recovery_required or bool(details["recovery_required"])
            batch_failed = cast(list[dict[str, Any]], details.get("failed_files", []) or [])
            for item in batch_failed:
                failed.append(item)
            newly_left_out.extend(batch_failed)
            self._remember_left_out(str(confirmation_id), left_out, [*skipped, *batch_failed])
            renamed_to_fit.extend(renamed_to_fit_rows(cast(list[dict[str, Any]], written["files"])))
            outcomes["written"] += len(written["files"])
            outcomes["failed"] += len(plans) - len(written["files"])
            done += len(plans)
            forget_spellings()
            bulk_id = written.get("bulk_operation_id")
            file_ids = list(written["file_operation_ids"])
            receipts = cast(list[dict[str, Any]], written["files"])
            batch: dict[str, Any] = {
                "index": index,
                "files": len(written["files"]),
                "written_at": datetime.now(UTC).isoformat(),
                "songs": [PureWindowsPath(item["target"]).name for item in receipts[:3]],
                "written_genres": {str(item["record_id"]): item["genres"] for item in receipts},
                "bulk_operation_id": bulk_id,
                "file_operation_ids": file_ids,
                "undo_operation_id": (
                    bulk_id if isinstance(bulk_id, str) and bulk_id else (file_ids or [None])[0]
                ),
                "message": None if outcome.stop is None else outcome.stop.get("message"),
            }
            ready = gate.done(processed, [str(item["target"]) for item in written["files"]])
            if plex_sync and ready:
                updating_plex()
                batch["plex"] = self._plex_step(ready)
                synced.extend(ready)
            if plex_sync and gate.deferred:
                # 0.8.x (part Y9): files of a folder whose other files a later batch writes.
                batch["plex_deferred"] = gate.deferred
            batches.append(batch)
            if progress is not None:
                progress(done, total, f"batch {batch['index']}: {batch['files']} written")
            if outcome.stop is not None and not written["files"]:
                stop_reason = "write_failed"
                message = str(outcome.stop.get("message") or "A batch could not be written.")
                break
        written_total = outcomes.get("written", 0)
        remaining = total - done
        # 0.8.x (part Y9): the files still held (a stop) are re-synchronized now, and the folders
        # this run wrote are checked for albums Plex split (plex_merge_split_albums_after_writes).
        plex_after: dict[str, Any] | None = None
        if plex_sync:
            held = gate.flush()
            if held:
                updating_plex()
                plex_after = {"held": self._plex_step(held)}
                synced.extend(held)
            if synced:
                updating_plex()
                plex_after = {
                    **(plex_after or {}),
                    "split_albums": merge_split_albums_after_writes(
                        service, synced, origin="library.genres.repair.execute"
                    ),
                }
        # 0.8.x (unreleased, migration 0086): one Activity row for the files this segment left
        # out, each with its reason (never a row for files an earlier segment reported).
        activity_operation_id = record_left_out(
            service.session_factory, tool="Genre repair", items=newly_left_out
        )
        status = (
            "stopped"
            if stop_reason is not None
            else "completed"
            if not failed and not refused
            else "partial"
            if written_total
            else "failed"
            if failed or outcomes["changed_since_preview"] or outcomes["source_changed"]
            else "completed"
        )
        return {
            "confirmation_id": confirmation_id,
            "status": status,
            "stop_reason": stop_reason,
            "message": message,
            "files": total,
            "written": written_total,
            "remaining": remaining,
            "outcomes": dict(sorted(outcomes.items())),
            "refused": refused[:500],
            "refused_count": len(refused),
            # 0.8.x (unreleased): refused earlier in this run and unchanged since, not retried.
            "refused_previously": sum(1 for item in refused if item.get("previously")),
            # 0.9.9: first the files of a batch that broke off which could not be put back.
            "failed_files": sorted(failed, key=lambda item: not item.get("recovery_required"))[
                :500
            ],
            "recovery_required": recovery_required,
            # 0.8.x (unreleased; over_long_paths): the files renamed to fit by their genre write,
            # and the Activity row of the files this segment left out (migration 0086).
            "renamed_to_fit": renamed_to_fit[:500],
            "renamed_to_fit_count": len(renamed_to_fit),
            "rename_note": OVER_LONG_PLEX_NOTE if renamed_to_fit else None,
            "activity_operation_id": activity_operation_id,
            "batches": batches,
            "elapsed_seconds": round(time.perf_counter() - started, 1),
            "resume": (
                {"operation": "library.genres.repair.execute", "confirmation_id": confirmation_id}
                if remaining
                else None
            ),
            "backup_retained": keeps_genre_backups(settings),
            "undo": {
                "available": bool(written_total),
                "operation_ids": [
                    batch["undo_operation_id"] for batch in batches if batch["undo_operation_id"]
                ],
                "note": UNDO_NOTE,
            },
            "plex_note": None if settings.plex_sync_mode == "prepare" else PLEX_NOTE,
            # 0.8.x (unreleased; part Y9).
            "plex_after": plex_after,
        }

    def _verify_discogs_style_preview(
        self, settings: UserSettings, rows: Sequence[Mapping[str, Any]], edition: Mapping[str, Any]
    ) -> None:
        if (
            len(rows) != 1
            or not settings.genre_discogs_styles
            or not settings.discogs_search_enabled
        ):
            raise ValueError("The Discogs style offer changed. Preview this genre again.")
        if not _style_evidence_is_fresh(datetime.fromisoformat(edition["retrieved_at"])):
            raise ValueError("The Discogs style evidence expired. Look up this track again.")
        row = rows[0]
        record_id = int(row["record_id"])
        scope = self._genre_scope()
        with self._service.session_factory() as session:
            current = style_track(session, Path(row["path"]), scope)
            proofs = exact_discogs_style_editions(session, (record_id,)).get(record_id, ())
        if (
            current is None
            or current.record_id != record_id
            or current.genres is None
            or current.size_bytes != row["size_bytes"]
            or current.modified_time_ns != row["modified_time_ns"]
            or list(current.genres) != row["current_genres"]
            or {proof.release_id for proof in proofs} != {edition["release_id"]}
            or [proof.evidence_id for proof in proofs] != edition["proof_ids"]
        ):
            raise ValueError(
                "The track or its exact Discogs evidence changed. Preview this genre again."
            )

    def _load_left_out(self, confirmation_id: str) -> dict[str, dict[str, Any]]:
        """The files earlier segments of this confirmation left out (path key -> the file's
        size and modification time then, the reason and the message)."""

        path = self._folder() / f"left-out-{confirmation_id}.json.gz"
        if not path.is_file():
            return {}
        try:
            with gzip.open(path, "rb") as handle:
                document = json.loads(handle.read().decode("ascii"))
        except (OSError, ValueError):
            return {}
        files = document.get("files") if isinstance(document, dict) else None
        return dict(files) if isinstance(files, dict) else {}

    def _remember_left_out(
        self,
        confirmation_id: str,
        left_out: dict[str, dict[str, Any]],
        items: Sequence[Mapping[str, Any]],
    ) -> None:
        """Add the files a batch left out (never one ``already_repaired``) to the run's record,
        each with its size and modification time now, so a Continue skips it while unchanged."""

        added = False
        for item in items:
            if item.get("reason") == "already_repaired" or not item.get("path"):
                continue
            path = Path(str(item["path"]))
            try:
                stat = path.stat()
                size, mtime = stat.st_size, stat.st_mtime_ns
            except OSError:
                size, mtime = None, None
            left_out[os.path.normcase(str(path))] = {
                "path": str(path),
                "size_bytes": size,
                "modified_time_ns": mtime,
                "reason": str(item.get("reason") or "refused"),
                "message": str(item.get("message") or "")[:500],
            }
            added = True
        if not added:
            return
        folder = self._folder()
        clean = str(confirmation_id).strip().lower()
        target = folder / f"left-out-{clean}.json.gz"
        staging = folder / f".left-out-{clean}.{uuid4().hex}.tmp"
        payload = json.dumps(
            {"schema": SCHEMA, "files": left_out},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        )
        with gzip.open(staging, "wb") as handle:
            handle.write(payload.encode("ascii"))
        os.replace(staging, target)

    def _plan_batch(
        self,
        rows: Sequence[Mapping[str, Any]],
        settings: UserSettings,
        backup_root: Path,
        *,
        keep_paths: bool,
        exact_genres: bool = False,
    ) -> tuple[list[GenreWritePlan], list[dict[str, Any]]]:
        factory = self._service.session_factory
        with factory() as session:
            roots = RootRepository(session).list_roots()
        integrity = stored_integrity(factory, (int(row["record_id"]) for row in rows))

        def one(row: Mapping[str, Any]) -> GenreWritePlan | dict[str, Any]:
            return self._plan_file(
                row,
                roots=roots,
                settings=settings,
                backup_root=backup_root,
                integrity=integrity.get(int(row["record_id"]), (None, None)),
                keep_paths=keep_paths,
                exact_genres=exact_genres,
            )

        plans: list[GenreWritePlan] = []
        skipped: list[dict[str, Any]] = []
        reading = ordered_reads(one, list(rows), thread_name_prefix="genre-repair")
        for row, outcome in zip(rows, reading, strict=True):
            if isinstance(outcome, GenreWritePlan):
                plans.append(outcome)
            else:
                if outcome["reason"] == "changed_since_preview":
                    outcome.update(
                        external_edit(
                            settings,
                            factory,
                            Path(row["path"]),
                            int(row["size_bytes"]),
                            int(row["modified_time_ns"]),
                            row["source_identity"]["sha256_hex"],
                        )
                    )
                skipped.append(outcome)
        return plans, skipped

    def _already_repaired(self, row: Mapping[str, Any]) -> bool:
        """Only our own committed write can count on Continue. Never authorize from history."""

        factory = self._service.session_factory
        try:
            with factory() as session:
                decision = latest_genre_repair_decision(session, int(row["record_id"]))
            if decision is None:
                return False
            event = FileTransactionEventStore(factory).latest_apply_for_decision(decision)
            if event is None or event.event_type not in {"COMMITTED", "RECOVERED_COMMITTED"}:
                return False
            receipt = receipt_from_event(event, verify_current_files=False)
            return jsonable(receipt.before) == row[
                "source_identity"
            ] and receipt.after == capture_source_identity(Path(row["path"]))
        except (OSError, ValueError, MetadataMutationError):
            return False

    def _plan_file(
        self,
        row: Mapping[str, Any],
        *,
        roots: Sequence[Any],
        settings: UserSettings,
        backup_root: Path,
        integrity: tuple[str | None, str | None],
        keep_paths: bool,
        exact_genres: bool = False,
    ) -> GenreWritePlan | dict[str, Any]:
        path = Path(str(row["path"]))
        proposed = str(row["proposed"])
        written = _written_genres(row, proposed)

        def refuse(reason: str, message: str) -> dict[str, Any]:
            return {"path": str(path), "reason": reason, "message": message}

        try:
            stat = path.stat()
        except OSError:
            return refuse("unavailable", "The file is not available.")
        inspection = inspect_media(path)
        if inspection.status == "error":
            return refuse("unreadable", inspection.error_message or "The tags could not be read.")
        metadata = inspection.metadata
        matches_current = (
            tuple(metadata.genres) == tuple(row["current_genres"])
            if exact_genres
            else _same_genre(metadata.genre, row.get("current"))
            and _same_genres(metadata.genres, row.get("current_genres"))
        )
        if (
            stat.st_size != int(row["size_bytes"])
            or stat.st_mtime_ns != int(row["modified_time_ns"])
            or not matches_current
        ):
            if [genre_key(value) for value in metadata.genres] == [
                genre_key(value) for value in written
            ] and self._already_repaired(row):
                return refuse("already_repaired", "The file already carries the proposed genre.")
            return refuse(
                "changed_since_preview",
                "The file changed since the preview; it was left alone (plan again for it).",
            )
        artist = "; ".join(metadata.artists) or None
        if not metadata.title or not artist:
            return refuse(
                "missing_title_or_artist", "A genre write needs the file's title and artist."
            )
        library_root = containing_mutation_root(path, roots, settings)
        if library_root is None:
            return refuse(
                "outside_library_root", "The file must belong to an available saved library root."
            )
        if metadata.date is not None and not 4 <= len(metadata.date) <= 10:
            return refuse("not_writable", "The file's date cannot be recorded exactly.")
        try:
            values = ManagedID3Values(
                title=metadata.title,
                artist=artist,
                album_artist=metadata.album_artist,
                album=metadata.album,
                track_number=metadata.track_number,
                track_total=metadata.track_total,
                disc_number=metadata.disc_number,
                disc_total=metadata.disc_total,
                date=metadata.date,
                genre=written[0],
                # 0.8.36 part LM: several genres as several values, in the saved form.
                genres=written if len(written) > 1 else None,
                genre_format=settings.genre_multi_value_format,
                keep_artist_list_version=keep_artist_list_version(path, settings),
                # Not managed (None): composer, producer and publisher stay byte for byte.
                composer=None,
                producer=None,
                publisher=None,
            )
        except (TypeError, ValueError) as exc:
            return refuse(
                "not_writable",
                f"A current value cannot be written back exactly ({exc}); fix it in Review.",
            )
        refusal = write_refusal(
            path,
            integrity_state=integrity[0],
            integrity_findings=integrity[1],
            values=values,
            rehearse=settings.rehearse_tag_writes,
        )
        if refusal is not None:
            return refusal.document(path)
        relative = with_visible_filename(PureWindowsPath(*path.relative_to(library_root).parts))
        if library_root.joinpath(*relative.parts) != path:
            return refuse(
                "hidden_name", "The file's name starts with '.'; rename it before repairing it."
            )
        # 0.8.x (unreleased): a path too long to keep is renamed to fit or skipped
        # (over_long_paths); an unsafe one is refused, this file only.
        try:
            relative = kept_write_target(
                path,
                library_root,
                values,
                settings,
                session_factory=self._service.session_factory,
            ).relative
        except KeptPathRefused as kept_refusal:
            return kept_refusal.document(path)
        target = library_root.joinpath(*relative.parts)
        if str(target) != str(row.get("reviewed_target", path)):
            return refuse("path_changed", FILENAME_PREVIEW_CHANGED)
        if keep_paths and target != path:
            return refuse("path_changed", "This repair keeps the current filename and folder.")
        path_refusal = planned_path_refusal(
            path,
            target=target,
            backup_root=backup_root,
            max_path=settings_max_path(settings),
        )
        if path_refusal is not None:
            return path_refusal.document(path)
        return GenreWritePlan(
            record_id=int(row["record_id"]),
            path=path,
            size_bytes=stat.st_size,
            modified_time_ns=stat.st_mtime_ns,
            library_root=library_root,
            values=values,
            target_relative=relative,
            row=row,
        )

    def _writer(self) -> IsolatedMetadataWriter:
        def record(
            session: Session,
            plan: GenreWritePlan,
            batch_id: str,
            decision_id: str,
            candidate_id: str,
        ) -> None:
            record_genre_repair_decision(
                session,
                path=plan.path,
                values=plan.values,
                batch_id=batch_id,
                decision_id=decision_id,
                candidate_id=candidate_id,
            )

        return IsolatedMetadataWriter(
            self._service,
            candidate_prefix=GENRE_REPAIR_CANDIDATE_PREFIX,
            record_decision=record,
            move_scope=no_move_scope,
        )

    def _plex_step(self, paths: Sequence[Path]) -> dict[str, Any]:
        service = self._service
        settings = service._settings()
        try:
            resync = service._plex_check().resync_paths(
                [str(path) for path in paths],
                fields=None,
                batch_size=settings.plex_check_resync_batch_size,
                pause_seconds=settings.plex_check_resync_pause_seconds,
                verify=False,
            )
        except Exception as error:
            return {"status": "failed", "error": f"{type(error).__name__}: {error}"[:500]}
        return {"status": resync.get("status"), "files": len(paths)}

    # -- undo ------------------------------------------------------------------------------------

    def undo(self, operation_id: str) -> dict[str, Any]:
        """Restore one batch's files (its ``undo_operation_id``) from their backups."""

        operation = str(operation_id).strip()
        if len(operation) != 32 or any(char not in "0123456789abcdef" for char in operation):
            raise ValueError("Undo names a genre repair batch's 32-hex undo operation id.")
        factory = self._service.session_factory
        file_events = FileTransactionEventStore(factory).load_transaction(operation)
        if file_events:
            if file_events[-1].event_type not in {"COMMITTED", "RECOVERED_COMMITTED"}:
                raise ValueError("Only a committed genre repair write can be undone.")
            decision_ids = [
                receipt_from_event(file_events[-1], verify_current_files=False).manifest.decision_id
            ]
            kind = "single"
        else:
            bulk_events = BulkFileTransactionEventStore(factory).load_transaction(operation)
            if not bulk_events:
                raise ValueError("Undo names the undo operation id of a genre repair batch.")
            receipt = BulkMetadataMutationExecutor(
                event_store=BulkFileTransactionEventStore(factory),
                file_event_store=FileTransactionEventStore(factory),
                project=FileProjectionService(session_factory=factory).project,
            ).receipt_for_operation(operation, verify_current_files=False)
            decision_ids = [member.manifest.decision_id for member in receipt.member_receipts]
            kind = "bulk"
        with factory() as session:
            repair_decisions = genre_repair_decision_ids(session, decision_ids)
        if not decision_ids or set(decision_ids) != repair_decisions:
            raise ValueError(
                "Choose Undo for the original write. The selected item is not a genre repair batch."
            )
        if kind == "bulk":
            restored = self._service.undo_bulk_review_apply(operation)
            receipts = cast(list[dict[str, Any]], restored.get("member_receipts", []))
        else:
            restored = self._service.undo_review_apply(operation)
            receipts = [restored]
        forget_spellings()
        paths = [
            str(cast(dict[str, Any], item.get("parent_receipt") or {}).get("source_path") or "")
            for item in receipts
        ]
        return {
            "operation_id": operation,
            "kind": kind,
            "restored_count": len(receipts),
            "restored": [path for path in paths if path],
            **playlists_left_in([restored]),
            "undo": restored,
        }


_HIERARCHY_PLAN_FIELDS: Final = ("schema", "kind", "settings", "rows", "stopped", "stats")
_REVIEWED_GENRE_CONFIRM_FIELDS: Final = (
    "kind",
    "taxonomy_sha256",
    "backup_root",
    "field_policy_genre",
)


_BOUND_FIELDS: Final = (
    "record_id",
    "path",
    "size_bytes",
    "modified_time_ns",
    "current",
    "reason",
    "proposed",
    "source",
    "evidence",
    "more_genres_possible",
    # 0.8.36 part LM: every genre the file holds, and every genre the write gives it (one,
    # or several written as several values; the pre-review may add the row's choices).
    "current_genres",
    "values",
)


def _genre_source(row: Mapping[str, Any]) -> SourceIdentity | None:
    try:
        source = capture_source_identity(Path(row["path"]))
    except (MetadataMutationError, OSError, ValueError):
        return None
    if (source.size_bytes, source.modified_time_ns) != (row["size_bytes"], row["modified_time_ns"]):
        return None
    return source


def _capture_reviewed_genres(row: Mapping[str, Any], policy: GenrePolicy) -> SourceIdentity | None:
    path = Path(row["path"])
    try:
        identity = capture_source_identity(path)
        if (
            identity.size_bytes != row["size_bytes"]
            or identity.modified_time_ns != row["modified_time_ns"]
        ):
            return None
        found = inspect_media(path)
        if found.status == "error":
            return None
        metadata = found.metadata
        current, proposed = tuple(metadata.genres), tuple(row["values"])
        if current != tuple(row["current_genres"]):
            return None
        if row["source"] == "discogs_styles":
            evidence = row["evidence"]
            if (
                metadata.title != evidence["local_title"]
                or "; ".join(metadata.artists) != evidence["local_artist"]
                or policy.classify_genres(
                    proposed, album=metadata.album, title=metadata.title
                ).changes
            ):
                return None
        elif (
            genre_order_hold(policy, current, proposed, album=metadata.album, title=metadata.title)
            is not None
        ):
            return None
        return identity if identity == capture_source_identity(path) else None
    except (MetadataMutationError, OSError):
        return None


def _style_evidence_is_fresh(stamp: datetime) -> bool:
    return (
        stamp.tzinfo is not None and timedelta(0) <= datetime.now(UTC) - stamp <= STYLE_EVIDENCE_AGE
    )


def _reviewed_genre_sources(rows: Sequence[Mapping[str, Any]]) -> dict[str, SourceIdentity]:
    reviewed: dict[str, SourceIdentity] = {}
    try:
        for row in rows:
            data = row["source_identity"]
            identity = SourceIdentity(
                path=Path(data["path"]),
                size_bytes=data["size_bytes"],
                modified_time_ns=data["modified_time_ns"],
                sha256_hex=data["sha256_hex"],
            )
            key = normalize_path(Path(row["path"]))
            if normalize_path(identity.path) != key or key in reviewed:
                raise ValueError("Invalid or repeated genre order source path.")
            reviewed[key] = identity
    except (ValueError, TypeError, KeyError) as exc:
        raise ValueError(
            "The genre order file identities are invalid. Preview the order again."
        ) from exc
    return reviewed


def _written_genres(row: Mapping[str, Any], proposed: str) -> tuple[str, ...]:
    """The genres a bound row writes (0.8.36 part LM): its ``values`` when it names several,
    else its proposed genre (a preview made before 0.8.36 binds no values)."""

    values = row.get("values")
    if isinstance(values, list) and len(values) > 1 and all(isinstance(v, str) for v in values):
        return tuple(values)
    return (proposed,)


def _same_genres(read: Sequence[str], planned: object) -> bool:
    """Whether a file still holds the genres the plan saw (a plan made before 0.8.36 recorded
    none: only the first genre is compared then)."""

    if not isinstance(planned, list) or not planned:
        return True
    return [compact_genre(value) for value in read] == [compact_genre(str(v)) for v in planned]


def _with_choices(
    rows: Sequence[dict[str, Any]],
    picks: Mapping[str, Sequence[str]] | None,
    *,
    several: bool,
) -> list[dict[str, Any]]:
    """``rows`` with the pre-review's picks (0.8.36 part LM): per record id, the genres to
    write, each one of the row's values or choices (case and spacing as the row names them).
    A pick naming anything else, none, or several under genre_values = single is refused."""

    if not picks:
        return list(rows)
    wanted = {str(key): list(value) for key, value in picks.items()}
    found: list[dict[str, Any]] = []
    for row in rows:
        pick = wanted.pop(str(row["record_id"]), None)
        if pick is None:
            found.append(row)
            continue
        offered = {
            genre_key(str(value)): str(value)
            for value in [*(row.get("values") or []), *(row.get("choices") or [])]
        }
        chosen: list[str] = []
        for name in pick:
            value = offered.get(genre_key(str(name)))
            if value is None:
                raise ValueError(
                    f"Record {row['record_id']}: {name!r} is not one of the row's genres."
                )
            if value not in chosen:
                chosen.append(value)
        if not chosen:
            raise ValueError(f"Record {row['record_id']}: pick at least one genre.")
        if len(chosen) > 1 and not several:
            raise ValueError("Genres per track is One genre: pick one genre per file.")
        found.append({**row, "proposed": chosen[0], "values": chosen})
    if wanted:
        raise ValueError(
            "genre_choices names files the preview does not cover: " + ", ".join(sorted(wanted)[:5])
        )
    return found


def _split_left_out(
    rows: Sequence[dict[str, Any]], left_out: Mapping[str, Mapping[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """``rows`` without the files an earlier segment left out and unchanged since, and those
    files' refusals (``previously``: True). Source mismatches need a fresh preview."""

    kept: list[dict[str, Any]] = []
    earlier: list[dict[str, Any]] = []
    for row in rows:
        record = left_out.get(os.path.normcase(str(row["path"])))
        if record is None:
            kept.append(row)
            continue
        try:
            stat = Path(str(row["path"])).stat()
            now: tuple[int | None, int | None] = (stat.st_size, stat.st_mtime_ns)
        except OSError:
            now = (None, None)
        if record.get("reason") not in {"changed_since_preview", "source_changed"} and now != (
            record.get("size_bytes"),
            record.get("modified_time_ns"),
        ):
            kept.append(row)
            continue
        earlier.append(
            {
                "path": str(row["path"]),
                "reason": str(record.get("reason") or "refused"),
                "message": str(record.get("message") or ""),
                "previously": True,
            }
        )
    return kept, earlier


def _position(value: object) -> int | None:
    """A stored track or disc position as a number (``None`` when it is not one)."""

    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _comparable(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(json.dumps(dict(snapshot), sort_keys=True)))


def _absolute(path: Path | str) -> Path:
    return Path(path).expanduser().absolute()


__all__ = [
    "DEFAULT_BATCH",
    "MAX_BATCH",
    "PLEX_NOTE",
    "UNDO_NOTE",
    "GenreRepairOperations",
    "GenreWritePlan",
    "MirrorGenres",
]
