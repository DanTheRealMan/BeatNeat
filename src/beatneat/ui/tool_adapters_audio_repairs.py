"""Scope, results and confirmation for structural audio checks and repairs in Tools."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any, Final, cast

from beatneat.application.restored_file import shown_notices
from beatneat.ui import lossless_repair_flow
from beatneat.ui import review_messages as texts
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_common import entries, plural
from beatneat.ui.tool_run import (
    ActionOutcome,
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    ToolRow,
)
from beatneat.ui.tool_server_service import ToolServerService, ToolService
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

MAX_AUDIO_TOOL_TRACKS: Final = 256
_INTEGRITY_SERVER_BATCH: Final = 16
_LIMIT_NOTE = f"Select 1 to {MAX_AUDIO_TOOL_TRACKS} tracks in Library, then reopen the tool."
_REPAIRS: Final[dict[str, tuple[str, str]]] = {
    "duration_header": ("preview_duration_header_repair", "execute_duration_header_repair"),
    "flac_rebuild": ("preview_flac_rebuild", "execute_flac_rebuild"),
    # 0.8.63: the MP4 container's media-data size (audio.repair_mp4_container).
    "mp4_container": ("preview_mp4_container_repair", "execute_mp4_container_repair"),
}
_FINDINGS: Final = {"attention": "Needs attention", "fail": "Damaged"}


@dataclass(frozen=True, slots=True)
class _AuditCancellation:
    is_cancelled: Callable[[], bool]


class AudioIntegrityTool:
    """Audit the exact captured Library selection and show each structural result."""

    key = "integrity"
    name = "Integrity audit"
    help_topic = "audio-integrity"
    columns: tuple[str, ...] = ("File", "Verdict")
    why_column = "What the audit found"
    noun = "file"
    writes = False
    has_full_tool = False
    audit_uses_writer = True
    resumable = True
    cancellable = True

    def __init__(
        self,
        paths: tuple[Path, ...],
        count: int,
        *,
        service_factory: Callable[[], ToolService],
        audit_blocker: Callable[[], str | None],
    ) -> None:
        self._paths = paths
        self.write_service_factory = service_factory
        self.audit_available = bool(paths)
        self.audit_blocker = audit_blocker
        self.description = (
            f"Check {plural(count, 'selected Library track')} for structural damage. "
            "The audit reads file headers and records its findings."
            if paths
            else _LIMIT_NOTE
        )

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        offset: int = 0,
    ) -> AuditOutcome:
        if not self._paths:
            return AuditOutcome((), "Choose tracks to audit", _LIMIT_NOTE, 0)

        paths = self._paths[offset:]
        total = len(self._paths)
        done = offset
        progress(done, total, "Checking audio headers")

        def reported(read: int, _total: int, path: Path) -> None:
            nonlocal done
            done = offset + read
            progress(done, total, path.name)

        if isinstance(service, ToolServerService):
            result = _audit_in_server_batches(service, paths, is_cancelled, reported)
        else:
            result = service.integrity_audit(
                list(paths), cancellation=_AuditCancellation(is_cancelled), progress=reported
            )
        rows = tuple(
            ToolRow(
                key=str(item["path"]),
                cells=(
                    PureWindowsPath(str(item["path"])).name,
                    "Passed"
                    if item["state"] == "pass"
                    else _FINDINGS.get(str(item["state"]), "Unknown"),
                ),
                why=str(item["summary"]),
                selectable=False,
                tooltip=str(item["path"]),
            )
            for item in entries(result.get("results"))
        )
        found = sum(row.cells[1] != "Passed" for row in rows)
        stale = int(result.get("stale_results", 0))
        unreachable = int(result.get("unreachable_results", 0))
        stopped = done < total and bool(result.get("cancelled"))
        notes = [f"{plural(done, 'file')} checked"]
        if stale:
            notes.append(f"{plural(stale, 'file')} changed while being read")
        if unreachable:
            notes.append(f"{plural(unreachable, 'file')} could not be reached")
        return AuditOutcome(
            rows,
            (
                f"{found:,} need attention"
                if found
                else "Audit results incomplete"
                if stale or unreachable
                else "No structural damage found"
            ),
            " · ".join(notes),
            found,
            cancelled=stopped,
            next_offset=done if stopped else None,
            read=done,
            total=total,
        )

    def preview(self, service: Any, rows: Sequence[ToolRow]) -> PreviewOutcome:
        return PreviewOutcome(None, 0, "The integrity audit only reads files.")

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        raise RuntimeError("The integrity audit has no Apply step.")

    def undo(self, service: Any, operation_id: str) -> str:
        raise RuntimeError("The integrity audit has no Undo step.")

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        raise RuntimeError("The integrity audit has no Undo step.")

    def choose(self, service: Any, row: ToolRow, value: str) -> str:
        raise RuntimeError("The integrity audit has no changes to choose.")


@dataclass(frozen=True, slots=True)
class _RepairPreview:
    paths: tuple[Path, ...]
    confirmation_id: str
    accept_uncertain_gaps: tuple[Path, ...] = ()


@dataclass(frozen=True, slots=True)
class _UndoReceipt:
    operation: str
    path: Path


class AudioRepairTool:
    """Carry the selected paths through an exact preview, Apply, verification and Undo."""

    help_topic = "audio-integrity"
    columns: tuple[str, ...] = ("File", "Result")
    why_column = "What the check found"
    noun = "file"
    has_full_tool = False
    audit_uses_writer = True
    cancellable = False

    def __init__(
        self,
        key: str,
        name: str,
        paths: tuple[Path, ...],
        count: int,
        *,
        service_factory: Callable[[], ToolService],
        blocker: Callable[[], str | None],
        audit_blocker: Callable[[], str | None] | None = None,
    ) -> None:
        self.key = key
        self.name = name
        self._paths = paths
        self.write_service_factory = service_factory
        self.audit_available = bool(paths)
        self._blocker = blocker
        # 0.9.8: the Check stores a preview of the repair; read-only, its click asks to switch.
        self.audit_blocker = audit_blocker or (lambda: None)
        self._receipts: tuple[_UndoReceipt, ...] = ()
        self._undo_anchor: str | None = None
        self.description = (
            f"Check {plural(count, 'selected Library track')}. Review the results and preview "
            "the exact changes before applying them."
            if paths
            else _LIMIT_NOTE
        )

    def write_blocker(self, paths: Sequence[Path]) -> str | None:
        return self._blocker()

    def _read_preview(
        self, service: Any, paths: tuple[Path, ...], chosen: tuple[Path, ...] = ()
    ) -> dict[str, Any]:
        if self.key == "final_frames":
            result = service.preview_truncated_frame_repair(list(paths))
        else:
            result = getattr(service, _REPAIRS[self.key][0])(
                list(paths), **lossless_repair_flow.manual_options(self.key, service, chosen)
            )
            if result.get("kind") != self.key:
                raise ValueError("The preview returned a different kind of repair.")
        planned = entries(result.get("items"))
        planned_paths = {Path(str(item["path"])) for item in planned}
        if len(planned) != len(paths) or planned_paths != set(paths):
            raise ValueError("The preview returned a different set of files.")
        return cast(dict[str, Any], result)

    def _rows(self, preview: dict[str, Any]) -> tuple[ToolRow, ...]:
        rows = []
        for item in entries(preview.get("items")):
            path = str(item["path"])
            uncertain = self.key == "duration_header" and item.get("status") == "needs_choice"
            if self.key == "final_frames":
                ready = bool(item.get("repairable"))
                reason = (
                    f"{int(item['removed_bytes']):,} bytes in the incomplete last frame"
                    if ready
                    else str(item.get("message") or "No incomplete final frame")
                )
            else:
                ready = item["status"] == "ready"
                reason = (
                    "Review the exact repair in Preview."
                    if ready
                    else lossless_repair_flow.left_out((item,))[0].split(": ", maxsplit=1)[1]
                )
            if uncertain:
                plan = item["plan"]
                reason = plan.get("tlen_warning") or "May be missing audio. " + " ".join(
                    hit["message"] for hit in plan.get("damage", ())
                )
            status = (
                "Ready to preview" if ready else "Needs your choice" if uncertain else "No repair"
            )
            rows.append(
                ToolRow(
                    path,
                    (PureWindowsPath(path).name, status),
                    reason,
                    selectable=ready or uncertain,
                    needs_choice=uncertain,
                    tooltip=path,
                )
            )
        return tuple(rows)

    def audit(
        self, service: Any, progress: Progress, is_cancelled: Callable[[], bool]
    ) -> AuditOutcome:
        if not self._paths:
            return AuditOutcome((), "Choose tracks to check", _LIMIT_NOTE, 0)
        count = len(self._paths)
        progress(0, count, "Checking the selected files")
        rows = self._rows(self._read_preview(service, self._paths))
        progress(count, count, "Read complete")
        found = sum(row.selectable for row in rows)
        return AuditOutcome(
            rows,
            f"{plural(found, 'file')} can be previewed",
            f"{plural(count, 'file')} checked",
            found,
        )

    @staticmethod
    def row_paths(row: ToolRow) -> tuple[Path, ...]:
        return (Path(row.key),)

    def preview(self, service: Any, rows: Sequence[ToolRow]) -> PreviewOutcome:
        paths = tuple(Path(row.key) for row in rows)
        chosen = tuple(Path(row.key) for row in rows if row.needs_choice)
        preview = self._read_preview(service, paths, chosen)
        items = entries(preview.get("items"))
        if self.key == "final_frames":
            ready = tuple(item for item in items if item.get("repairable"))
            spec = _final_frame_confirmation(ready) if ready else None
            token = preview.get("preview_id")
            notes = tuple(
                f"{row.cells[0]}: {row.why}" for row in self._rows(preview) if not row.selectable
            )
        else:
            ready = tuple(item for item in items if item.get("status") == "ready")
            spec = (
                lossless_repair_flow.confirmation(self.key, preview, undo_here=True)
                if ready and preview.get("executable")
                else None
            )
            token = preview.get("confirmation_id")
            notes = lossless_repair_flow.left_out(items)
        if spec is None:
            return PreviewOutcome(
                None, 0, "Nothing can be repaired from this preview.", lines=notes
            )
        if not isinstance(token, str) or not token:
            raise ValueError("The preview did not return a confirmation. Preview again.")
        exact_paths = tuple(Path(str(item["path"])) for item in ready)
        return PreviewOutcome(
            spec,
            len(ready),
            f"{plural(len(ready), 'file')} ready. Apply opens the exact confirmation.",
            _RepairPreview(exact_paths, token, chosen),
            notes,
        )

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        bound = preview.context
        if not isinstance(bound, _RepairPreview):
            raise ValueError("Make a new exact preview before applying the repair.")
        if self.key == "final_frames":
            result = service.execute_truncated_frame_repair(
                list(bound.paths), bound.confirmation_id
            )
            items = entries(result.get("items"))
            self._receipts = tuple(
                _UndoReceipt(str(item["operation_id"]), Path(str(item["path"])))
                for item in items
                if item.get("undo_available")
                and item.get("operation_id")
                and Path(str(item["path"])) in bound.paths
            )
            headline = f"Repaired {plural(int(result['repaired_count']), 'file')}"
            # A repair that failed after it began stays open, with its Undo: not a refusal.
            doubt = sum(
                item.get("outcome") == "failed" and bool(item.get("undo_available"))
                for item in items
            )
        else:
            result = getattr(service, _REPAIRS[self.key][1])(
                list(bound.paths),
                confirmation_id=bound.confirmation_id,
                progress=progress,
                **lossless_repair_flow.manual_options(
                    self.key, service, bound.accept_uncertain_gaps
                ),
            )
            items = entries(result.get("results"))
            self._receipts = tuple(
                _UndoReceipt(str(item["repair_id"]), Path(str(item["path"])))
                for item in items
                if item.get("state") == "REPAIRED"
                and item.get("repair_id")
                and Path(str(item["path"])) in bound.paths
            )
            headline = lossless_repair_flow.outcome_text(self.key, result, undo_here=True)
            doubt = 0
        lines = tuple(
            f"{PureWindowsPath(str(item['path'])).name}: {_repair_result(item)}" for item in items
        )
        undo_id = self._undo_anchor = self._receipts[0].operation if self._receipts else None
        failed = int(result["failed_count"]) - doubt
        problems: tuple[str, ...] = (f"{plural(failed, 'file')} refused.",) if failed else ()
        if doubt:
            problems = (texts.TOOL_FILES_IN_DOUBT(n=doubt), *problems)
        # 0.9.1: a repair that stopped and could not be settled yet.
        kept = int(result.get("kept_in_recovery_count") or 0)
        if kept:
            problems += (
                f"{plural(kept, 'repair')} not finished. Activity gives the reason and the place "
                "of the original's copy in the backup folder.",
            )
        return ApplyOutcome(headline, undo_id, int(result["repaired_count"]), problems, lines)

    def undo_paths(self) -> tuple[Path, ...]:
        return tuple(receipt.path for receipt in self._receipts)

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        files = plural(len(self._receipts), "file")
        return WriteConfirmationSpec(
            title=f"Undo repair of {files}",
            summary="Restore the original audio file for each listed receipt.",
            rows=tuple(
                ChangeRow(receipt.path.name, "Audio", "Repaired", "Original", str(receipt.path))
                for receipt in self._receipts
            ),
            steps=(
                "Check the current file against the recorded repair.",
                "Restore and verify the recorded original.",
                "Record the Undo in Activity.",
            ),
            confirm_label=f"Undo repair of {files}",
        )

    def undo(self, service: Any, operation_id: str) -> ActionOutcome:
        if not self._receipts or operation_id != self._undo_anchor:
            raise ValueError("Choose the exact repair receipt.")
        if self.key != "final_frames":
            result = service.undo_lossless_repairs(
                repair_ids=[receipt.operation for receipt in self._receipts]
            )
            outcomes = entries(result.get("results"))
            restored_ids = {item["repair_id"] for item in outcomes if item.get("state") == "UNDONE"}
            pending_receipts = tuple(
                receipt for receipt in self._receipts if receipt.operation not in restored_ids
            )
            undone = len(self._receipts) - len(pending_receipts)
            self._receipts = pending_receipts
            return ActionOutcome(
                f"Restored {plural(undone, 'original file')}.",
                tuple(str(item["error"]) for item in outcomes if item.get("error")),
                keep_undo=bool(pending_receipts),
            )
        pending, lines, kept = [], [], list[str]()
        for receipt in self._receipts:
            try:
                result = service.undo_truncated_frame_repair(receipt.operation)
            except (OSError, RuntimeError, ValueError) as error:
                pending.append(receipt)
                lines.append(f"{receipt.path.name}: {error}")
            else:
                if notice := result.get("notice"):
                    kept.append(f"{receipt.path.name}: {notice}")
        lines += shown_notices(kept)
        restored = len(self._receipts) - len(pending)

        self._receipts = tuple(pending)
        return ActionOutcome(
            f"Restored {plural(restored, 'original file')}.", tuple(lines), keep_undo=bool(pending)
        )

    def choose(self, service: Any, row: ToolRow, value: str) -> str:
        raise RuntimeError("These repairs use exact file choices from the audit.")


def _audit_in_server_batches(
    service: ToolServerService,
    paths: tuple[Path, ...],
    is_cancelled: Callable[[], bool],
    progress: Callable[[int, int, Path], None],
) -> dict[str, Any]:
    results = []
    stale = unreachable = done = 0
    while done < len(paths) and not is_cancelled():
        batch = paths[done : done + _INTEGRITY_SERVER_BATCH]
        result = service.invoke("library.integrity_audit", {"paths": list(map(str, batch))})
        results.extend(entries(result.get("results")))
        stale += int(result.get("stale_results", 0))
        unreachable += int(result.get("unreachable_results", 0))
        done += len(batch)
        progress(done, len(paths), batch[-1])
    return {
        "results": results,
        "stale_results": stale,
        "unreachable_results": unreachable,
        "cancelled": done < len(paths),
    }


def _repair_result(item: Mapping[str, Any]) -> str:
    words = {
        "repaired": "Repaired and verified",
        "REPAIRED": "Repaired and verified",
        "FAILED": "Repair refused",
        "failed": "Repair refused",
        "not_started": "Not repaired: the repair was paused or cancelled before this file",
        "not_needed": "No repair needed",
    }
    code = item.get("outcome", item.get("state"))
    message = item.get("message") or item.get("error")
    said = str(message or words.get(code, "See the repair journal in Activity"))
    return f"{said}. {item['notice']}" if item.get("notice") else said


def _final_frame_confirmation(items: Sequence[Mapping[str, Any]]) -> WriteConfirmationSpec:
    title = f"Repair {plural(len(items), 'file')}"
    return WriteConfirmationSpec(
        title=title,
        summary=(
            "Trim the incomplete last MP3 frame in each selected file. Complete frames "
            "and tags are kept."
        ),
        rows=tuple(
            ChangeRow(
                PureWindowsPath(str(item["path"])).name,
                "Audio",
                f"Incomplete last frame ({int(item['removed_bytes']):,} bytes)",
                "Incomplete frame removed",
                str(item["path"]),
            )
            for item in items
        ),
        steps=(
            "Recheck the source against this preview.",
            "Verify a recovery copy and the staged repaired file.",
            "Record the repair and the exact trimmed bytes for Undo.",
        ),
        unchanged=("complete audio frames", "tags", "file names"),
        reversibility="Undo restores the original bytes from the verified repair receipt.",
        confirm_label=title,
    )
