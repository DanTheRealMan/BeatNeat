"""Local, reviewed album pictures shared by Kodi and the other folder readers."""

from __future__ import annotations

import base64
from collections.abc import Callable
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PIL import Image, ImageOps

from beatneat import platform_paths
from beatneat.application.album_cover_plan import (
    AlbumCoverCheck,
    AlbumCoverPlan,
    album_cover_tracks,
    check_album_cover,
    plan_album_cover,
)
from beatneat.application.album_cover_transactions import AlbumCoverTransactions
from beatneat.application.companion_files import CompanionFileError
from beatneat.application.kodi_cover_guidance import COVER_GUIDANCE, UNDO_GUIDANCE
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.path_readiness import settings_max_path
from beatneat.application.plex_nfo_planning import read_sidecar_file
from beatneat.application.reviewed_cover_store import reviewed_cover_store_for
from beatneat.db.plex_nfo_repository import PREVIEW_SECONDS, PlexNfoEvent

if TYPE_CHECKING:
    from .service import AutomationService


def _picture(data: bytes, *, formats: tuple[str, ...] = ("JPEG",)) -> str:
    """Display only a bounded, metadata-free thumbnail of the validated image."""
    try:
        with Image.open(BytesIO(data), formats=formats) as source:
            source.thumbnail((512, 512), Image.Resampling.LANCZOS)
            picture = ImageOps.exif_transpose(source).convert("RGB")
            picture.info.clear()
            result = BytesIO()
            picture.save(result, format="PNG")
            return base64.b64encode(result.getvalue()).decode("ascii")
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        raise ValueError("The album picture could not be displayed safely.") from error


def _proposal(plan: AlbumCoverCheck) -> dict[str, Any]:
    existing = plan.existing.identity if plan.existing is not None else None
    if existing is None:
        state, reason = "new", "Save the reviewed JPEG beside the album."
    elif (existing.size_bytes, existing.sha256_hex) == (plan.size_bytes, plan.sha256):
        state, reason = "unchanged", "The folder already has this exact picture."
    else:
        state, reason = "replace", "Review both pictures before replacing the shared cover."
    if plan.ignored_names:
        names = ", ".join(plan.ignored_names)
        pronoun = "it" if len(plan.ignored_names) == 1 else "them"
        choice = f"Save {plan.target.name} beside {pronoun}." if state == "new" else reason
        reason = f"Kodi doesn't show {names}. BeatNeat leaves {pronoun} untouched. {choice}"
    return {
        "device": plan.device,
        "path": str(plan.owner.path),
        "target": str(plan.target),
        "album": plan.album,
        "state": state,
        "reason": reason,
        "ignored_names": list(plan.ignored_names),
        "size_bytes": plan.size_bytes,
        "sha256": plan.sha256,
        "existing_size_bytes": existing.size_bytes if existing is not None else None,
    }


def _receipt(plan: AlbumCoverPlan, event: PlexNfoEvent) -> dict[str, Any]:
    undone = event.phase == "UNDONE"
    action = (
        "Restored the previous picture" if plan.existing is not None else "Removed the new cover"
    )
    if not undone:
        action = "Saved the album cover"
    guidance = UNDO_GUIDANCE if undone else COVER_GUIDANCE
    if not undone and plan.existing is None:
        guidance += " Preview the scan with this receipt or use Kodi's Update library."
    return {
        "operation_id": event.operation_id,
        "status": "undone" if undone else "written",
        "album": plan.album,
        "target": str(plan.target),
        "message": (
            f"{action} for {plan.album}. {guidance} "
            "The local change stays in place if Kodi is offline."
        ),
    }


def _unverified(error: BaseException | None) -> bool:
    return isinstance(error, (OSError, MetadataMutationError))


def _reason(error: Exception) -> str:
    if _unverified(error):
        return "The album or recovery files could not be verified. Check Activity."
    return str(error).replace("NFO", "album cover")


class AlbumCoverOperations:
    def __init__(self, service: AutomationService) -> None:
        self._service = service
        self._transactions = AlbumCoverTransactions(service.session_factory, service.paths.data_dir)

    def check(
        self,
        device: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        factory = self._service.session_factory
        settings = self._service._settings()
        store = reviewed_cover_store_for(self._service.paths.data_dir)
        items: list[dict[str, Any]] = []
        outside: set[str] = set()
        tracks = album_cover_tracks(
            factory, settings, device, is_cancelled=is_cancelled, progress=progress, outside=outside
        )
        if tracks is None:
            return {"device": device, "items": [], "count": 0, "total": 0, "cancelled": True}
        if progress is not None:
            progress(0, len(tracks), "Checking the mapped album folders")
        for path, album in tracks:
            if is_cancelled is not None and is_cancelled():
                break
            try:
                plan, _ = check_album_cover(factory, settings, store, device, path)
                items.append(_proposal(plan))
            except (CompanionFileError, MetadataMutationError, ValueError, OSError) as error:
                items.append(
                    {
                        "device": device,
                        "path": str(path),
                        "album": album,
                        "target": str(path.parent),
                        "size_bytes": 0,
                        "existing_size_bytes": None,
                        "state": "held",
                        "reason": _reason(error),
                        # 0.9.9: whether nobody could look, as when the folder's drive is off.
                        "unread": _unverified(error) or _unverified(error.__cause__),
                    }
                )
            if progress is not None:
                progress(len(items), len(tracks), "Checked the album folder")
        return {
            "device": device,
            "items": items,
            "count": len(items),
            "total": len(tracks),
            "cancelled": len(items) < len(tracks),
            # 0.9.9: album folders with a saved picture that no mapping of the device reaches.
            "not_mapped": len(outside),
        }

    def preview(self, device: str, path: Path, *, replace_existing: bool) -> dict[str, Any]:
        settings = self._service._settings()
        try:
            plan, data = plan_album_cover(
                self._service.session_factory,
                settings,
                reviewed_cover_store_for(self._service.paths.data_dir),
                device,
                path,
            )
            proposal = _proposal(plan)
            if proposal["state"] == "unchanged":
                raise ValueError(proposal["reason"])
            current = None
            if plan.existing is not None:
                if not replace_existing:
                    raise ValueError("Choose replacement to compare the existing and new pictures.")
                existing, original = read_sidecar_file(
                    plan.target, maximum_bytes=plan.existing.identity.size_bytes
                )
                if existing != plan.existing:
                    raise ValueError("The previous cover changed. Preview the album again.")
                current = _picture(original)
            new = _picture(data)
            self._require_space(plan, undo=False, reserve=False)
            event = self._transactions.preview(
                plan, replace_existing=replace_existing, max_path=settings_max_path(settings)
            )
        except (CompanionFileError, MetadataMutationError, OSError) as error:
            raise ValueError(_reason(error)) from error
        return {
            **proposal,
            "status": "ready",
            "message": COVER_GUIDANCE,
            "confirmation_id": event.operation_id,
            "expires_at": datetime.fromtimestamp(
                event.occurred_at + PREVIEW_SECONDS, UTC
            ).isoformat(),
            "current_picture": current,
            "new_picture": new,
        }

    def execute(self, confirmation_id: str) -> dict[str, Any]:
        events = self._transactions.store.transaction(confirmation_id)
        if len(events) != 1 or events[0].phase != "PREVIEWED" or "group_id" in events[0].details:
            raise ValueError("Preview the album cover again before writing.")
        try:
            plan = AlbumCoverPlan.deserialize(events[0].plan_document)
            data = self._transactions.reviewed_bytes(plan)
            self._require_space(plan, undo=False)
            event = self._transactions.execute(
                plan,
                confirmation_id,
                data=data,
                max_path=settings_max_path(self._service._settings()),
            )
        except (CompanionFileError, MetadataMutationError, OSError) as error:
            raise ValueError(_reason(error)) from error
        return _receipt(plan, event)

    def undo(self, operation_id: str) -> dict[str, Any]:
        try:
            plan = self._transactions.committed_plan(operation_id)
            self._require_space(plan, undo=True)
            event = self._transactions.undo(
                operation_id, max_path=settings_max_path(self._service._settings())
            )
        except (CompanionFileError, MetadataMutationError, OSError) as error:
            raise ValueError(_reason(error)) from error
        return _receipt(plan, event)

    def _require_space(self, plan: AlbumCoverPlan, *, undo: bool, reserve: bool = True) -> None:
        existing = plan.existing if not undo else None
        self._service._require_recovery_capacity(
            self._service._recovery_capacity(
                platform_paths.managed_path(plan.backup_root),
                planned_file_count=1 if existing is None else 2,
                planned_bytes=plan.size_bytes
                + (0 if existing is None else existing.identity.size_bytes),
                reserve=reserve,
            )
        )
