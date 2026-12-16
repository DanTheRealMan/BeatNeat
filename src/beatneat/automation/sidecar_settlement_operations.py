"""Compare two local sidecar states and confirm one explicit choice."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from beatneat.application.companion_files import CompanionFileError
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.path_readiness import settings_max_path
from beatneat.application.plex_nfo_planning import NfoFileSnapshot, read_sidecar_file
from beatneat.application.plex_nfo_transactions import active_backup_path
from beatneat.application.sidecar_settlements import (
    SettlementPreview,
    SidecarSettlements,
    settlement_choices,
)
from beatneat.db.plex_nfo_repository import PREVIEW_SECONDS
from beatneat.db.sidecar_settlements import Settlement
from beatneat.providers.artwork import _image_type_from_signature, validate_artwork_bytes
from beatneat.providers.http import ProviderResponseError

from .album_cover_operations import _picture

if TYPE_CHECKING:
    from .service import AutomationService


def _time(seconds: int) -> str:
    return datetime.fromtimestamp(seconds, UTC).isoformat()


def _display(data: bytes, *, nfo: bool) -> dict[str, str]:
    # Opaque files may be worth restoring even when they cannot be displayed.
    # Never parse XML or hand a file name to a browser or image decoder.
    unavailable = {"message": "This file can't be shown"}
    if nfo:
        try:
            value = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            return unavailable
        if any(not c.isprintable() and c not in "\n\t\r" for c in value):
            return unavailable
        return {
            "text": value[:16384],
            "message": "First 16,384 characters" if len(value) > 16384 else "",
        }
    mime = _image_type_from_signature(data)
    if mime is None:
        return unavailable
    try:
        validate_artwork_bytes(url="", data=data, content_type=mime)
        return {"picture": _picture(data, formats=("JPEG", "PNG", "WEBP"))}
    except (ProviderResponseError, ValueError):
        return unavailable


def _shown(
    preview: SettlementPreview, snapshot: NfoFileSnapshot | None, *, earlier: bool
) -> dict[str, Any]:
    original = preview.plan.existing if earlier else snapshot
    if snapshot is None:
        if original is not None:
            return {
                "state": "unverified",
                "message": "The earlier file has no verified recovery copy.",
            }
        return {"state": "absent", "message": "No file"}
    proof = snapshot.identity
    try:
        seen, data = read_sidecar_file(proof.path, maximum_bytes=proof.size_bytes)
        if seen != snapshot:
            raise ValueError("The file changed. Check both files again.")
    except (CompanionFileError, MetadataMutationError, OSError) as error:
        raise ValueError("The file could not be read. Check the folder and try again.") from error
    modified = original.identity.modified_time_ns if original else proof.modified_time_ns
    return {
        "state": "present",
        "name": preview.plan.target.name,
        "size_bytes": proof.size_bytes,
        "modified_at": _time(modified // 1_000_000_000),
        "sha256": proof.sha256_hex,
        **_display(data, nfo=preview.event.family == "plex_nfo"),
    }


class SidecarSettlementOperations:
    def __init__(self, service: AutomationService) -> None:
        self._service = service
        self._runner = SidecarSettlements(
            service.session_factory,
            max_path=settings_max_path(service._settings()),
            reserve=self._reserve,
        )

    def _reserve(self, root: Path, amount: int) -> None:
        self._service._require_recovery_capacity(
            self._service._recovery_capacity(
                root, planned_file_count=1, planned_bytes=amount, reserve=True
            )
        )

    def preview(self, operation_id: str) -> dict[str, Any]:
        preview = self._runner.preview(operation_id)
        event, plan = preview.event, preview.plan
        current = _shown(preview, preview.current, earlier=False)
        earlier = _shown(preview, preview.earlier, earlier=True)
        recovery = active_backup_path(plan, plan.backup_path(event.operation_id, "saved-2")).parent
        details = [str(plan.target), f"Receipt {operation_id}"]
        for label, shown in (("In the folder", current), ("Earlier", earlier)):
            if shown["state"] == "present":
                details.append(
                    f"{label} · {shown['size_bytes']:,} bytes · {shown['modified_at']} · "
                    f"SHA-256 {shown['sha256']}"
                )
            else:
                details.append(f"{label} · {shown['message']}")
        if preview.can_restore and preview.current is not None:
            details.append(f"A displaced file goes to {recovery}.")
        return {
            "status": "ready",
            "family": event.family,
            "operation_id": operation_id,
            "confirmation_id": event.operation_id,
            "expires_at": _time(event.occurred_at + PREVIEW_SECONDS),
            "target": str(plan.target),
            "recovery_folder": str(recovery),
            "current": current,
            "earlier": earlier,
            "choices": settlement_choices(
                event.family,
                current=preview.current is not None,
                earlier=preview.earlier is not None,
                can_restore=preview.can_restore,
            ),
            "details": "\n".join(details),
            "media_changed": False,
        }

    def execute(self, confirmation_id: str, choice: str) -> dict[str, Any]:
        return self._receipt(self._runner.execute(confirmation_id, choice))

    def undo(self, operation_id: str) -> dict[str, Any]:
        return self._receipt(self._runner.undo(operation_id))

    def _receipt(self, result: Settlement) -> dict[str, Any]:
        plan = self._runner.parent_plan(result)
        status = result.phase.lower()
        message = {
            "KEPT": "Kept the folder as shown. No file changed.",
            "SETTLED": "Put the earlier file back."
            if plan.existing
            else "Moved the file into recovery.",
            "UNDONE": "Restored the folder as it was before the choice.",
        }[result.phase]
        return {
            "status": status,
            "operation_id": result.operation_id,
            "parent_operation_id": result.parent_operation_id,
            "target": str(plan.target),
            "message": message,
            "media_changed": result.phase != "KEPT",
            "recovery_folder": str(
                active_backup_path(plan, plan.backup_path(result.operation_id, "saved-2")).parent
            ),
            "undo_operation": "history.sidecar_settlement.undo"
            if result.phase == "SETTLED"
            else None,
        }
