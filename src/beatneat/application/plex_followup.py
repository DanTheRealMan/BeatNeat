"""Shared scope and retry rules for automatic Plex follow-up."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    capture_source_identity,
    receipt_from_event,
)
from beatneat.application.overnight_measure import OvernightSettings
from beatneat.application.plex_attention import (
    REQUEST_FAILED,
    RETRY_STEPS,
    AttentionNote,
    after_same_retry,
    is_kept,
    kept_index,
    kept_remainder,
    note_from_item,
    sentence_cut,
)
from beatneat.application.plex_integration import PlexIntegrationError, PlexPathMapper
from beatneat.application.plex_sync_reply import sync_reply
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.plex_followup_repository import (
    MAX_PENDING_PATHS,
    PlexAwaitingProjection,
    PlexFollowUpScope,
    PlexKeptArtist,
    PlexNightlyRetry,
)
from beatneat.db.repositories import InventoryRepository
from beatneat.db.settings_repository import (
    plex_configuration_digest,
    plex_configuration_signature,
)
from beatneat.filesystem.path_identity import library_key

if TYPE_CHECKING:
    from beatneat.config import UserSettings
    from beatneat.db.engine import SessionFactory

MAX_NIGHTLY_ATTEMPTS = 3
_NIGHTLY_BACKOFF_SECONDS = 300


def automatic_plex_profile(settings: UserSettings) -> str | None:
    if not settings.plex_enabled or settings.plex_sync_mode != "automatic":
        return None
    configuration = plex_configuration_signature(settings)
    return plex_configuration_digest(configuration) if all(configuration) else None


def nightly_window(settings: UserSettings, now: datetime, checked: date | None) -> date | None:
    """Return the date of the active overnight window until its check has completed."""
    if not settings.plex_nightly_followup:
        return None
    window = OvernightSettings(
        start=settings.overnight_measure_start, end=settings.overnight_measure_end
    ).window_containing(now)
    return None if window is None or window.date() == checked else window.date()


@dataclass(slots=True)
class NightlyAttempts:
    """Permit a few spaced tries when the initial change query is unavailable."""

    _key: tuple[str, date] | None = None
    _count: int = 0
    _next_at: float = 0.0

    def start(self, profile: str, window: date, *, now: float) -> bool:
        if self._key != (profile, window):
            self._key = profile, window
            self._count = 0
            self._next_at = now
        if self._count >= MAX_NIGHTLY_ATTEMPTS or now < self._next_at:
            return False
        self._count += 1
        self._next_at = now + _NIGHTLY_BACKOFF_SECONDS
        return True


@dataclass(frozen=True, slots=True)
class PlexNightlyProbe:
    watermark: str | None
    added: int
    unfinished_moves: tuple[Path, ...]
    indexed_paths: tuple[Path, ...] = ()


@dataclass(frozen=True, slots=True)
class AutomaticTargets:
    paths: tuple[Path, ...]
    pending_discovery: tuple[Path, ...]
    skipped: int
    outside_mapping: int
    waiting_for_projection: tuple[PlexAwaitingProjection, ...] = ()


def automatic_targets(
    session_factory: SessionFactory,
    settings: UserSettings,
    paths: tuple[Path, ...],
    pending_discovery: tuple[Path, ...],
    projections: tuple[PlexAwaitingProjection, ...] = (),
) -> AutomaticTargets:
    """Resolve the inventory spelling of each path and skip paths Plex cannot take."""
    if not settings.plex_windows_root or not settings.plex_server_root:
        raise ValueError("Configure the Windows-to-Plex music root mapping first.")
    mapper = PlexPathMapper(settings.plex_windows_root, settings.plex_server_root)
    chosen: dict[Path, Path] = {}
    outside_mapping = 0
    waiting: list[PlexAwaitingProjection] = []
    by_path = {entry.path: entry for entry in projections}
    store = FileTransactionEventStore(session_factory)
    with session_factory() as session:
        inventory = InventoryRepository(session)
        for path in paths:
            if (entry := by_path.get(path)) is not None:
                status = _projected_target(store, entry)
                if status == "waiting":
                    waiting.append(entry)
                if status != "ready":
                    continue
            mapped = Path(library_key(path))
            record = inventory.get_by_path(mapped)
            if record is None and mapped != path:
                record = inventory.get_by_path(path)
            if record is None or record.status == "unavailable":
                continue
            try:
                mapper.to_plex(record.path)
            except PlexIntegrationError:
                outside_mapping += 1
                continue
            chosen[path] = record.path
    return AutomaticTargets(
        tuple(dict.fromkeys(chosen.values())),
        tuple(dict.fromkeys(chosen[path] for path in pending_discovery if path in chosen)),
        len(paths) - len(chosen) - len(waiting),
        outside_mapping,
        tuple(waiting),
    )


def _projected_target(
    store: FileTransactionEventStore, entry: PlexAwaitingProjection
) -> Literal["waiting", "ready", "stale"]:
    events = store.load_transaction(entry.operation_id)
    if not events or events[-1].transaction_kind != "file_apply":
        return "stale"
    latest = events[-1]
    if latest.payload.get("target") != str(entry.path) or latest.payload.get("source") != str(
        entry.source
    ):
        return "stale"
    if latest.event_type in {"FILESYSTEM_COMMITTED", "PROJECTION_INTENT", "PROJECTION_UPDATED"}:
        return "waiting"
    if latest.event_type == "RECOVERY_REQUIRED" and not latest.payload.get("recovery_resolution"):
        return "waiting"
    if latest.event_type != "COMMITTED":
        return "stale"
    try:
        receipt = receipt_from_event(latest, verify_current_files=False)
        current = capture_source_identity(entry.path)
    except (OSError, ValueError, MetadataMutationError):
        return "stale"
    return (
        "ready"
        if (current.size_bytes, current.sha256_hex)
        == (receipt.after.size_bytes, receipt.after.sha256_hex)
        else "stale"
    )


def merge_followup_scopes(scopes: tuple[PlexFollowUpScope, ...]) -> PlexFollowUpScope | None:
    if not scopes:
        return None
    paths = tuple(dict.fromkeys(path for scope in scopes for path in scope.paths))[
        :MAX_PENDING_PATHS
    ]
    discovery = {
        path for scope in scopes if scope.scan_required for path in (scope.discovery or scope.paths)
    }
    catalog_pending = {path for scope in scopes for path in scope.catalog_pending}
    return PlexFollowUpScope(
        paths=paths,
        scan_required=bool(discovery),
        former_paths=tuple(dict.fromkeys(path for scope in scopes for path in scope.former_paths))[
            :MAX_PENDING_PATHS
        ],
        discovery=tuple(path for path in paths if path in discovery),
        catalog_pending=tuple(path for path in paths if path in catalog_pending),
        projections=tuple(
            {
                entry.path: entry
                for scope in scopes
                for entry in scope.projections
                if entry.path in paths
            }.values()
        ),
        watermark=min(
            (scope.watermark for scope in scopes if scope.watermark is not None),
            key=int,
            default=None,
        ),
    )


def plan_nightly_scope(
    scopes: tuple[PlexFollowUpScope, ...],
    retries: tuple[PlexNightlyRetry, ...],
    probe: PlexNightlyProbe,
) -> PlexFollowUpScope | None:
    """Retry known unfinished paths; Plex's changed items narrow their folder scans."""
    if probe.unfinished_moves:
        scopes += (
            PlexFollowUpScope(
                paths=probe.unfinished_moves,
                discovery=probe.unfinished_moves,
                scan_required=True,
            ),
        )
    merged = merge_followup_scopes(scopes)
    if merged is None:
        return None
    exhausted = {entry.path for entry in retries if entry.attempts >= MAX_NIGHTLY_ATTEMPTS}
    paths = tuple(path for path in merged.paths if path not in exhausted)
    if not paths:
        return None
    discovered = {library_key(path) for path in probe.indexed_paths}
    discovery = tuple(
        path
        for path in merged.discovery
        if path not in exhausted and library_key(path) not in discovered
    )
    return merged.model_copy(
        update={"paths": paths, "discovery": discovery, "scan_required": bool(discovery)}
    )


def followup_notes(
    result: Mapping[str, object],
    paths: tuple[Path, ...],
    kept: Iterable[PlexKeptArtist] = (),
    earlier: Mapping[Path, AttentionNote] | None = None,
) -> dict[Path, AttentionNote]:
    """Why each of these paths still needs you after a sync (0.9.7: its attention item's own
    words and steps), for the paths the result names, unless a request failed for the whole
    scope. An artist difference whose Plex artist you kept (``kept``) needs nothing, unless
    Plex also differs in another tag (then that tag needs you). ``earlier``: the notes these
    paths had before this sync (an artist difference back in the same words is not offered
    another comparison)."""
    notes: dict[Path, AttentionNote] = {}
    # The result names the paths it was given: match their text first, then by path identity.
    by_text = {str(path): path for path in paths}
    expected: set[Path] | None = None
    named: set[Path] = set()
    index = kept_index(kept)
    for key in ("attention_items", "failed_items"):
        items = result.get(key)
        if isinstance(items, list):
            for item in items:
                if not isinstance(item, dict) or not isinstance(text := item.get("path"), str):
                    continue
                path = by_text.get(text)
                if path is None:
                    if expected is None:
                        expected = set(paths)
                    candidate = Path(text)
                    if candidate not in expected:
                        continue
                    path = candidate
                named.add(path)
                note = note_from_item(item, path)
                if is_kept(note, index):
                    remainder = kept_remainder(note)
                    if remainder is not None:
                        notes[path] = remainder
                    continue
                notes[path] = after_same_retry(note, None if earlier is None else earlier.get(path))
    from beatneat.ui.messages_tools_plex import PLEX_SYNC_UNCONFIRMED

    reply = sync_reply(paths, result)
    unnamed = reply.pending - named
    for path in paths:
        if path not in unnamed:
            continue
        notes[path] = AttentionNote(
            path=path,
            kind=REQUEST_FAILED,
            message="Plex could not complete the update."
            if path in reply.failed
            else PLEX_SYNC_UNCONFIRMED.text,
            steps=RETRY_STEPS,
        )
    return notes


def followup_failures(
    result: Mapping[str, object],
    paths: tuple[Path, ...],
    kept: Iterable[PlexKeptArtist] = (),
) -> dict[Path, str]:
    """Use only the paths named by the result, unless a request failed for the whole scope."""
    return {path: note.message for path, note in followup_notes(result, paths, kept).items()}


def restrict_followup_scope(
    scope: PlexFollowUpScope, paths: tuple[Path, ...]
) -> PlexFollowUpScope | None:
    if not paths:
        return None
    selected = set(paths)
    return scope.model_copy(
        update={
            "paths": paths,
            "discovery": tuple(path for path in scope.discovery if path in selected),
            "catalog_pending": tuple(path for path in scope.catalog_pending if path in selected),
            "projections": tuple(entry for entry in scope.projections if entry.path in selected),
        }
    )


def settle_nightly_retries(
    earlier: tuple[PlexNightlyRetry, ...],
    window: date,
    paths: tuple[Path, ...],
    failures: Mapping[Path, str],
) -> tuple[PlexNightlyRetry, ...]:
    """Count failed attempts on distinct nights and forget files that now sync."""
    entries = {entry.path: entry for entry in earlier}
    for path in paths:
        last = entries.get(path)
        if path not in failures:
            entries.pop(path, None)
        elif last is None or last.window != window:
            entries[path] = PlexNightlyRetry(
                path=path,
                window=window,
                attempts=min(MAX_NIGHTLY_ATTEMPTS, 1 if last is None else last.attempts + 1),
                reason=sentence_cut(failures[path], 300),
            )
    return tuple(entries.values())[:MAX_PENDING_PATHS]
