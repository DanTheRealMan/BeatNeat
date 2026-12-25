"""Apply the same local Plex sidecar workflow across interfaces."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from beatneat import platform_paths
from beatneat.application.companion_files import CompanionFileError
from beatneat.application.library_boundaries import (
    available_mutation_roots,
    containing_mutation_root,
)
from beatneat.application.metadata_mutation import MetadataMutationError, capture_source_identity
from beatneat.application.path_readiness import settings_backup_root, settings_max_path
from beatneat.application.plex_nfo_planning import (
    NfoKind,
    PlexNfoPlan,
    plan_plex_nfo,
    read_nfo_file,
)
from beatneat.application.plex_nfo_transactions import PlexNfoTransactions
from beatneat.config import UserSettings
from beatneat.db.plex_nfo_repository import PREVIEW_SECONDS, PlexNfoEvent
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.domain.plex_music_nfo import PLEX_NFO_SUPPORT_NOTE

from .plex_nfo_check import field_comparison, inspect_plex_nfo

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

type Progress = Callable[[int, int, str], None]


class PlexNfoOperations:
    def __init__(self, service: AutomationService) -> None:
        self._service = service
        self._transactions = PlexNfoTransactions(service.session_factory)

    def audit(self, path: Path, kind: str, *, progress: Progress | None = None) -> dict[str, Any]:
        """Show one sidecar's proposed location and fields without recording a preview."""

        settings = self._enabled_settings()
        try:
            plan = self._plan(path, _nfo_kind(kind), settings, progress)
        except CompanionFileError as exc:
            raise ValueError(str(exc)) from exc
        return {"status": "review", **_proposal(plan), "existing_xml": _existing_xml(plan)}

    def preview(
        self, path: Path, kind: str, *, replace_existing: bool, progress: Progress | None = None
    ) -> dict[str, Any]:
        settings = self._enabled_settings()
        try:
            plan = self._plan(path, _nfo_kind(kind), settings, progress)
            proposal = _proposal(plan)
            if proposal["action"] == "unchanged":
                raise ValueError("The existing Plex sidecar already matches the generated XML.")
            self._require_space(plan, undo=False, reserve=False)
            event = self._transactions.preview(
                plan, replace_existing=replace_existing, max_path=settings_max_path(settings)
            )
        except CompanionFileError as exc:
            raise ValueError(str(exc)) from exc
        return {
            "status": "ready",
            "confirmation_id": event.operation_id,
            "expires_at": datetime.fromtimestamp(
                event.occurred_at + PREVIEW_SECONDS, UTC
            ).isoformat(),
            **proposal,
        }

    def execute(self, confirmation_id: str, *, progress: Progress | None = None) -> dict[str, Any]:
        settings = self._enabled_settings()
        events = self._transactions.store.transaction(confirmation_id)
        if len(events) != 1 or events[0].phase != "PREVIEWED":
            raise ValueError("Preview this NFO again to confirm the current files.")
        try:
            reviewed = PlexNfoPlan.deserialize(events[0].plan_document)
            plan = self._plan(reviewed.owner.path, reviewed.kind, settings, progress)
            self._require_space(plan, undo=False)
            event = self._transactions.execute(
                plan, confirmation_id, max_path=settings_max_path(settings)
            )
        except CompanionFileError as exc:
            raise ValueError(str(exc)) from exc
        return _receipt(plan, event)

    def undo(self, operation_id: str) -> dict[str, Any]:
        settings = self._service._settings()
        events = self._transactions.store.transaction(operation_id)
        if not events or events[-1].phase not in {"COMMITTED", "UNDO_ABORTED"}:
            raise ValueError("Select a committed NFO receipt to undo.")
        try:
            plan = PlexNfoPlan.deserialize(events[-1].plan_document)
            self._require_space(plan, undo=True)
            event = self._transactions.undo(operation_id, max_path=settings_max_path(settings))
        except CompanionFileError as exc:
            raise ValueError(str(exc)) from exc
        return _receipt(plan, event)

    def check(self, operation_id: str) -> dict[str, Any]:
        try:
            plan = self._transactions.committed_plan(operation_id)
            if capture_source_identity(plan.owner.path) != plan.owner:
                raise CompanionFileError("The scanned track changed after the sidecar was written.")
        except (CompanionFileError, MetadataMutationError, OSError) as exc:
            raise ValueError(str(exc)) from exc
        settings, client, mapper = self._service._configured_plex()
        if not settings.plex_library_key:
            raise ValueError("Choose the mapped Plex music library first.")
        read = inspect_plex_nfo(
            client,
            library_key=settings.plex_library_key,
            path=mapper.to_plex(plan.owner.path),
            payload=plan.payload,
        )
        return {
            "status": "checked" if read.rating_key is not None else "unavailable",
            "kind": plan.kind,
            "operation_id": operation_id,
            "rating_key": read.rating_key,
            "fields": field_comparison(plan.payload, read.observed),
            "message": read.message,
            "interpretation": (
                "The check compares what Plex shows now. A matching value can also come "
                "from another source."
            ),
        }

    def _enabled_settings(self) -> UserSettings:
        settings = self._service._settings()
        if not settings.plex_music_nfo_enabled:
            raise ValueError(
                "Enable Plex music sidecars in Settings > Plex and media servers > Sync."
            )
        return settings

    def _plan(
        self, path: Path, kind: NfoKind, settings: UserSettings, progress: Progress | None
    ) -> PlexNfoPlan:
        with self._service.session_factory() as session:
            record = InventoryRepository(session).get_by_path(path)
            roots = RootRepository(session).list_roots()
        if record is None or record.status == "unavailable":
            raise ValueError("Select an available scanned track for the NFO.")
        root = containing_mutation_root(record.path, roots, settings)
        if root is None:
            raise ValueError("The track is outside the available library folders.")
        backup = settings_backup_root(settings)
        if backup is None or any(
            backup.is_relative_to(candidate) or candidate.is_relative_to(backup)
            for candidate in available_mutation_roots(roots, settings)
        ):
            raise ValueError("Choose a recovery folder outside your library in Settings.")
        return plan_plex_nfo(
            self._service.session_factory, record.path, root, backup, kind, progress=progress
        )

    def _require_space(self, plan: PlexNfoPlan, *, undo: bool, reserve: bool = True) -> None:
        original_bytes = 0 if plan.existing is None else plan.existing.identity.size_bytes
        count = 1 if undo or plan.existing is None else 2
        capacity = self._service._recovery_capacity(
            platform_paths.managed_path(plan.backup_root),
            planned_file_count=count,
            planned_bytes=len(plan.payload.to_bytes()) + (0 if undo else original_bytes),
            reserve=reserve,
        )
        self._service._require_recovery_capacity(capacity)


def _nfo_kind(kind: str) -> NfoKind:
    if kind not in {"artist", "album"}:
        raise ValueError("Choose an artist or album NFO.")
    return cast(NfoKind, kind)


def _proposal(plan: PlexNfoPlan) -> dict[str, Any]:
    document = plan.document()
    action = "create"
    if plan.existing is not None:
        existing = plan.existing.identity
        action = (
            "unchanged"
            if (existing.size_bytes, existing.sha256_hex)
            == (document["size_bytes"], document["sha256"])
            else "replace"
        )
    return {
        "kind": plan.kind,
        "path": str(plan.target),
        "action": action,
        "existing": document["existing"],
        "scope_track_count": plan.owner_count,
        "size_bytes": document["size_bytes"],
        "sha256": document["sha256"],
        "xml": plan.payload.to_bytes().decode(),
        "plex_support": PLEX_NFO_SUPPORT_NOTE,
    }


def _existing_xml(plan: PlexNfoPlan) -> str | None:
    """0.9.9: the text of the sidecar that is there now, to compare it with the new one. None
    without a file, and for one that is not UTF-8 text or changed since the plan was made."""

    if plan.existing is None:
        return None
    try:
        snapshot, data = read_nfo_file(plan.target)
        return data.decode("utf-8-sig") if snapshot == plan.existing else None
    except (CompanionFileError, MetadataMutationError, OSError, UnicodeDecodeError):
        return None


def _receipt(plan: PlexNfoPlan, event: PlexNfoEvent) -> dict[str, Any]:
    return {
        "status": event.phase.lower(),
        "operation_id": event.operation_id,
        "path": str(plan.target),
        "kind": plan.kind,
        "action": "create" if plan.existing is None else "replace",
        "undo": (
            {"operation": "plex.nfo.undo", "operation_id": event.operation_id}
            if event.phase == "COMMITTED"
            else None
        ),
    }
