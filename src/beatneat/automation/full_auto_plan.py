"""Full Auto's dry-run plan (0.7.82): what execute would do, kept nowhere.

``library.full_auto.plan`` reports for each track, from the deployed tool's own gates, exactly
what ``library.full_auto.execute`` would do with it: the evidence **tier** (strong, moderate,
hidden, none), the **route** (full, album, catalog, identity, replay, refresh, manual, reviewer,
written_twin, discogs_proof, credit_model, or hold / settle / source_health / write_refused), the
**fields** it would write and those it would keep (lock), the **hold** reason code and message,
the **candidate** and release it would approve, the **cover** it would embed, and whether a
held track's reviewed cover would be written as a cover-only write. Nothing is written: no media,
no Plex, no provider request and no database row.

No drift from execute. An external script once mirrored about ten private Full Auto checks
through ``getattr`` and had to be edited for nine versions. The
plan instead calls the very code execute runs for each track
(``AutomationService._full_auto_decide_track``: the route selection, Full Auto's approval with
its locks, a reviewer decision becoming the approval, the album artist, the naming preflight and
the rehearsed tag write; then the shared hold helpers: the compilation-sleeve hold, the
held-cover precheck, "Verified correct as is" and the other settled holds). Those steps write
the database on their way (an approval, a reopened research run, a settled hold); the plan runs
each track's decision inside a **database rehearsal** (``db/rehearsal.py``): one transaction that
every session of the decision joins and that is always rolled back. The per-batch memory Full
Auto keeps on the service belongs to the plan while it runs (``_FULL_AUTO_PLAN_SCOPE``).

What the plan cannot know before a write, it says:

* ``research_due``: Full Auto's preparation would fingerprint or research the track again first
  (``LibraryProcessingService.research_due``), so the plan is ``provisional``;
* ``inventory_stale``: the file changed since it was inventoried; Full Auto rescans it first;
* ``plex_fast_path``: with automatic Plex sync, a track whose complete local tags Plex verifies
  is left as it is without research (the plan reports the decision Full Auto takes otherwise);
* covers: a reviewed cover is resolved and fetched at write time (``resolved_at_write``); without
  one, Full Auto's ranked cover is known only from a discovery the server remembers for the
  unchanged file (``remembered_discovery``), otherwise it is discovered at write time
  (``discover``). A cover that then cannot be fetched may defer an album change or leave a
  cover-only retry, as execute reports;
* each track is planned from the library as it is now: a decision that depends on a write earlier
  in the same batch (a byte-identical twin written first) is planned without that write.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

from beatneat.application import move_warnings
from beatneat.application.album_name_parts import (
    full_auto_selection,
    release_notes,
    remember_planned_release,
)
from beatneat.application.cue_sheets import CueSheetPlan
from beatneat.application.metadata_comparison import metadata_write_differs
from beatneat.application.song_artists import song_artist_preview, tag_version_preview
from beatneat.application.write_readiness import identity_write_refusal
from beatneat.automation.full_auto_folders import FullAutoFolders
from beatneat.db.rehearsal import is_busy_error, rehearse
from beatneat.db.repositories import InventoryRepository, normalize_path
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.naming_parts import RELEASE_PARTS, parse_naming_pattern

if TYPE_CHECKING:
    from beatneat.application.metadata_mutation import CollisionSafeMutationManifest
    from beatneat.automation.service import (
        AutomationService,
        _FullAutoPlanScope,
        _FullAutoTrackDecision,
    )
    from beatneat.config import UserSettings

TIERS = ("strong", "moderate", "hidden", "none")
_BUSY_ATTEMPTS = 4
_WRITTEN_FIELDS = (
    "title",
    "artist",
    "album_artist",
    "album",
    "date",
    "genre",
    "composer",
    "producer",
    "publisher",
    "track_number",
    "track_total",
    "disc_number",
    "disc_total",
)
# A route a selection names for the plan; the approval alone says "identity" (a preserved
# release) or full/album (an approval with or without locked fields).
_NAMED_ROUTES = frozenset(
    {
        "catalog",
        "written_twin",
        "discogs_proof",
        "credit_model",
        "replay",
        "refresh",
        "manual",
    }
)
_COVER_CHOICE_KEYS = (
    "provider_key",
    "image_id",
    "image_url",
    "image_path",
    "sha256",
    "image_sha256",
    "perceptual_hash",
)


@dataclass(slots=True)
class _PlanContext:
    paths: list[Path]
    records: dict[Path, Any]
    settings: Any
    choices: dict[str, dict[str, Any]]
    path_update_mode: Literal["standardized", "keep_current"]
    naming_template: str
    include_disc: bool
    preflight: dict[Path, dict[str, Any]]
    emby_checks: set[str]
    local_grouping: set[Path]
    research_due: dict[str, str | None]
    stale: dict[Path, str]
    fast_path: set[Path]
    reviewed_cover_on_hold: bool
    cover_only: bool
    allow_web_artwork: bool
    store_graphic_cover: str
    keep_paths: dict[str, str] = field(default_factory=dict)
    counts: Counter[str] = field(default_factory=Counter)
    folders: FullAutoFolders = field(default_factory=FullAutoFolders)


@contextmanager
def _rehearse_decision(
    service: AutomationService, *, emby_check: Path | None = None, immediate: bool = False
) -> Iterator[_FullAutoPlanScope]:
    """Rehearse the choice in isolation without publishing decisions or starting discovery."""
    from beatneat.automation import service as service_module

    scope = service_module._FullAutoPlanScope()
    scope_token = service_module._FULL_AUTO_PLAN_SCOPE.set(scope)
    gate_token = service_module._FULL_AUTO_STORE_GRAPHIC_GATE.set(None)
    emby_token = service_module._EMBY_REVIEW.set(emby_check)
    try:
        with rehearse(service.engine, immediate=immediate):
            yield scope
    finally:
        service_module._EMBY_REVIEW.reset(emby_token)
        service_module._FULL_AUTO_STORE_GRAPHIC_GATE.reset(gate_token)
        service_module._FULL_AUTO_PLAN_SCOPE.reset(scope_token)


def planned_companion_move(
    service: AutomationService, source: Path, template: str, settings: UserSettings
) -> CollisionSafeMutationManifest:
    """The exact destination that today's saved proposal would give a companion.

    Only the target and companion identities enter the confirmation. The actual
    write still needs its own current approval and a separately built manifest.
    """
    with _rehearse_decision(service):
        decision = service._full_auto_decide_track(
            source,
            item={"warnings": []},
            index=1,
            absolute_paths=[source],
            event_callback=None,
            artwork_choice_by_path={},
            reviewed_cover_choice=None,
            effective_path_update_mode="standardized",
            effective_naming_template=template,
            effective_include_disc=settings.include_disc_when_single,
            current_settings=settings,
        )
        manifest = service._build_file_manifest(
            path=source,
            candidate_id=decision.candidate_id,
            lock_title=False,
            lock_artist=False,
            lock_album=False,
            naming_template=template,
            path_update_mode="standardized",
            carry_companions=True,
            defer_album_copies=True,
            preview_intake_album=True,
            tags_first=False,
        )
        remember_planned_release(source)
        return manifest


class FullAutoPlanner:
    """Plans one batch (see the module)."""

    def __init__(self, service: AutomationService, *, for_inbox: bool = False) -> None:
        self._service = service
        self._for_inbox = for_inbox

    # ---- batch -----------------------------------------------------------------------------------
    def plan(
        self,
        paths: list[Path],
        *,
        naming_template: str | None = None,
        path_update_mode: Literal["standardized", "keep_current"] | None = None,
        artwork_choices: Mapping[str, Mapping[str, Any]] | None = None,
        progress: Callable[[int, int, str | None], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        from beatneat.automation import service as service_module

        service = self._service
        started = time.monotonic()
        conversion, other = move_warnings.split_lossless_conversion_sources(
            paths, service._settings()
        )
        if not other and not conversion:
            raise ValueError("Choose at least one file.")
        records = service._inventory_records(other, maximum=None) if other else []
        settings = service._settings()
        if not self._for_inbox:
            service._require_full_auto_settings(settings)
        named = {
            normalize_path(service_module._absolute(Path(str(raw))))
            for raw in (artwork_choices or {})
        }
        decided_choices, decided_used, decided_errors = service._reviewer_decisions().cover_choices(
            records, named=named
        )
        choices = {
            normalize_path(Path(str(choice["path"]))): dict(choice)
            for choice in service_module._normalized_full_auto_artwork_choices(
                {**decided_choices, **dict(artwork_choices or {})},
                allowed_paths=[Path(record.path) for record in records],
            )
        }
        mode, template = service_module._effective_naming_configuration(
            settings, naming_template=naming_template, path_update_mode=path_update_mode
        )
        absolute_paths = [Path(record.path).expanduser().absolute() for record in records]
        by_path = {Path(record.path).expanduser().absolute(): record for record in records}
        preflight, history = self._preflight(absolute_paths, by_path, settings, mode, template)
        if mode == "standardized":
            for path, review in full_auto_selection(
                absolute_paths, service.session_factory, template, settings
            ).items():
                preflight.setdefault(path, review)
        context = _PlanContext(
            paths=absolute_paths,
            records=by_path,
            settings=settings,
            choices=choices,
            path_update_mode=mode,
            naming_template=template,
            include_disc=bool(settings.include_disc_when_single),
            preflight=preflight,
            keep_paths=history.pop("keep_album_paths", {}),
            emby_checks=set(history.get("media_server_tag_checks", ())),
            local_grouping=set(service._full_auto_local_grouping_paths(absolute_paths, by_path)),
            research_due=self._research_due(absolute_paths, settings),
            stale=self._stale(absolute_paths, by_path),
            fast_path=self._fast_path(records, settings, choices),
            reviewed_cover_on_hold=bool(settings.full_auto_reviewed_cover_on_held_tracks),
            cover_only=bool(settings.full_auto_cover_only_without_candidate),
            allow_web_artwork=bool(settings.allow_web_artwork_in_full_auto),
            store_graphic_cover=str(settings.full_auto_store_graphic_cover),
        )
        items: list[dict[str, Any]] = [
            {
                "path": str(service_module._absolute(source)),
                "index": None,
                "tier": "none",
                "route": "lossless_conversion",
                "expected_outcome": "lossless_conversion",
                "requires_attention": False,
                "provisional": True,
                "notes": [
                    (
                        "Full Auto converts this WAV or SHN file to FLAC first. Plan the FLAC "
                        "after it exists."
                    )
                ],
            }
            for source in conversion
        ]
        replacements = (
            move_warnings.replacement_preview(
                move_warnings.connections(settings), settings, (Path(row["path"]) for row in items)
            )
            if items
            else {}
        )
        held = {
            row["path"]: move_warnings.hold(row["servers"])
            for row in replacements.get("media_server_review_holds", ())
        }
        cues = CueSheetPlan()
        protect = settings.full_auto_cue_sheets == "review"
        for item in items:
            if (
                protect
                and settings.lossless_conversion_enabled
                and settings.lossless_conversion_replace_originals
                and (reason := cues.reason(Path(item["path"])))
            ):
                held[item["path"]] = {"outcome": "cue_sheet_review_required", "message": reason}
            if hold := held.get(item["path"]):
                item.update(
                    expected_outcome=hold["outcome"],
                    requires_attention=True,
                    notes=[hold["message"]],
                    hold=hold,
                )
        cancelled = False
        for position, source in enumerate(absolute_paths, start=1):
            if is_cancelled is not None and is_cancelled():
                cancelled = True
                break
            if progress is not None:
                progress(position - 1, len(absolute_paths), str(source))
            planned = self._plan_track_with_retries(source, position, context)
            if (
                protect
                and (planned.get("filename") or {}).get("rename")
                and (reason := cues.reason(source))
            ):
                planned["filename"] = {"rename": False, "reason": reason}
                planned["requires_attention"] = True
                planned.setdefault("notes", []).append(reason)
            elif planned["expected_outcome"] == "no_changes" and (
                planned.get("filename") or {}
            ).get("rename"):
                planned["expected_outcome"] = "applied"
            if planned["expected_outcome"] == "applied" and (planned.get("filename") or {}).get(
                "target_path"
            ):
                remember_planned_release(source)
            planned["index"] = position - 1
            items.append(planned)
        if progress is not None and not cancelled:
            progress(len(absolute_paths), len(absolute_paths), None)
        if not cancelled:
            context.folders.check_plan(
                items,
                service.session_factory,
                settings.intake_folders,
                intake_full_auto=settings.intake_full_auto,
            )
        document = self._document(
            items,
            context,
            started=started,
            cancelled=cancelled,
            decided_used=decided_used,
            decided_errors=decided_errors,
        )
        document.update(move_warnings.combined_preview((history, replacements)))
        if context.folders.notes:
            document["folder_image_notes"] = list(context.folders.notes)
        if notes := release_notes():
            document["album_years"] = notes
        return document

    def _document(
        self,
        items: list[dict[str, Any]],
        context: _PlanContext,
        *,
        started: float,
        cancelled: bool,
        decided_used: list[dict[str, Any]],
        decided_errors: list[dict[str, Any]],
    ) -> dict[str, Any]:
        def counted(key: str) -> dict[str, int]:
            return dict(sorted(Counter(str(item.get(key)) for item in items).items()))

        hold_reasons = Counter(
            str((item.get("hold") or {}).get("reason") or "unclassified")
            for item in items
            if item.get("hold") is not None
        )
        settings = context.settings
        return {
            "items": items,
            "count": len(items),
            "planned_count": sum(1 for item in items if item.get("route") != "lossless_conversion"),
            **tag_version_preview(
                sum("tag_version" in item.get("fields", {}).get("write", ()) for item in items)
            ),
            "counts": {
                "tier": {tier: sum(item.get("tier") == tier for item in items) for tier in TIERS},
                "route": counted("route"),
                "expected_outcome": counted("expected_outcome"),
                "hold_reason": dict(sorted(hold_reasons.items())),
                "writes": sum(bool(item.get("fields", {}).get("write")) for item in items),
                "covers_embedded": sum(
                    (item.get("cover") or {}).get("action") in {"embed", "discover"}
                    for item in items
                ),
                "provisional": sum(bool(item.get("provisional")) for item in items),
                "requires_attention": sum(bool(item.get("requires_attention")) for item in items),
            },
            "settings": {
                "full_auto_moderate_evidence": settings.full_auto_moderate_evidence,
                "full_auto_reviewed_metadata": settings.full_auto_reviewed_metadata,
                "featured_artist_policy": settings.featured_artist_policy,
                "original_album_policy": settings.original_album_policy,
                "path_update_mode": context.path_update_mode,
                "naming_template": context.naming_template,
                "reviewer_decisions_in_full_auto": settings.reviewer_decisions_in_full_auto,
                "full_auto_store_graphic_cover": settings.full_auto_store_graphic_cover,
                "plex_sync_mode": settings.plex_sync_mode,
            },
            **({"artwork_choices_from_decisions": decided_used} if decided_used else {}),
            **({"artwork_choice_decision_errors": decided_errors} if decided_errors else {}),
            "cancelled": cancelled,
            "elapsed_seconds": round(time.monotonic() - started, 3),
            "media_changed": False,
            "database_changed": False,
            "note": (
                "Full Auto planned each track in a database rehearsal that was rolled "
                "back. Nothing was written. A provisional item can change when the actual "
                "run reads new evidence."
                + (
                    " Names can still change when songs are approved during the run."
                    if context.path_update_mode == "standardized"
                    and parse_naming_pattern(context.naming_template).folder_fields & RELEASE_PARTS
                    else ""
                )
            ),
        }

    # ---- batch preflight (execute's own order) -------------------------------------------------
    def _preflight(
        self,
        paths: Sequence[Path],
        records: Mapping[Path, Any],
        settings: Any,
        mode: Literal["standardized", "keep_current"],
        template: str,
    ) -> tuple[dict[Path, dict[str, Any]], dict[str, Any]]:
        from beatneat.automation import service as service_module

        service = self._service
        backup_events = service._recent_application_backup_events()
        backup_cache: dict[str, Path | None] = {}
        outcomes: dict[Path, dict[str, Any]] = {}
        for source in paths:
            health = service._full_auto_source_health_outcome(
                source,
                inventory=records.get(source),
                backup_events=backup_events,
                backup_lookup_cache=backup_cache,
            )
            if health is not None:
                outcomes[source] = health
        for source, hold in service._full_auto_undo_holds(records, settings).items():
            outcomes.setdefault(source, hold)
        refusals = (
            [
                refusal.document(source)
                for source in paths
                if source not in outcomes
                and (refusal := identity_write_refusal(source)) is not None
            ]
            if settings.rehearse_tag_writes
            else []
        )
        playlists, history = service._full_auto_path_risks(
            paths, mode, template, settings, refusals
        )
        for row in history.get("media_server_review_holds", []):
            outcomes.setdefault(Path(row["path"]), move_warnings.hold(row["servers"]))
        names = service._full_auto_album_paths(
            list(records.values()), playlists, history, refusals, template, settings
        )
        history["keep_album_paths"] = names
        for hold in playlists:
            if hold["path"] in names:
                continue
            outcomes.setdefault(
                Path(hold["path"]), service_module._full_auto_playlist_hold_outcome(hold["reason"])
            )
        outcomes.update(service_module._full_auto_write_refusal_outcomes(refusals, skip=outcomes))
        return outcomes, history

    def _research_due(self, paths: Sequence[Path], settings: Any) -> dict[str, str | None]:
        if not paths:
            return {}
        due = self._service._library_processing_service(settings).research_due(
            tuple(paths), retry_due_provider_work=True
        )
        return {normalize_path(path): reason for path, reason in due.items()}

    @staticmethod
    def _stale(paths: Sequence[Path], records: Mapping[Path, Any]) -> dict[Path, str]:
        stale: dict[Path, str] = {}
        for source in paths:
            record = records.get(source)
            try:
                identity = source.stat()
            except OSError:
                stale[source] = "unavailable"
                continue
            if record is not None and (
                getattr(record, "size_bytes", None),
                getattr(record, "modified_time_ns", None),
            ) != (identity.st_size, identity.st_mtime_ns):
                stale[source] = "changed_since_inventory"
        return stale

    def _fast_path(
        self, records: Sequence[Any], settings: Any, choices: Mapping[str, Any]
    ) -> set[Path]:
        from beatneat.automation import service as service_module

        if not (settings.plex_enabled and settings.plex_sync_mode == "automatic"):
            return set()
        eligible: set[Path] = set()
        with self._service.session_factory() as session:
            repository = IdentificationReviewRepository(session)
            for record in records:
                source = Path(record.path).expanduser().absolute()
                choice = choices.get(normalize_path(source))
                if (
                    service_module._full_auto_reviewed_cover_choice(choice) is not None
                    or not service_module._full_auto_integrity_audit_is_current(record)
                    or not service_module._full_auto_local_tags_are_complete_for_fast_path(record)
                ):
                    continue
                candidates = repository.list_current_candidates(source, limit=1)
                if service_module._full_auto_can_use_trusted_local_plex_fast_path(
                    record, candidates[0] if candidates else None
                ):
                    eligible.add(source)
        return eligible

    # ---- one track -----------------------------------------------------------------------------
    def _plan_track_with_retries(
        self, source: Path, position: int, context: _PlanContext
    ) -> dict[str, Any]:
        last_error: BaseException | None = None
        for attempt in range(_BUSY_ATTEMPTS):
            try:
                with _rehearse_decision(
                    self._service,
                    emby_check=source if str(source) in context.emby_checks else None,
                    immediate=attempt == _BUSY_ATTEMPTS - 1,
                ) as scope:
                    return self._plan_track(source, position, context, scope)
            except Exception as error:
                if is_busy_error(error) and attempt < _BUSY_ATTEMPTS - 1:
                    last_error = error
                    time.sleep(0.05 * (attempt + 1))
                    continue
                return self._failed(source, error, context)
        return self._failed(source, last_error or RuntimeError("busy"), context)

    def _failed(self, source: Path, error: BaseException, context: _PlanContext) -> dict[str, Any]:
        return {
            "path": str(source),
            "tier": "none",
            "route": "error",
            "expected_outcome": "failed",
            "requires_attention": True,
            "error": f"{type(error).__name__}: {error}",
            "provisional": True,
            "research_due": context.research_due.get(normalize_path(source)),
        }

    def _tier_inputs(self, source: Path) -> tuple[bool, bool]:
        with self._service.session_factory() as session:
            repository = IdentificationReviewRepository(session)
            queued = repository.get_queue_item(source) is not None
            candidates = bool(
                InventoryRepository(session).get_by_path(source) is not None
                and repository.list_current_candidates(source, limit=1)
            )
        return queued, candidates

    def _plan_track(
        self,
        source: Path,
        position: int,
        context: _PlanContext,
        scope: Any,
    ) -> dict[str, Any]:
        from beatneat.automation import service as service_module
        from beatneat.automation.service import _FullAutoExpectedOutcome

        service = self._service
        key = normalize_path(source)
        if str(source) in context.keep_paths:
            context = replace(context, path_update_mode="keep_current")
        queued, has_candidates = self._tier_inputs(source)
        item: dict[str, Any] = {
            "path": str(source),
            "processed": False,
            "approved": False,
            "artwork_embedded": False,
            "artwork_retry_required": False,
            "artwork_retry_paths": [],
            "applied": False,
            "outcome": "pending",
            "requires_attention": False,
            "warnings": [],
            "metadata_operation_id": None,
            "filename_operation_id": None,
            "artwork_operation_ids": [],
        }
        reviewed_cover_choice = service_module._full_auto_reviewed_cover_choice(
            context.choices.get(key)
        )
        decision: _FullAutoTrackDecision | None = None
        cover: dict[str, Any] | None = None
        hold: dict[str, Any] | None = None
        hold_cover: dict[str, Any] | None = None
        settled: str | None = None
        outcome: str
        changes_tags = False
        requires_attention = False
        try:
            if source in context.preflight:
                raise _FullAutoExpectedOutcome(**context.preflight[source])
            item["processed"] = True
            decision = service._full_auto_decide_track(
                source,
                item=item,
                index=position,
                absolute_paths=context.paths,
                event_callback=None,
                artwork_choice_by_path=context.choices,
                reviewed_cover_choice=reviewed_cover_choice,
                effective_path_update_mode=context.path_update_mode,
                effective_naming_template=context.naming_template,
                effective_include_disc=context.include_disc,
                current_settings=context.settings,
            )
            cover = self._plan_cover(source, decision, context)
            if cover.get("action") == "hold":
                raise cast(_FullAutoExpectedOutcome, cover.pop("hold"))
            if cover.get("action") not in {"embed", "discover", "keep_by_review"}:
                sleeve = service._full_auto_compilation_sleeve_hold(
                    source,
                    decision.candidate_id,
                    decision.review_item,
                    stale_cover_before=decision.stale_cover_before,
                    stale_cover_reason=decision.stale_cover_reason,
                    settings=context.settings,
                )
                if sleeve is not None:
                    raise sleeve
            # 0.7.96: written track and disc numbers (part A), stale (cl)
            # frames and cleared fields (part B) are writes too.
            changes_tags = service._approval_writes(
                source,
                decision.review_item,
                decision.planned_album_artist,
                current=decision.current_values,
                proposed=decision.proposed_values,
            )
            if changes_tags and (
                context.settings.fill_missing_sort_names
                or context.settings.fill_missing_song_artists
            ):
                sorts, artists = service._planned_artist_tags(
                    source, decision.candidate_id, context.settings
                )
                if sorts:
                    item["sort_names"] = sorts
                if artists:
                    item["song_artists"] = song_artist_preview(artists)
                    item["artist_changes"] = artists.changes()
            outcome = (
                "applied"
                if changes_tags or cover.get("action") in {"embed", "discover"}
                else "no_changes"
            )
            requires_attention = (
                bool(item.get("requires_attention")) or cover.get("action") == "review"
            )
        except _FullAutoExpectedOutcome as held:
            outcome = held.outcome
            requires_attention = held.requires_attention
            reason = str((held.classification or {}).get("reason") or "")
            hold = {
                "outcome": held.outcome,
                "reason": reason or held.outcome,
                "message": held.message,
                **({"classification": dict(held.classification)} if held.classification else {}),
                **({"write_refusal": held.write_refusal} if held.write_refusal else {}),
            }
            kept_for_review = service_module._full_auto_hold_kept_for_review(reason)
            step_reached = decision is not None and decision.reviewed_cover_step_reached
            if (
                reviewed_cover_choice is not None
                and held.outcome != "media_server_review_required"
                and not step_reached
                and context.reviewed_cover_on_hold
            ):
                excluded, candidate_id = service._full_auto_hold_cover_precheck(
                    source,
                    item={
                        **item,
                        "outcome": outcome,
                        "recovery_classification": held.classification,
                    },
                    allow_cover_only=context.cover_only,
                )
                hold_cover = (
                    {"action": "excluded", "reason": excluded.get("reason")}
                    if excluded is not None
                    else {
                        "action": "embed",
                        "cover_only": candidate_id is None,
                        **_choice_summary(reviewed_cover_choice),
                    }
                )
            record = context.records.get(source)
            if (
                source in context.local_grouping
                and held.outcome == "manual_release_review"
                and not kept_for_review
                and service._full_auto_verify_as_is(source, record)
            ):
                settled = "verified_as_is"
            elif held.outcome == "manual_release_review" and not kept_for_review:
                settled = service._full_auto_settle_hold(source, record)
            if settled is not None:
                outcome = settled
                requires_attention = False
        return self._planned_item(
            source,
            item,
            decision=decision,
            cover=cover,
            hold=hold,
            hold_cover=hold_cover,
            settled=settled,
            outcome=outcome,
            requires_attention=requires_attention,
            queued=queued,
            has_candidates=has_candidates,
            context=context,
            route_note=scope.routes.get(key),
            changes_tags=changes_tags,
        )

    def _planned_item(
        self,
        source: Path,
        item: dict[str, Any],
        *,
        decision: _FullAutoTrackDecision | None,
        cover: dict[str, Any] | None,
        hold: dict[str, Any] | None,
        hold_cover: dict[str, Any] | None,
        settled: str | None,
        outcome: str,
        requires_attention: bool,
        queued: bool,
        has_candidates: bool,
        context: _PlanContext,
        route_note: str | None,
        changes_tags: bool,
    ) -> dict[str, Any]:
        key = normalize_path(source)
        reviewer = item.get("reviewer_decision")
        decision_route = _decision_route(decision, route_note, reviewer)
        if settled is not None:
            route = "settle"
        elif hold is not None:
            route = {
                "write_refused": "write_refused",
                "source_recovery_required": "source_health",
            }.get(str(hold.get("outcome")), "hold")
        else:
            route = decision_route or "hold"
        if route == "full" or (route == "written_twin" and decision is not None):
            tier = "strong" if hold is None and settled is None else "moderate"
        elif queued:
            tier = "moderate"
        elif has_candidates:
            tier = "hidden"
        else:
            tier = "none"
        research_due = context.research_due.get(key)
        stale = context.stale.get(source)
        notes: list[str] = []
        if research_due is not None:
            notes.append(
                f"Full Auto's preparation runs {research_due.replace('_', ' ')} for this track "
                "first; its proposal may change."
            )
        if stale is not None:
            notes.append(
                "The file changed since it was inventoried; Full Auto rescans it first."
                if stale == "changed_since_inventory"
                else "The file is not available."
            )
        if source in context.fast_path:
            notes.append(
                "With automatic Plex sync, Full Auto checks these complete tags in Plex "
                "first. If Plex verifies the exact file, Full Auto keeps it as it is. The "
                "decision shown here is the one it would use if the check cannot verify "
                "it."
            )
        planned: dict[str, Any] = {
            "path": str(source),
            "tier": tier,
            "route": route,
            "decision_route": decision_route,
            "expected_outcome": outcome,
            "requires_attention": requires_attention,
            "provisional": bool(research_due or stale),
            "research_due": research_due,
            **({"inventory_stale": stale} if stale else {}),
            **({"plex_fast_path": True} if source in context.fast_path else {}),
            "hold": hold,
            "settle": settled,
        }
        warnings = [str(warning) for warning in item.get("warnings") or []]
        if decision is not None:
            review_item = decision.review_item
            planned["candidate"] = self._candidate(source, review_item)
            planned["approval"] = {
                "origin": _approval_origin(route_note, reviewer, decision),
                "release_preserved": decision.release_preserved,
                **({"date_reason": decision.date_reason} if decision.date_reason else {}),
            }
            write = _planned_writes(decision.current_values, decision.proposed_values)
            if changes_tags and context.settings.fill_missing_disc_titles:
                disc_title = self._service._approval_disc_title(
                    source, decision.candidate_id, context.settings
                )
                if disc_title is not None:
                    planned["disc_title"] = {
                        **disc_title.document(),
                        "reason": disc_title.skip_reason(
                            decision.proposed_values.get("disc_number")
                        ),
                    }
                    if disc_title.changes:
                        write["disc_title"] = {
                            "current": disc_title.previous,
                            "planned": disc_title.title,
                        }
            write.update(item.get("sort_names") or {})
            if "song_artists" in item:
                planned["song_artists"] = item["song_artists"]
                write.update(item["artist_changes"])
            planned["fields"] = {
                "write": write,
                "lock": list(decision.locked_fields),
                **(
                    {"kept_spelling": item["spelling_kept_fields"]}
                    if item.get("spelling_kept_fields")
                    else {}
                ),
            }
            planned["album_artist"] = decision.planned_album_artist
            planned["filename"] = self._filename(
                source, decision, context, outcome, changes_tags=changes_tags, warnings=warnings
            )
        else:
            if "candidate_id" in item:
                planned["candidate"] = {"id": item.get("candidate_id")}
            if outcome == "no_changes":
                # A previously applied song can have no current proposal but
                # still need the same filename-only step execution will run.
                planned["filename"] = self._filename(
                    source, None, context, outcome, changes_tags=False, warnings=warnings
                )
        if cover is not None:
            planned["cover"] = cover
        elif decision is None:
            planned["cover"] = {"action": "none", "reason": "track_held"}
        if hold_cover is not None:
            planned["hold_cover"] = hold_cover
        if reviewer is not None:
            planned["reviewer_decision"] = reviewer
        if item.get("written_twin") is not None:
            planned["written_twin"] = item["written_twin"]
        if warnings:
            planned["warnings"] = warnings
        if item.get("reason"):
            planned["evidence"] = str(item["reason"])
        if notes:
            planned["notes"] = notes
        return planned

    def _candidate(self, source: Path, review_item: Any) -> dict[str, Any]:
        with self._service.session_factory() as session:
            dossier = IdentificationReviewRepository(session).get_dossier(
                review_item.top_candidate_id
            )
        candidate = None if dossier is None else dossier.candidate
        document: dict[str, Any] = {
            "id": review_item.top_candidate_id,
            "provider": review_item.provider,
            "confidence": review_item.confidence_score,
            "title": review_item.proposed_title,
            "artist": review_item.proposed_artist,
            "album": review_item.proposed_album,
            "date": review_item.proposed_date,
        }
        if candidate is not None:
            document.update(
                {
                    "recording_confidence": candidate.recording_confidence_score,
                    "release_confidence": candidate.release_confidence_score,
                    "researched": {
                        "title": candidate.title,
                        "artist": candidate.artist,
                        "album": candidate.album,
                        "album_artist": candidate.album_artist,
                        "date": candidate.original_release_date or candidate.release_date,
                    },
                    "release": {
                        "provider_release_id": candidate.provider_release_id,
                        "release_group_id": candidate.release_group_id,
                        "provider_recording_id": candidate.provider_recording_id,
                        "edition": candidate.edition,
                    },
                }
            )
        return document

    def _filename(
        self,
        source: Path,
        decision: _FullAutoTrackDecision | None,
        context: _PlanContext,
        outcome: str,
        *,
        changes_tags: bool,
        warnings: list[str],
    ) -> dict[str, Any]:
        kept_reason = (
            "keep_current_paths"
            if context.path_update_mode == "keep_current"
            else "filename_locked"
            if decision is not None and decision.filename_locked
            else None
        )
        if kept_reason is not None:
            # 0.8.x (unreleased): a kept path too long to write is renamed to fit
            # (over_long_paths shorten) or the track is skipped (skip).
            check = self._service._kept_path_check(source)
            if check is None or not check.too_long:
                return {"rename": False, "reason": kept_reason}
            if self._service._settings().over_long_paths != "shorten":
                return {"rename": False, "reason": "path_too_long"}
            if outcome not in {"applied", "no_changes"}:
                return {"rename": False, "reason": "track_held"}
            return {"rename": True, "reason": "renamed_to_fit"}
        if outcome not in {"applied", "no_changes"}:
            return {"rename": False, "reason": "track_held"}
        try:
            if not changes_tags or decision is None:
                preview = self._service._build_filename_rename_preview(
                    [source],
                    naming_template=context.naming_template,
                    path_update_mode=context.path_update_mode,
                    defer_album_copies=True,
                    full_auto_intake=True,
                )
                warnings.extend(preview.folder_warnings)
                if preview.skipped:
                    context.folders.collision(
                        (source,),
                        preview.skipped[0].reason,
                        preview.skipped[0].image_conflict,
                        metadata=decision is not None,
                    )
                    return {"rename": False, "reason": preview.skipped[0].reason}
                members = preview.plan.members
                if members:
                    context.folders.propose(
                        members[0].source,
                        members[0].target_path,
                        preview.plan.companion_moves,
                        matching_pictures=members[0].matching_pictures,
                    )
                return {
                    "rename": bool(members),
                    "target_path": str(members[0].target_path if members else source),
                }
            resolved = self._service._build_file_manifest(
                path=source,
                candidate_id=decision.candidate_id,
                lock_title=False,
                lock_artist=False,
                lock_album=False,
                naming_template=context.naming_template,
                path_update_mode=context.path_update_mode,
                carry_companions=True,
                defer_album_copies=True,
                preview_intake_album=True,
                tags_first=False,
            )
            context.folders.collision(
                (source,), resolved.path_change_hold, resolved.image_conflict, metadata=True
            )
            manifest = resolved.manifest
            context.folders.propose(
                manifest.source,
                manifest.target_path,
                manifest.companions,
                manifest.managed_values,
                matching_pictures=manifest.matching_pictures,
            )
        except Exception as error:
            return {"rename": None, "reason": f"{type(error).__name__}: {error}"[:300]}
        target = Path(manifest.target_path)
        renamed = normalize_path(target) != normalize_path(source) or target.name != source.name
        return {"rename": renamed, "target_path": str(target)}

    def _plan_cover(
        self, source: Path, decision: _FullAutoTrackDecision, context: _PlanContext
    ) -> dict[str, Any]:
        from beatneat.automation import service as service_module
        from beatneat.automation.service import (
            STORE_GRAPHIC_HOLD_OUTCOME,
            _FullAutoExpectedOutcome,
        )

        service = self._service
        key = normalize_path(source)
        explicit = context.choices.get(key)
        if not decision.should_embed_artwork:
            if decision.reviewed_cover_failure is not None:
                reason = decision.reviewed_cover_failure
            elif decision.release_preserved:
                reason = "release_preserved"
            elif "album" in decision.locked_fields and explicit is None:
                reason = "album_locked"
            elif decision.stale_cover_reason is not None:
                reason = decision.stale_cover_reason
            else:
                reason = "current_cover_kept"
            return {"action": "keep", "reason": reason}
        if explicit is None and context.settings.artwork_selection != "ranked":
            from beatneat.ui.messages_pages import COVER_CHOOSE, COVER_CONFIDENT_HELP

            if context.settings.artwork_selection == "manual" or decision.twin_cover_choice:
                return {"action": "review", "reason": COVER_CHOOSE()}
            # A dry run cannot fetch new bytes. The confirmation preview proves the picture.
            return {"action": "preview", "reason": COVER_CONFIDENT_HELP()}
        choice = explicit or decision.twin_cover_choice
        if choice is not None and choice.get("keep_current"):
            return {"action": "keep_by_review", "reason": "keep_current", "source": "reviewed"}
        if choice is not None:
            reviewer_image = service_module._is_reviewer_image_choice(choice)
            source_name = (
                "written_twin"
                if choice is decision.twin_cover_choice
                else ("reviewer_image" if reviewer_image else "reviewed")
            )
            provider_key = choice.get("provider_key")
            if (
                isinstance(provider_key, str)
                and not reviewer_image
                and not service_module._full_auto_artwork_provider_allowed(
                    provider_key,
                    reviewed=True,
                    allow_reviewed_web_artwork=context.allow_web_artwork,
                )
            ):
                return {
                    "action": "none",
                    "source": source_name,
                    "reason": service_module._full_auto_artwork_refusal(
                        provider_key, reviewed=True
                    ),
                }
            return {
                "action": "embed",
                "source": source_name,
                **_choice_summary(choice),
                "resolved_at_write": True,
                "replaces_current": decision.replaces_kept_album_cover,
            }
        remembered = service._remembered_artwork_discovery(source, decision.candidate_id)
        if remembered is None:
            return {
                "action": "discover",
                "source": "discovery_at_write",
                "reason": (
                    "Full Auto discovers and ranks the release's covers when it writes the "
                    "track and embeds the strongest safe one."
                ),
            }
        discovery = service._artwork_discovery_document(remembered)
        recommended = discovery.get("recommended_candidate")
        image = recommended.get("image") if isinstance(recommended, dict) else None
        if not isinstance(image, dict):
            return {
                "action": "none",
                "source": "remembered_discovery",
                "reason": "no_safe_candidate",
            }
        provider_key = str(image.get("provider_key") or "")
        if isinstance(recommended, dict) and recommended.get("non_original") == "store_graphic":
            inventory = decision.inventory
            has_cover = int(getattr(inventory, "artwork_count", 0) or 0) > 0
            action = service_module._store_graphic_action(
                context.store_graphic_cover,
                has_current_cover=has_cover,
                current_cover_reviewed=(
                    has_cover
                    and context.store_graphic_cover != "embed"
                    and service._current_cover_is_reviewers(source)
                ),
            )
            if action == "held":
                not_written = service_module._full_auto_values_not_written(
                    decision.proposed_values, decision.current_values
                )
                return {
                    "action": "hold",
                    "hold": _FullAutoExpectedOutcome(
                        outcome=STORE_GRAPHIC_HOLD_OUTCOME,
                        requires_attention=True,
                        message=service_module._store_graphic_hold_message(
                            provider_key or "store", not_written, approval_kept=True
                        ),
                        classification={
                            "reason": STORE_GRAPHIC_HOLD_OUTCOME,
                            "provider": provider_key or "store",
                            "candidate_id": decision.candidate_id,
                            "approval": "kept",
                            "not_written": not_written,
                        },
                    ),
                }
            if action != "embedded":
                return {
                    "action": "keep",
                    "source": "remembered_discovery",
                    "reason": f"store_graphic_{action}",
                }
        if provider_key and not service_module._full_auto_artwork_provider_allowed(
            provider_key,
            reviewed=False,
            allow_reviewed_web_artwork=context.allow_web_artwork,
        ):
            return {
                "action": "none",
                "source": "remembered_discovery",
                "reason": service_module._full_auto_artwork_refusal(provider_key, reviewed=False),
            }
        return {
            "action": "embed",
            "source": "remembered_discovery",
            "provider_key": provider_key or None,
            "image_id": image.get("image_id"),
            "width": image.get("width"),
            "height": image.get("height"),
            "image_url": image.get("image_url") or image.get("url"),
        }


def _choice_summary(choice: Mapping[str, Any]) -> dict[str, Any]:
    return {key: choice[key] for key in _COVER_CHOICE_KEYS if choice.get(key) is not None}


def _decision_route(
    decision: _FullAutoTrackDecision | None,
    note: str | None,
    reviewer: Mapping[str, Any] | None,
) -> str | None:
    if decision is None:
        return None
    if isinstance(reviewer, Mapping) and reviewer.get("action") in {
        "approved",
        "already_approved",
    }:
        return "reviewer"
    if note in _NAMED_ROUTES:
        return note
    if decision.release_preserved:
        return "identity"
    if note == "identity":
        return "identity"
    return "album" if decision.locked_fields else "full"


def _approval_origin(
    note: str | None, reviewer: Mapping[str, Any] | None, decision: _FullAutoTrackDecision
) -> str:
    if isinstance(reviewer, Mapping) and reviewer.get("action") in {
        "approved",
        "already_approved",
    }:
        return "reviewer_decision"
    if note == "manual":
        return "manual"
    if note in {"replay", "refresh"}:
        return "existing_full_auto"
    return "full_auto"


def _planned_writes(
    current: Mapping[str, object], proposed: Mapping[str, object]
) -> dict[str, dict[str, object]]:

    write: dict[str, dict[str, object]] = {}
    for name in _WRITTEN_FIELDS:
        before = current.get(name)
        after = proposed.get(name)
        if after is None:
            continue
        if isinstance(after, str) or isinstance(before, str):
            changed = metadata_write_differs(None if before is None else str(before), str(after))
        else:
            changed = before != after
        if changed:
            write[name] = {"current": before, "planned": after}
    return write
