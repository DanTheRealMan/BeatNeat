"""Bounded overnight checks for unfinished automatic Plex updates."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from beatneat.application.plex_attention import (
    NOT_IN_PLEX,
    AttentionNote,
    notes_for,
    replace_notes,
)
from beatneat.application.plex_followup import (
    MAX_NIGHTLY_ATTEMPTS,
    NightlyAttempts,
    PlexNightlyProbe,
    automatic_plex_profile,
    automatic_targets,
    followup_notes,
    merge_followup_scopes,
    nightly_window,
    plan_nightly_scope,
    restrict_followup_scope,
    settle_nightly_retries,
)
from beatneat.application.plex_integration import PlexIntegrationError
from beatneat.automation.plex_scan_sweep_operations import PlexScanSweepMonitor
from beatneat.automation.rename_user_data import OPEN_STATES, _successor
from beatneat.db.plex_followup_repository import (
    PlexAttentionDocument,
    PlexAttentionRepository,
    PlexFollowUpCheckpoint,
    PlexFollowUpRepository,
    PlexFollowUpScope,
)
from beatneat.db.plex_playlist_carry_repository import OPEN_EVENTS, PlexPlaylistCarryStore
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.filesystem.path_identity import library_key
from beatneat.logging import diagnostic_event

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

_NIGHTLY_LIMIT = 500


def stored_attention(service: AutomationService, profile: str) -> PlexAttentionDocument | None:
    """The notes and kept Plex artists of this configured library (0.9.7; none when
    unreadable: a damaged document asks about every file again)."""
    try:
        return PlexAttentionRepository(service.session_factory).load(profile)
    except ValueError as error:
        diagnostic_event(
            "plex_automatic_sync", stage="attention_read_failed", kind=type(error).__name__
        )
        return None


def sync_notes(
    service: AutomationService,
    profile: str,
    result: dict[str, Any],
    paths: tuple[Path, ...],
) -> dict[Path, AttentionNote]:
    """Why each of ``paths`` still needs you after this sync, with the kept artists and the
    notes they had before (an artist difference back in the same words offers Review and
    Keep, not another comparison)."""
    document = stored_attention(service, profile)
    return followup_notes(
        result,
        paths,
        () if document is None else document.kept,
        notes_for(document, paths),
    )


def save_followup_notes(
    service: AutomationService,
    profile: str,
    compared: tuple[Path, ...],
    notes: dict[Path, AttentionNote],
) -> None:
    """Keep why the compared files that still need you do (0.9.7, ``plex-attention-<profile>``)."""
    try:
        PlexAttentionRepository(service.session_factory).update(
            profile, lambda document: replace_notes(document, compared, notes)
        )
    except ValueError as error:
        diagnostic_event(
            "plex_automatic_sync", stage="attention_write_failed", kind=type(error).__name__
        )


def probe_nightly_plex(service: AutomationService, previous: str | None) -> PlexNightlyProbe:
    """Ask for Plex's latest key and recover known unfinished movers through their journals."""
    settings, client, mapper = service._configured_plex()
    library = str(settings.plex_library_key)
    reader = client.with_read_retry(None)
    latest = reader.latest_track_rating_key(library)
    if latest is not None and len(latest) > 20:
        raise ValueError("Plex returned an invalid track key.")
    floor = previous or "0"
    added = 0
    indexed: tuple[Path, ...] = ()
    if latest is not None and int(latest) > int(floor):
        listing = reader.list_tracks_added_after(
            library, after_rating_key=floor, max_tracks=_NIGHTLY_LIMIT
        )
        added = len(listing.tracks)
        indexed = tuple(
            dict.fromkeys(
                Path(local)
                for track in listing.tracks
                for path in (track.file_paths or (track.file_path,))
                if (local := mapper.to_windows(path)) is not None
            )
        )
    unfinished: list[Path] = []
    if settings.plex_playlist_carry:
        playlist_entries = PlexPlaylistCarryStore(service.session_factory).list_recent(
            states=OPEN_EVENTS, limit=_NIGHTLY_LIMIT
        )
        unfinished.extend(
            Path(entry.successor_path) for entry in playlist_entries if entry.successor_path
        )
    if settings.plex_rename_user_data_carry == "carry":
        entries = (
            service._rename_user_data()._journal().head_entries(OPEN_STATES, limit=_NIGHTLY_LIMIT)
        )
        unfinished.extend(Path(path) for entry in entries if (path := _successor(entry)))
    return PlexNightlyProbe(
        latest, added, tuple(dict.fromkeys(unfinished))[:_NIGHTLY_LIMIT], indexed
    )


class ServerPlexNightlyCheck:
    """Drive the shared overnight scope from the API server's writer scheduler."""

    def __init__(
        self,
        service: AutomationService,
        *,
        now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.service = service
        self._now = now
        self._monotonic = monotonic
        self._attempts = NightlyAttempts()

    def _cannot_write(self) -> bool:
        return not bool(getattr(self.service.writer_lease, "held", False)) or (
            self.service._update_checks_paused()
        )

    def step(self) -> dict[str, str] | None:
        service = self.service
        # 0.9.7: the background BPM, key and mood tag read gives way instead (it waits while
        # this follow-up's write runs).
        if self._cannot_write() or service.activity.activities_in_flight(include_background=False):
            return None
        settings = service._settings()
        now = self._now()
        if nightly_window(settings, now, None) is None:
            return None
        profile = automatic_plex_profile(settings)
        if profile is None:
            return None
        repository = PlexFollowUpRepository(service.session_factory)
        state = repository.load(profile) or PlexFollowUpCheckpoint()
        original = state
        night = nightly_window(settings, now, state.overnight_window)
        if night is None or state.paused is not None:
            return None
        if not self._attempts.start(profile, night, now=self._monotonic()):
            return None
        # Register in the usual drain and Plex operation lane before network or checkpoint work.
        with service.activity.track("plex.sync.execute", transport="scheduled"):
            try:
                probe = probe_nightly_plex(service, state.overnight_watermark)
            except (PlexIntegrationError, ValueError, OSError) as exc:
                diagnostic_event(
                    "plex_automatic_sync", stage="nightly_unavailable", kind=type(exc).__name__
                )
                return {"status": "Plex did not answer"}
            scopes = state.pending + ((state.failed,) if state.failed is not None else ())
            scope = plan_nightly_scope(scopes, state.nightly_retries, probe)
            if self._cannot_write() or automatic_plex_profile(service._settings()) != profile:
                return None
            if scope is not None:
                outcome = self._check_scope(scope, profile)
                if outcome is None:
                    return None
                failures, waiting = outcome
                attempted = tuple(path for path in scope.paths if path not in waiting)
                retries = settle_nightly_retries(state.nightly_retries, night, attempted, failures)
                retained = (
                    restrict_followup_scope(
                        state.failed,
                        tuple(path for path in state.failed.paths if path not in scope.paths),
                    )
                    if state.failed is not None
                    else None
                )
                failed = restrict_followup_scope(
                    scope,
                    tuple(path for path in scope.paths if path in failures or path in waiting),
                )
                state = state.model_copy(
                    update={
                        "pending": (),
                        "failed": merge_followup_scopes(
                            tuple(item for item in (retained, failed) if item is not None)
                        ),
                        "nightly_retries": retries,
                    }
                )
                activity = WorkflowActivityEventStore(service.session_factory)
                for entry in retries:
                    if entry.attempts >= MAX_NIGHTLY_ATTEMPTS and entry.window == night:
                        activity.append(
                            operation_kind="plex_sync",
                            event_type="FAILED",
                            operation_id=uuid4().hex,
                            source_path=entry.path,
                            # 0.9.7: the whole reason (the stored one is shortened).
                            message="Plex needs you after three overnight checks. "
                            + failures.get(entry.path, entry.reason),
                        )
            if self._cannot_write() or automatic_plex_profile(service._settings()) != profile:
                return None
            updated = state.model_copy(
                update={
                    "overnight_window": night,
                    "overnight_watermark": probe.watermark or state.overnight_watermark,
                }
            )
            if not repository.update(
                profile, lambda current: updated if current == original else current
            ):
                return None
        return {"status": "Overnight Plex check complete"}

    def _check_scope(
        self, scope: PlexFollowUpScope, profile: str
    ) -> tuple[dict[Path, str], set[Path]] | None:
        from beatneat.automation.service import _narrow_scan_roots

        service = self.service
        targets = automatic_targets(
            service.session_factory,
            service._settings(),
            scope.paths,
            scope.discovery,
            scope.projections,
        )
        waiting = {entry.path for entry in targets.waiting_for_projection}
        if targets.skipped:
            WorkflowActivityEventStore(service.session_factory).append(
                operation_kind="plex_sync",
                event_type="COMPLETED",
                operation_id=uuid4().hex,
                source_path="Overnight Plex check",
                message=(
                    f"Skipped {targets.skipped:,} files that are outside the Plex mapping or "
                    "no longer available in Library."
                ),
            )
        if not targets.paths:
            return {}, waiting
        scan = bool(targets.pending_discovery)
        options: dict[str, Any] = {
            "scan_required": scan,
            "scan_roots": (
                list(_narrow_scan_roots([path.parent for path in targets.pending_discovery]))
                if scan
                else None
            ),
            "pending_discovery": targets.pending_discovery,
            "new_items_after": scope.watermark,
            "automatic_followup": True,
            "check_catalog": True,
            "is_cancelled": self._cannot_write,
        }
        paths = list(targets.paths)
        try:
            preview = service.preview_plex_sync(paths, **options)
            if preview.get("cancelled") is True:
                return None
            result = service.execute_plex_sync(
                paths, confirmation_id=preview["confirmation_id"], **options
            )
        except (PlexIntegrationError, ValueError, OSError):
            result = {"status": "failed"}
        if result.get("cancelled") is True or self._cannot_write():
            return None
        waiting_sources = {entry.source for entry in targets.waiting_for_projection}
        former = [path for path in scope.former_paths if path not in waiting_sources]
        if former:
            service.rescan_former_plex_folders(
                former,
                covered=[path.parent for path in paths],
                origin="scheduled.plex_followup",
            )
        found = sync_notes(service, profile, result, targets.paths)
        by_identity = {library_key(path): note for path, note in found.items()}
        notes = {
            path: replace(by_identity[library_key(path)], path=path)
            for path in scope.paths
            if library_key(path) in by_identity
        }
        attempted = tuple(path for path in scope.paths if path not in waiting)
        save_followup_notes(service, profile, attempted, notes)
        return {path: note.message for path, note in notes.items()}, waiting


def save_server_followup_result(
    service: AutomationService, scope: PlexFollowUpScope, result: dict[str, Any]
) -> None:
    if result.get("cancelled") is True:
        return
    profile = automatic_plex_profile(service._settings())
    if profile is None:
        return
    repository = PlexFollowUpRepository(service.session_factory)
    notes = sync_notes(service, profile, result, scope.paths)
    failures = {path: note.message for path, note in notes.items()}
    # Only a file Plex has not found waits for a look through the whole library.
    missing = {path for path, note in notes.items() if note.kind == NOT_IN_PLEX}
    failed = restrict_followup_scope(
        scope.model_copy(
            update={"catalog_pending": tuple(path for path in scope.paths if path in missing)}
        ),
        tuple(failures),
    )
    compared = set(scope.paths)

    def update(state: PlexFollowUpCheckpoint) -> PlexFollowUpCheckpoint:
        old = state.failed
        retained = (
            restrict_followup_scope(old, tuple(path for path in old.paths if path not in compared))
            if old is not None
            else None
        )
        return state.model_copy(
            update={
                "failed": merge_followup_scopes(
                    tuple(x for x in (retained, failed) if x is not None)
                )
            }
        )

    repository.update(profile, update)
    save_followup_notes(service, profile, scope.paths, notes)


def start_server_nightly_check(
    service: AutomationService, *, first_delay: float
) -> PlexScanSweepMonitor:
    check = ServerPlexNightlyCheck(service)
    monitor = PlexScanSweepMonitor(
        tick=check.step,
        paused=check._cannot_write,
        first_delay_seconds=first_delay,
        thread_name="mp3-cleaner-plex-nightly",
    )
    monitor.start()
    return monitor
