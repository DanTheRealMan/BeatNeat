"""Review, claim and work through one exact selection of new album pictures."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from beatneat import platform_paths
from beatneat.application.album_cover_plan import AlbumCoverPlan, plan_album_cover
from beatneat.application.album_cover_transactions import AlbumCoverTransactions
from beatneat.application.companion_files import CompanionFileError
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.path_readiness import settings_max_path
from beatneat.application.reviewed_cover_store import reviewed_cover_store_for
from beatneat.db.album_cover_groups import AlbumCoverGroups, Selection
from beatneat.db.plex_nfo_repository import PREVIEW_SECONDS, PlexNfoEvent
from beatneat.db.sidecar_settlements import SettlementStore
from beatneat.db.writer_lease import WriterLeaseUnavailableError

from .album_cover_operations import AlbumCoverOperations, _proposal, _reason

_PREFIX = "media_servers.kodi.album_covers.group."
_ERRORS = (CompanionFileError, MetadataMutationError, OSError, ValueError)
type Progress = Callable[[int, int, str], None]
type Cancel = Callable[[], bool]


def _confirmation(selection: Selection) -> dict[str, Any]:
    return {
        "status": "ready",
        "confirmation_id": selection.confirmation_id,
        "group_id": selection.group_id,
        "expires_at": datetime.fromtimestamp(
            selection.occurred_at + PREVIEW_SECONDS, UTC
        ).isoformat(),
        "count": len(selection.files),
    }


def _cancelled(total: int) -> dict[str, Any]:
    return {"cancelled": True, "count": 0, "total": total, "items": [], "confirmation_id": None}


class AlbumCoverGroupOperations(AlbumCoverOperations):
    def _capacity(self, plans: list[AlbumCoverPlan]) -> None:
        if len({str(p.backup_root) for p in plans}) != 1:
            raise ValueError("Check the recovery folder and review the pictures again.")
        self._service._require_recovery_capacity(
            self._service._recovery_capacity(
                platform_paths.managed_path(plans[0].backup_root),
                planned_file_count=len(plans),
                planned_bytes=sum(p.size_bytes for p in plans),
                reserve=False,
            )
        )

    def preview_group(
        self,
        device: str,
        paths: list[Path],
        *,
        progress: Progress | None = None,
        is_cancelled: Cancel | None = None,
    ) -> dict[str, Any]:
        service = self._service
        if not paths:
            raise ValueError("Choose new pictures for at least one album.")
        settings = service._settings()
        store = reviewed_cover_store_for(service.paths.data_dir)
        plans: list[AlbumCoverPlan] = []
        folders: set[tuple[int, int]] = set()
        keys: set[str] = set()
        if progress:
            progress(0, len(paths), "Checking the selected album folders")
        try:
            for path in paths:
                if is_cancelled and is_cancelled():
                    return _cancelled(len(paths))
                plan, _ = plan_album_cover(service.session_factory, settings, store, device, path)
                if plan.existing is not None:
                    raise ValueError("Compare one replacement at a time, on its own.")
                stat = plan.target.parent.stat()
                folder = (stat.st_dev, stat.st_ino)
                if not stat.st_ino or folder in folders or plan.target_key in keys:
                    raise ValueError("Choose distinct album folders with verifiable identities.")
                folders.add(folder)
                keys.add(plan.target_key)
                self._transactions.validate_preview(
                    plan, replace_existing=False, max_path=settings_max_path(settings)
                )
                plans.append(plan)
                if progress:
                    progress(len(plans), len(paths), "Checked the picture and folder")
            self._capacity(plans)
        except _ERRORS as error:
            raise ValueError(_reason(error)) from error
        selection = AlbumCoverGroups(service.session_factory).preview(
            [(plan.target_key, plan.serialize()) for plan in plans]
        )
        return {
            **_confirmation(selection),
            "device": plans[0].device,
            "items": [
                {**_proposal(plan), "operation_id": file.operation_id}
                for plan, file in zip(plans, selection.files, strict=True)
            ],
        }

    def _undo_plan(self, groups: AlbumCoverGroups, file: PlexNfoEvent) -> AlbumCoverPlan:
        events = self._transactions.store.transaction(file.operation_id)
        if not events or events[-1].sequence != file.sequence:
            raise ValueError("The album picture receipt changed. Review it again.")
        groups.require_latest_write(file)
        plan, _, _ = self._transactions.validate_undo(
            events, max_path=settings_max_path(self._service._settings())
        )
        if plan.existing is not None:
            raise ValueError("Undo a replaced picture separately.")
        return plan

    def preview_group_undo(
        self, group_id: str, *, progress: Progress | None = None, is_cancelled: Cancel | None = None
    ) -> dict[str, Any]:
        factory = self._service.session_factory
        groups = AlbumCoverGroups(factory)
        files = groups.heads(group_id)
        settled = SettlementStore(factory).latest(
            "album_cover", (f.sequence for f in files if f.phase == "RECOVERY_REQUIRED")
        )
        items: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        chosen: list[PlexNfoEvent] = []
        plans: list[AlbumCoverPlan] = []
        for index, file in enumerate(reversed(files)):
            if progress:
                progress(index, len(files), "Checking which pictures can be undone")
            if is_cancelled and is_cancelled():
                return _cancelled(len(files))
            plan = AlbumCoverPlan.deserialize(file.plan_document)
            item = {
                "operation_id": file.operation_id,
                "target": str(plan.target),
                "album": plan.album,
                "size_bytes": plan.size_bytes,
                "sha256": plan.sha256,
            }
            if file.phase == "UNDONE":
                state, reason = "undone", "Already undone."
            elif file.phase in {"PREVIEWED", "ABORTED"}:
                state, reason = "not_saved", "This picture was not saved."
            elif file.phase not in {"COMMITTED", "UNDO_ABORTED"}:
                settlement = settled.get(file.sequence)
                state, reason = "recovery", "Check the unfinished change in Activity."
                if settlement and settlement.phase in {"KEPT", "SETTLED", "UNDONE", "UNDO_ABORTED"}:
                    state, reason = "settled", "Resolved separately in Activity."
            else:
                try:
                    plans.append(self._undo_plan(groups, file))
                except _ERRORS as error:
                    state, reason = "changed", _reason(error)
                else:
                    chosen.append(file)
                    items.append(item)
                    continue
            skipped.append({**item, "state": state, "reason": reason})
        if progress:
            progress(len(files), len(files), "Checked the saved pictures")
        result: dict[str, Any] = {
            "status": "nothing_to_undo",
            "group_id": group_id,
            "confirmation_id": None,
            "items": items,
            "skipped": skipped,
            "count": 0,
            "total": len(files),
        }
        if chosen:
            self._capacity(plans)
            result.update(_confirmation(groups.preview_undo(group_id, chosen)))
        return result

    def execute_group(
        self,
        confirmation_id: str,
        *,
        undo: bool,
        progress: Progress | None = None,
        is_cancelled: Cancel | None = None,
    ) -> dict[str, Any]:
        service = self._service
        operation = _PREFIX + ("undo.execute" if undo else "execute")
        if service.writer_readiness is not None:
            service.writer_readiness.admit_operation(operation)
        groups = AlbumCoverGroups(service.session_factory)
        selection = groups.claim(confirmation_id, undo=undo)
        runner = AlbumCoverTransactions(
            service.session_factory, service.paths.data_dir, group_confirmation=confirmation_id
        )
        receipts: list[str] = []
        problems: list[str] = []
        total = len(selection.files)
        if progress:
            progress(0, total, "Checking the confirmed pictures")
        for file in selection.files:
            if is_cancelled and is_cancelled():
                break
            plan = AlbumCoverPlan.deserialize(file.plan_document)
            try:
                selection.require_current()
                if service.writer_readiness is not None:
                    service.writer_readiness.admit_operation(operation)
                limit = settings_max_path(service._settings())
                if undo:
                    plan = self._undo_plan(groups, file)
                    self._require_space(plan, undo=True)
                    receipt = runner.undo(file.operation_id, max_path=limit)
                else:
                    data = runner.reviewed_bytes(plan)
                    self._require_space(plan, undo=False)
                    receipt = runner.execute(plan, file.operation_id, data=data, max_path=limit)
            except (*_ERRORS, WriterLeaseUnavailableError) as error:
                problems.append(f"Stopped at {plan.target}. {_reason(error)} Check Activity.")
                break
            selection = replace(selection, occurred_at=receipt.occurred_at)
            receipts.append(receipt.operation_id)
            if progress:
                progress(
                    len(receipts),
                    total,
                    "Undid the picture" if undo else "Saved and verified the picture",
                )
        done = len(receipts)
        groups.finish(selection, complete=done == total)
        return {
            "status": ("undone" if undo else "written") if done == total else "stopped",
            "done_count": done,
            "total": total,
            "cancelled": done < total and not problems,
            "problems": problems,
            "group_id": selection.group_id,
            "operation_ids": receipts,
        }
