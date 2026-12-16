"""Folder poster recovery and reviewed cover writes on the five-step tools page."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from queue import SimpleQueue
from typing import TYPE_CHECKING, Any, Final

from mutagen import MutagenError

from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.application.cover_fact_reader import read_front_picture
from beatneat.application.folder_art import FolderArtAuditService, FolderArtJournal
from beatneat.domain.folder_art import MAX_QUARANTINE_FOLDERS, MAX_REPAIR_FOLDERS
from beatneat.domain.representative_cover import KIND_LABELS, representative_kind_of
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.providers.local_artwork import embedded_artwork_url
from beatneat.ui.action_availability import read_only_reason
from beatneat.ui.cover_only_dialog import cover_backup_note
from beatneat.ui.cover_only_run import COVER_CANCEL_NOTE, wait_for_cover_run
from beatneat.ui.folder_art_review import FolderPicture, FolderReview, build_folder_review
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_common import entries, mapping, plural
from beatneat.ui.tool_run import (
    ActionOutcome,
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    ToolAction,
    ToolFilter,
    ToolRow,
    ToolRunPage,
)
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.ui.folder_art_panel import FolderArtworkPanel

_PAGE_SIZE: Final = 40
QUARANTINE: Final = "quarantine"
REPAIR: Final = "plex_posters"
_STATE = {
    "waiting": "To decide",
    "approved": "Approved",
    "current": "Up to date",
    "kept": "Keeping as is",
    "skipped": "Skipped for now",
}
_PLEX_STATUS: Final = {
    "upload_embedded_cover": "Upload its embedded cover",
    "refresh_album": "Refresh its poster",
    "uploaded_verified": "Embedded cover uploaded and verified",
    "uploaded_unverified": "Cover uploaded, verification pending",
    "refreshed_no_poster": "Refreshed, needs a cover",
    "refreshed_other_poster": "Refreshed, showing an agent poster",
    "refreshed_unverified": "Refreshed, verification pending",
    "still_folder_art": "Plex still shows the folder image",
    "already_correct": "Already shows its own cover",
    "needs_cover": "No embedded cover",
    "folder_art_still_in_folder": "Quarantine the folder image first",
    "inconsistent_embedded_covers": "Review the tracks' different covers",
    "poster_unreadable": "Poster could not be read",
    "failed": "Plex refused the request",
}


def review_row(review: FolderReview) -> ToolRow:
    """Display the decision with its own state and exact folder key."""
    now = review.now.size if review.now else "No cover"
    proposed = review.proposed.size if review.proposed else "No cover"
    if review.mixed_albums:
        proposed = f"{plural(review.facts['album_count'], 'album')} in Plex"
    return ToolRow(
        key=str(review.folder),
        cells=(
            review.folder.name or str(review.folder),
            f"{now} → {proposed}",
            _STATE[review.decision],
        ),
        why=review.reason,
        needs_choice=review.decision == "waiting" and review.can_choose,
        selectable=review.decision == "approved" and review.can_approve,
        tooltip=str(review.folder),
        payload=review,
    )


def _review(row: ToolRow) -> FolderReview:
    if not isinstance(row.payload, FolderReview):
        raise ValueError("Audit the folder before choosing its cover.")
    return row.payload


def _match(row: ToolRow, value: str) -> bool:
    review = _review(row)
    if value == "quarantine":
        return bool(review.facts["eligible_for_quarantine"])
    if value == "approved":
        return review.decision in {"approved", "kept"}
    return review.decision == value


def _can_quarantine(row: ToolRow) -> bool:
    return bool(_review(row).facts["eligible_for_quarantine"])


def _can_repair(row: ToolRow) -> bool:
    review = _review(row)
    return review.plex_enabled and review.mixed_albums and not review.facts["manual_lane"]


@dataclass(frozen=True, slots=True)
class _FolderAction:
    folders: tuple[Path, ...]
    confirmation: str
    family: str
    paths: tuple[Path, ...] = ()


@dataclass(frozen=True, slots=True)
class _CoverPlan:
    source: Path
    confirmation: str
    track_count: int
    synchronize_plex: bool
    paths: tuple[Path, ...]
    backup_retained: bool


@dataclass(frozen=True, slots=True)
class _CoverBatch:
    service: AutomationService
    plans: tuple[_CoverPlan, ...]


class FolderArtworkTool:
    """Scope the read, then hand all writes to the existing cover and quarantine operations."""

    key = "folder_art"
    apply_cancel_note = COVER_CANCEL_NOTE
    name = "Folder artwork"
    description = "Compare covers in each folder and review shared Plex posters."
    help_topic = "plex"
    columns: tuple[str, ...] = ("Folder", "Now → proposed", "State")
    why_column = ""
    noun = "folder"
    takes_query = True
    resumable = True
    takes_offset = True
    pages = True
    cancellable = True
    has_full_tool = False
    apply_text = "Write covers…"
    options = ()
    filters = (
        ToolFilter("folder", "Folder", placeholder="All saved library roots"),
        ToolFilter(
            "recursive",
            "Scope",
            kind="choice",
            choices=(("Include subfolders", True), ("This folder", False)),
        ),
        ToolFilter(
            "state",
            "State",
            kind="choice",
            choices=(
                ("All", ""),
                ("To decide", "waiting"),
                ("Approved", "approved"),
                ("Up to date", "current"),
                ("Can be quarantined", "quarantine"),
            ),
            live=True,
            match=_match,
        ),
    )
    actions = (
        ToolAction(
            QUARANTINE,
            "Quarantine this folder's images…",
            "Preview moving the shared folder images to recovery.",
            needs_row=True,
            applies=_can_quarantine,
            writes="remove",
        ),
        ToolAction(
            "quarantine_listed",
            "Quarantine listed mixed-album folders…",
            "Preview moving the listed mixed-album folders' shared images to recovery.",
            applies=_can_quarantine,
            writes="remove",
            on_listed=True,
        ),
        ToolAction(
            REPAIR,
            "Repair this folder's Plex posters…",
            "Preview updating each album's own poster in Plex.",
            needs_row=True,
            applies=_can_repair,
            writes="write",
        ),
        ToolAction(
            "plex_posters_listed",
            "Repair listed Plex posters…",
            "Preview repairs for the listed mixed-album folders.",
            applies=_can_repair,
            writes="write",
            on_listed=True,
        ),
    )

    def __init__(
        self,
        write_blocker: Callable[[Sequence[Path]], str | None] | None = None,
        *,
        ensure_removal_location: Callable[[Sequence[Path]], bool] | None = None,
    ) -> None:
        self.write_blocker = write_blocker
        self._ensure_removal_location = ensure_removal_location
        self._undo_targets: tuple[Path, ...] = ()
        self._cover_undo: dict[str, tuple[Path, ...]] = {}
        self._cover_count = 0
        self._pending_run: tuple[AutomationService, str] | None = None
        self._run_plans: tuple[_CoverPlan, ...] = ()
        self._apply_requests: SimpleQueue[str] = SimpleQueue()
        self._last_scope: tuple[str, bool, tuple[str, ...]] | None = None
        self._audit_document: dict[str, Any] | None = None

    def build_picture_panel(self, page: ToolRunPage) -> FolderArtworkPanel:
        from beatneat.ui.folder_art_panel import FolderArtworkPanel

        return FolderArtworkPanel(page, recent_quarantine=self._recent_quarantine)

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        query: Mapping[str, Any] | None = None,
        offset: int = 0,
    ) -> AuditOutcome:
        options = query or {}
        folder = str(options.get("folder") or "")
        recursive = bool(options.get("recursive", True))
        settings = service._settings()
        scope = (folder, recursive, tuple(settings.intake_folders))
        result = self._audit_document
        recent = self._recent_quarantine(service) if offset == 0 else None
        if result is None or self._last_scope != scope or (offset == 0 and options.get("refresh")):
            try:
                result = service.audit_folder_art(
                    paths=[Path(folder)] if folder and not recursive else None,
                    roots=[Path(folder)] if folder and recursive else None,
                    limit=5_000,
                    progress=lambda done, total, text: progress(done, total or 0, text),
                )
            except ValueError as error:
                if not folder and str(error).startswith("No available library root"):
                    result = {"mode": "library", "scope": [], "items": []}
                else:
                    raise
            items = entries(result.get("items"))
            items.extend(
                self._folders_without_art(service, result, items, recent, settings.intake_folders)
            )
            result = {**result, "items": items}
            self._last_scope, self._audit_document = scope, result
        items = entries(result.get("items"))
        rows: list[ToolRow] = []
        for index, item in enumerate(items[offset : offset + _PAGE_SIZE], start=offset):
            if is_cancelled():
                return AuditOutcome(
                    tuple(rows),
                    "Audit paused",
                    "Previous results remain listed",
                    sum(row.selectable for row in rows),
                    cancelled=True,
                    next_offset=index,
                    read=index,
                    total=len(items),
                    recent_undo=recent,
                )
            review = build_folder_review(service.session_factory, item, settings)
            rows.append(review_row(review))
            progress(index + 1, len(items), review.folder.name)
        next_offset = offset + len(rows)
        return AuditOutcome(
            tuple(rows),
            f"{plural(len(items), 'folder')} audited",
            "choose a folder or scan a library root" if not items else "compare covers and decide",
            sum(_review(row).can_choose for row in rows),
            more_available=next_offset < len(items) or int(result.get("total", 0)) > 5_000,
            next_offset=next_offset if next_offset < len(items) else None,
            recent_undo=recent,
        )

    @staticmethod
    def _folders_without_art(
        service: Any,
        result: Mapping[str, Any],
        items: Sequence[Mapping[str, Any]],
        recent: ApplyOutcome | None,
        intake_folders: Sequence[str],
    ) -> list[Mapping[str, Any]]:
        """Still show an explicitly opened folder or the folders just quarantined."""
        in_list = {item["folder"] for item in items}
        scope = tuple(Path(path) for path in result.get("scope", ()))
        exact = result.get("mode") == "paths"
        extra = set(scope) if exact else set()
        if recent is not None:
            extra.update(
                folder
                for folder in recent.context
                if any(
                    folder == root or (not exact and folder.is_relative_to(root)) for root in scope
                )
            )
        auditor = FolderArtAuditService(service.session_factory, intake_folders=intake_folders)
        added: list[Mapping[str, Any]] = []
        for folder in sorted(extra):
            if str(folder) not in in_list:
                listing = auditor.list_folder(folder)
                if listing.error is None and listing.audio_files:
                    added.append(auditor.analyze(listing).document())
        return added

    def _recent_quarantine(self, service: Any) -> ApplyOutcome | None:
        journal = FolderArtJournal(service.session_factory)
        batch = journal.latest_restorable_batch()
        if batch is None:
            return None
        operations = journal.operations(batch)
        folders = tuple(dict.fromkeys(item.folder for item in operations))
        if not self._undo_targets:
            self._undo_targets = tuple(
                Path(receipt["path"]) for item in operations for receipt in item.remaining()
            )
        return ApplyOutcome(
            "The last quarantine can be undone.", f"{QUARANTINE}:{batch}", context=folders
        )

    def prepare_action(self, key: str, rows: Sequence[ToolRow]) -> bool:
        if not key.startswith(QUARANTINE) or self._ensure_removal_location is None:
            return True
        folders = tuple(_review(row).folder for row in rows[:MAX_QUARANTINE_FOLDERS])
        return self._ensure_removal_location(folders)

    def run_action(
        self, service: Any, key: str, rows: Sequence[ToolRow], _query: Mapping[str, Any]
    ) -> PreviewOutcome:
        quarantine = key.startswith(QUARANTINE)
        limit = MAX_QUARANTINE_FOLDERS if quarantine else MAX_REPAIR_FOLDERS
        folders = tuple(_review(row).folder for row in rows[:limit])
        limited = (
            (f"First {limit:,} of {len(rows):,} folders. Review the remaining folders separately.",)
            if len(rows) > limit
            else ()
        )
        if quarantine:
            planned = service.preview_folder_art_quarantine(list(folders))
            return _quarantine_preview(planned, folders, limited)
        planned = service.preview_plex_folder_art_repair(list(folders))
        return _plex_preview(planned, folders, limited)

    def apply_action(
        self,
        service: Any,
        _key: str,
        preview: PreviewOutcome,
        progress: Progress,
    ) -> ApplyOutcome:
        self._audit_document = None
        action = preview.context
        if not isinstance(action, _FolderAction):
            raise ValueError("Preview the folder action before confirming it.")
        if action.family == QUARANTINE:
            result = service.execute_folder_art_quarantine(
                list(action.folders), confirmation_id=action.confirmation, progress=progress
            )
            count = int(result["moved_count"])
            if count:
                self._undo_targets = action.paths
            failures = tuple(
                f"{Path(item['path']).name}: {item['message']}"
                for operation in entries(result.get("operations"))
                for item in entries(operation.get("failed"))
            )
            return ApplyOutcome(
                f"Quarantined {plural(count, 'folder image')}",
                f"{QUARANTINE}:{result['batch_operation_id']}" if count else None,
                count=count,
                problems=failures,
                context=action.folders,
            )
        result = service.execute_plex_folder_art_repair(
            list(action.folders), confirmation_id=action.confirmation, progress=progress
        )
        verified = int(mapping(result["outcome_counts"]).get("uploaded_verified", 0))
        needs = int(result["needs_cover_count"])
        return ApplyOutcome(
            f"Plex verified {plural(verified, 'uploaded poster')}. "
            f"{plural(needs, 'album')} still need a cover.",
            None,
            lines=_album_lines(result, "outcome"),
        )

    def preview(
        self, service: Any, rows: Sequence[ToolRow], *, query: Mapping[str, Any] | None = None
    ) -> PreviewOutcome:
        del query
        plans: list[_CoverPlan] = []
        changes: list[ChangeRow] = []
        problems: list[str] = []
        reviewed = [_review(row) for row in rows]
        if getattr(service, "writes_via_server", False) and any(
            picture.kind != "file"
            for review in reviewed
            if review.decision == "approved"
            and review.can_approve
            and (picture := review.proposed) is not None
        ):
            return PreviewOutcome(
                None,
                0,
                "This selection includes an embedded or discovered cover. "
                + read_only_reason("preview it here"),
            )
        folders = [
            folder
            for review in reviewed
            for folder in {review.folder, *(path.parent for path in review.sibling_paths)}
        ]
        if len(folders) != len(set(folders)):
            return PreviewOutcome(
                None,
                0,
                "Two choices include the same folder. Uncheck one folder or remove "
                "its copy to the other album folder before previewing again.",
            )
        for row in rows:
            review = _review(row)
            picture = review.proposed
            if review.decision != "approved" or not review.can_approve or picture is None:
                continue
            source = review.paths[0]
            try:
                selection = _cover_choice(service, source, picture)
                if len(review.paths) > 1:
                    selection.update(scope="cohort", paths=review.paths)
                if review.sibling_paths:
                    selection["companion_copy_paths"] = review.sibling_paths
                result = service.preview_cover_only(source, **selection)
            except (OSError, RuntimeError, ValueError) as error:
                problems.append(f"{review.folder.name}: {error}")
                continue
            skipped = entries(result.get("skipped_covers"))
            problems.extend(
                f"{Path(item['path']).name}: {item.get('message', 'Current cover kept.')}"
                for item in skipped
            )
            confirmation = result.get("confirmation_id")
            if not confirmation:
                if not skipped:
                    problems.append(f"{review.folder.name}: No cover changes are needed.")
                continue
            paths = result["cohort_paths"]
            plans.append(
                _CoverPlan(
                    source,
                    confirmation,
                    len(paths),
                    review.sync_plex,
                    tuple(Path(path) for path in paths)
                    + tuple(Path(item["path"]) for item in entries(result.get("companion_images"))),
                    backup_retained=result.get("backup_retained", True),
                )
            )
            changes.extend(_cover_changes(result, picture))
        count = sum(plan.track_count for plan in plans)
        if not count:
            return PreviewOutcome(
                None, 0, "No approved cover can be written.", lines=tuple(problems)
            )
        title = f"Write covers to {plural(count, 'track')}"
        retained = sum(plan.track_count for plan in plans if plan.backup_retained)
        spec = WriteConfirmationSpec(
            title,
            "Every track is backed up and its cover is verified after writing.",
            tuple(changes),
            (
                "Recheck the chosen picture and track identities",
                "Write and verify the approved covers",
            ),
            problems=tuple(problems),
            reversibility=(
                "Undo restores the backed-up covers and removes images this write created."
                if retained == count
                else cover_backup_note(count, retained)
            ),
        )
        lines = tuple(f"{row.tooltip or row.track} · {row.field}: {row.after}" for row in changes)
        return PreviewOutcome(
            spec, count, title, context=_CoverBatch(service, tuple(plans)), lines=lines
        )

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        del service
        self._audit_document = None
        batch = preview.context
        if not isinstance(batch, _CoverBatch):
            raise ValueError("Preview the approved folder covers before writing.")
        if not getattr(batch.service, "writes_via_server", False):
            if not batch.service.derived_writes_allowed():
                raise ValueError("The Library writer must be ready to write covers.")
            batch.service.operation_runs.background = True
        run = batch.service.execute_cover_only_batch(
            [
                {"path": str(plan.source), "confirmation_id": plan.confirmation}
                for plan in batch.plans
            ],
            synchronize_plex=all(plan.synchronize_plex for plan in batch.plans),
            transport="desktop",
        )
        self._run_plans = batch.plans
        self._cover_undo = {}
        self._cover_count = 0
        self._undo_targets = ()
        self._pending_run = (batch.service, str(run["run_id"]))
        return self._wait_for_apply(batch.service, run, progress)

    def apply_control(self, action: str) -> None:
        self._apply_requests.put(action)

    def cancel_apply(self) -> str:
        """Discard the saved position and leave completed covers in place."""

        if self._pending_run is None:
            return "Nothing is paused."
        owner, run_id = self._pending_run
        owner.cancel_operation_run(run_id)
        self._run_plans = ()
        self._pending_run = None
        count = self._cover_count
        kept = (
            f" Written so far: {plural(count, 'cover')}. "
            + cover_backup_note(count, len(self._cover_undo))
            if count
            else ""
        )
        return f"Cancelled.{kept}"

    def continue_paths(self) -> tuple[Path, ...]:
        return tuple(path for plan in self._run_plans for path in plan.paths)

    def continue_apply(self, service: Any, progress: Progress) -> ApplyOutcome:
        del service
        if self._pending_run is None:
            raise ValueError("Preview the remaining folders before writing again.")
        owner, run_id = self._pending_run
        if not getattr(owner, "writes_via_server", False) and not owner.derived_writes_allowed():
            raise ValueError("The Library writer must be ready to continue writing covers.")
        return self._wait_for_apply(owner, owner.resume_operation_run(run_id), progress)

    def _wait_for_apply(
        self, service: AutomationService, run: dict[str, Any], progress: Progress
    ) -> ApplyOutcome:
        run = wait_for_cover_run(service, run, self._apply_requests, progress)
        result = mapping(run.get("result"))
        failures = [str(problem) for problem in result.get("problems", [])]
        if error := mapping(run.get("error")).get("message"):
            failures.append(str(error))
        plan_paths = {
            path: plan.paths for plan in self._run_plans for path in plan.paths[: plan.track_count]
        }
        receipts = entries(result.get("receipts"))
        self._cover_count = len(receipts)
        for receipt in receipts:
            if not receipt.get("backup_retained", True):
                continue
            source = Path(receipt["source_path"])
            self._cover_undo[receipt["operation_id"]] = plan_paths.get(source, (source,))
        if self._cover_undo:
            self._undo_targets = self._cover_undo_paths()
        count = self._cover_count
        paused = run["status"] == "paused"
        message = (
            f"Paused after {plural(count, 'cover')}. Continue starts with the next folder."
            if paused
            else f"Wrote {plural(count, 'cover')}."
        )
        if len(self._cover_undo) < count:
            message += " " + cover_backup_note(count, len(self._cover_undo))
        if not paused:
            self._run_plans = ()
            self._pending_run = None
        return ApplyOutcome(
            message,
            "covers:batch" if self._cover_undo else None,
            count=count,
            problems=tuple(failures),
            paused=paused,
        )

    def undo(self, service: Any, operation_id: str) -> ActionOutcome:
        self._audit_document = None
        family, ids = operation_id.split(":", 1)
        if family == QUARANTINE:
            result = service.restore_folder_art(ids)
            message = (
                f"Restored {plural(result['restored_count'], 'image')}. "
                f"{plural(result['blocked_count'], 'image')} blocked."
            )
            note = str(result.get("recycle_bin_note") or "")
            if not result["blocked_count"]:
                self._undo_targets = ()
            return ActionOutcome(
                f"{message} {note}".strip(), keep_undo=bool(result["blocked_count"])
            )
        count = 0
        failures = []
        for received_id in reversed(tuple(self._cover_undo)):
            try:
                service.undo_artwork(received_id)
            except (OSError, RuntimeError, ValueError) as error:
                failures.append(str(error))
            else:
                del self._cover_undo[received_id]
                count += 1
        self._undo_targets = self._cover_undo_paths()
        return ActionOutcome(
            f"Restored {plural(count, 'track')}.", lines=tuple(failures), keep_undo=bool(failures)
        )

    def _cover_undo_paths(self) -> tuple[Path, ...]:
        plans = dict.fromkeys(self._cover_undo.values())
        return tuple(dict.fromkeys(path for paths in plans for path in paths))

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        quarantine = str(outcome.undo_operation_id).startswith(f"{QUARANTINE}:")
        title = "Restore quarantined folder images" if quarantine else "Restore the previous covers"
        return WriteConfirmationSpec(
            title,
            "Restore the verified original files from recovery.",
            (),
            ("Verify the recovery copies", "Put the original files back"),
            reversibility=(
                "Images sent to the Windows Recycle Bin are restored there."
                if quarantine
                else "Undo also reverses companion images this cover write added."
            ),
        )

    def choose(self, service: Any, row: ToolRow, value: str) -> str:
        del service, row, value
        return "Choose a cover in the picture panel."

    def row_paths(self, row: ToolRow) -> tuple[Path, ...]:
        return _review(row).targets

    def undo_paths(self) -> tuple[Path, ...]:
        return self._undo_targets

    @staticmethod
    def action_write_paths(preview: PreviewOutcome) -> tuple[Path, ...]:
        action = preview.context
        return action.paths if isinstance(action, _FolderAction) else ()


def _quarantine_preview(
    result: Mapping[str, Any], folders: tuple[Path, ...], limits: tuple[str, ...]
) -> PreviewOutcome:
    members = entries(result.get("members"))
    destinations = result.get("removal_destinations") or {}
    count = len(members)
    title = f"Quarantine {plural(count, 'folder image')}"
    rows = tuple(
        ChangeRow(
            str(member["name"]),
            "Location",
            str(member["folder"]),
            "Windows Recycle Bin"
            if destinations.get(member.get("path")) == "windows_recycle_bin"
            else "Recovery folder",
        )
        for member in members
    )
    spec = WriteConfirmationSpec(
        title,
        f"Move the shared images of {plural(int(result['folder_count']), 'mixed-album folder')} "
        "to the destinations below.",
        rows,
        ("Verify each image", "Move it to recovery", "Record its recovery location"),
        kind="remove",
        problems=(
            *limits,
            *(str(item["folder"]) for item in entries(result.get("skipped"))),
        ),
        reversibility="Undo managed recovery from History. Restore Recycle Bin items in Windows.",
    )
    return PreviewOutcome(
        spec,
        count,
        title,
        context=_FolderAction(
            folders,
            str(result["confirmation_id"]),
            QUARANTINE,
            tuple(Path(member["path"]) for member in members),
        ),
    )


def _album_lines(result: Mapping[str, Any], field: str) -> tuple[str, ...]:
    return tuple(
        f"{item.get('album_artist') or 'Unknown artist'} · {item.get('album') or 'Unknown album'}"
        f" · {_PLEX_STATUS.get(str(item.get(field)), 'Plex status unavailable')}"
        for item in entries(result.get("albums"))
    )


def _plex_preview(
    result: Mapping[str, Any], folders: tuple[Path, ...], limits: tuple[str, ...]
) -> PreviewOutcome:
    uploads, refreshes = int(result["upload_count"]), int(result["refresh_count"])
    count = uploads + refreshes
    lines = _album_lines(result, "status")
    if not count:
        return PreviewOutcome(None, 0, "No Plex poster is ready to repair.", lines=lines)
    title = f"Repair {plural(count, 'Plex poster')}"
    rows = tuple(
        ChangeRow(
            str(item.get("album") or "Unknown album"),
            "Plex poster",
            "Folder image",
            _PLEX_STATUS[str(item["action"])],
        )
        for item in entries(result.get("albums"))
        if item.get("action") in {"upload_embedded_cover", "refresh_album"}
    )
    return PreviewOutcome(
        WriteConfirmationSpec(
            title,
            f"Upload {plural(uploads, 'embedded cover')} and refresh {plural(refreshes, 'album')}.",
            rows,
            ("Read each album's poster", "Update Plex", "Verify its new poster"),
            problems=limits + lines,
            eyebrow="Changes Plex",
            unchanged=("Your media files",),
        ),
        count,
        title,
        context=_FolderAction(folders, str(result["confirmation_id"]), REPAIR),
        lines=lines,
    )


def _check_embedded_source(picture: FolderPicture) -> None:
    if picture.kind != "embedded":
        return
    try:
        source = read_front_picture(picture.path)
    except (OSError, MutagenError, ValueError, TypeError, IndexError, KeyError, EOFError) as error:
        raise ValueError("The file holding the chosen cover could not be read.") from error
    if source is None or sha256(bytes(source.data)).hexdigest() != picture.digest:
        raise ValueError("The chosen embedded cover changed since the review. Audit again.")


def _cover_choice(service: Any, source: Path, picture: FolderPicture) -> dict[str, Any]:
    if picture.kind == "file":
        return {"image_path": picture.path, "sha256": picture.digest}
    if picture.kind in {"discovered", "stand_in"}:
        offer = picture.offer
        if offer is None:
            raise ValueError("Find the stand-in cover again.")
        image = offer.image
        context = f"folder-discovery:{picture.digest}"
        service._remember_artwork_discovery(
            source,
            context,
            ArtworkDiscovery(release=None, candidates=(offer,), context_id=context),
        )
        kind = representative_kind_of(image.types, image.provider_key, image.image_url)
        return {
            "image_id": image.image_id,
            "provider_key": image.provider_key,
            "representative_kind": kind if kind in KIND_LABELS and kind != "unspecified" else None,
            "image_url": image.image_url,
            "sha256": picture.digest,
            "perceptual_hash": picture.fact[1],
        }
    _check_embedded_source(picture)
    url = embedded_artwork_url(picture.path)
    image_id = int(picture.digest[:14], 16) + 1
    context = f"folder-cover:{picture.digest}"
    image = CoverArtImage(
        image_id=image_id,
        image_url=url,
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=f"Embedded in {picture.path.name}",
        provider_key="local",
        provider_name="Folder artwork",
    )
    discovery = ArtworkDiscovery(
        release=None,
        candidates=(ArtworkCandidate(image=image, thumbnail=None),),
        context_id=context,
    )
    service._remember_artwork_discovery(source, context, discovery)
    return {
        "image_id": image_id,
        "provider_key": "local",
        "_audited_embedded_sha256": picture.digest,
    }


def _cover_changes(result: Mapping[str, Any], picture: FolderPicture) -> tuple[ChangeRow, ...]:
    width, height = result.get("embedded_width"), result.get("embedded_height")
    target_size = f"{width:,} by {height:,} px" if width and height else picture.size
    field = "Front cover" if result.get("backup_retained", True) else "Front cover (no Undo)"
    rows = [
        ChangeRow(Path(path).name, field, None, target_size, str(path))
        for path in result["cohort_paths"]
    ]
    for companion in entries(result.get("companion_images")):
        path = str(companion.get("path") or companion.get("target") or "")
        if path:
            rows.append(ChangeRow(Path(path).name, "Album image", None, "Create", path))
    return tuple(rows)
