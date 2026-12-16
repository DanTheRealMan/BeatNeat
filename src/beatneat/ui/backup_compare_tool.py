"""Tools > Audio files > Compare with backup copies (0.8.37 part QX): the five-step page's adapter.

* **Audit** runs ``library.backup_compare.audit`` (read-only) off the GUI thread: every audio
  file of each mirror folder is looked for in the Library, and each missing, changed or emptied
  file gets its class (Unexpected, Removed by the app, A poorer duplicate, Gone before the first
  scan). "Run a Library manifest check first" runs ``library.manifest.check`` before it; the
  latest check's findings join the list either way. Pause keeps what was found and Continue
  goes on from the first file not compared (the operation keeps a paused comparison); Cancel
  forgets the place, and the next audit compares every file again.
* **Review results**: a row a managed-recovery copy can bring back is selectable; Unexpected rows
  are ticked, the others wait for your choice (removals the app made on purpose).
* **Preview** plans the restore through the recovery's own restore
  (``library.recovery.restore.preview`` with the rows' removal ids); **Apply…** confirms once and
  runs ``library.recovery.restore.execute`` (each copy verified, never over a file, Plex
  synchronized). A restore has no Undo of its own: the restored file is a Library file again.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import PureWindowsPath
from typing import Any, Final

from beatneat.application.backup_comparison import CLASS_LABELS, KIND_LABELS
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_run import (
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    ToolFilter,
    ToolOption,
    ToolRow,
)
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

# The rows one audit lists at most (pages of the kept report).
MAX_ROWS: Final = 20_000
_PAGE: Final = 1_000
RECOVERY_LABELS: Final[dict[str, str]] = {
    "present": "In managed recovery",
    "changed": "Recovery copy changed",
    "missing": "Recovery copy missing",
    "recycle_bin": "In the Recycle Bin",
    "none": "No recovery copy",
}


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _entries(value: object) -> list[Mapping[str, Any]]:
    return [item for item in value if isinstance(item, Mapping)] if isinstance(value, list) else []


def _plural(count: int, noun: str) -> str:
    return f"{count:,} {noun if count == 1 else noun + 's'}"


def _class_match(row: ToolRow, value: str) -> bool:
    return not value or _mapping(row.payload).get("class") == value


class BackupCompareTool:
    """The comparison's part of the five steps (see the module)."""

    key = "backup_compare"
    name = "Compare with backup copies"
    description = (
        "Looks for every audio file of your backup copies (the mirror folders in Settings) in the "
        "Library and says what happened to each one that is missing, changed or empty: removed "
        "by the app, a poorer duplicate, gone before the first scan, or unexpected. Nothing is "
        "written; a file managed recovery still holds can be restored after a preview."
    )
    help_topic = "tool-backup-compare"
    columns = ("File", "Class", "What happened", "Recovery copy")
    why_column = "Why"
    noun = "file"
    cancellable = True
    resumable = True
    takes_query = True
    has_full_tool = False
    filters = (
        ToolFilter(
            "class",
            "Class",
            kind="choice",
            tooltip="Show the files of one class",
            choices=(
                ("Every class", ""),
                *(
                    (CLASS_LABELS[key], key)
                    for key in (
                        "unexpected",
                        "removed_by_app",
                        "poorer_duplicate",
                        "before_first_scan",
                    )
                ),
            ),
            live=True,
            match=_class_match,
        ),
    )
    options = (
        ToolOption(
            "manifest_check",
            "Run a Library manifest check first",
            "Write an incremental Library manifest and compare it with the previous check "
            "before comparing with the backup copies (reads the new and changed files).",
        ),
    )

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        offset: int = 0,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        values = dict(query or {})

        def report(done: int, total: int, text: str) -> None:
            progress(done, total, text)

        result = _mapping(
            service.backup_compare_audit(
                fresh=offset == 0,
                manifest_check=bool(values.get("manifest_check")) and offset == 0,
                limit=_PAGE,
                is_cancelled=is_cancelled,
                progress=report,
            )
        )
        documents = _entries(result.get("rows"))
        report_id = result.get("report_id")
        total = int(result.get("rows_total") or 0)
        while report_id and len(documents) < min(total, MAX_ROWS):
            page = _mapping(
                service.backup_compare_audit(
                    report_id=str(report_id), limit=_PAGE, offset=len(documents)
                )
            )
            more = _entries(page.get("rows"))
            if not more:
                break
            documents.extend(more)
        rows = tuple(self._row(item) for item in documents if int(item.get("index") or 0) >= offset)
        counts = _mapping(result.get("counts"))
        listed = int(result.get("listed") or 0)
        stopped = bool(result.get("stopped"))
        lines = self._lines(result)
        restorable = sum(row.selectable for row in rows)
        headline = (
            f"{_plural(len(rows), 'file')} missing, changed or empty, {restorable:,} restorable"
            if rows
            else "Nothing is missing from the Library"
        )
        unchanged = int(counts.get("unchanged") or 0)
        return AuditOutcome(
            rows=rows,
            headline=headline,
            read_note=f"{listed:,} backup files compared, {unchanged:,} unchanged",
            found=restorable,
            more_available=total > len(documents),
            cancelled=stopped,
            next_offset=result.get("next_offset") if stopped else None,
            read=int(result.get("next_offset") or listed) if stopped else listed,
            total=listed,
            lines=lines,
        )

    def _lines(self, result: Mapping[str, Any]) -> tuple[str, ...]:
        lines: list[str] = []
        for mirror in _entries(result.get("mirrors")):
            skipped = mirror.get("skipped")
            lines.append(
                f"{mirror.get('mirror_root')} → {mirror.get('library_root')}: "
                + (
                    "left out, the mirror does not answer"
                    if skipped == "mirror_unreachable"
                    else "left out, the Library folder does not answer"
                    if skipped == "library_unreachable"
                    else f"{int(mirror.get('files') or 0):,} audio files"
                )
            )
        counts = _mapping(result.get("counts"))
        for key in ("unchanged", "moved_by_app", "written_by_app"):
            if counts.get(key):
                lines.append(f"{CLASS_LABELS[key]}: {int(counts[key]):,}")
        for key, value in _mapping(result.get("by_class")).items():
            lines.append(f"{CLASS_LABELS.get(str(key), str(key))}: {int(value or 0):,}")
        check = _mapping(result.get("manifest_check"))
        if check:
            lines.append(
                f"Latest Library manifest check: {str(check.get('created_at') or '')[:16]}, "
                f"{int(check.get('finding_count') or 0):,} findings"
            )
        else:
            lines.append("No Library manifest check has run yet.")
        return tuple(lines)

    def _row(self, item: Mapping[str, Any]) -> ToolRow:
        path = str(item.get("library_path") or "")
        klass = str(item.get("class") or "")
        kind = str(item.get("kind") or "")
        recovery = str(item.get("recovery") or "none") if item.get("removal") else "none"
        restore = item.get("restore_operation_id")
        tooltip = path
        if item.get("mirror_path"):
            tooltip += f"\nBackup copy: {item['mirror_path']}"
        if item.get("current_path"):
            tooltip += f"\nKept copy: {item['current_path']}"
        return ToolRow(
            key=f"{item.get('index')}:{path}",
            cells=(
                PureWindowsPath(path).name,
                CLASS_LABELS.get(klass, klass),
                KIND_LABELS.get(kind, kind),
                RECOVERY_LABELS.get(recovery, recovery),
            ),
            why=str(item.get("note") or ""),
            needs_choice=bool(restore) and klass != "unexpected",
            selectable=bool(restore),
            tooltip=tooltip,
            payload=dict(item),
        )

    def preview(
        self, service: Any, rows: Sequence[ToolRow], query: Mapping[str, Any] | None = None
    ) -> PreviewOutcome:
        del query
        chosen = [row for row in rows if _mapping(row.payload).get("restore_operation_id")]
        ids = list(
            dict.fromkeys(str(_mapping(row.payload)["restore_operation_id"]) for row in chosen)
        )
        if not ids:
            return PreviewOutcome(None, 0, "Nothing to restore: tick files with a recovery copy.")
        preview = _mapping(service.preview_recovery_restore(operation_ids=ids))
        restorable = _entries(preview.get("restorable"))
        refused = _entries(preview.get("refused"))
        if not restorable or not preview.get("confirmation_id"):
            reason = refused[0].get("message") if refused else "nothing can be restored now"
            return PreviewOutcome(None, 0, f"Nothing to restore · {reason}")
        count = len(restorable)
        companions = int(preview.get("album_companion_count") or 0)
        rows_out = tuple(
            ChangeRow(
                PureWindowsPath(str(item.get("path") or "")).name,
                "File",
                "Missing",
                "Restored" + (" (same album)" if item.get("companion") else ""),
                str(item.get("path") or ""),
            )
            for item in restorable
        )
        spec = WriteConfirmationSpec(
            title=f"Restore {_plural(count, 'file')}",
            summary=(
                f"Each of {_plural(count, 'file')} comes back from managed recovery to the path "
                "it was removed from, verified against its removal's record and never over "
                "another file."
                + (
                    f" {_plural(companions, 'file')} of the same albums come back with them "
                    "(Recovery: restore whole albums)."
                    if companions
                    else ""
                )
            ),
            rows=rows_out,
            steps=(
                "Check each recovery copy against its removal's record and that its path is free.",
                "Move each copy back to its path and verify it.",
                "Undo the carries its removal made (playlist entries, ratings) where all copies "
                "are back.",
                "Scan the restored folders and synchronize them with Plex.",
            ),
            problems=tuple(
                f"{PureWindowsPath(str(item.get('path') or '')).name}: {item.get('message')}"
                for item in refused
            ),
            unchanged=("other files", "tags", "the backup copies"),
            confirm_label=f"Restore {_plural(count, 'file')}",
        )
        return PreviewOutcome(
            spec,
            count,
            f"Preview ready: {_plural(count, 'file')} would be restored. Apply… asks once before "
            "anything moves.",
            context={"confirmation_id": str(preview["confirmation_id"]), "operation_ids": ids},
        )

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        context = _mapping(preview.context)
        result = _mapping(
            service.execute_recovery_restore(
                confirmation_id=str(context["confirmation_id"]),
                operation_ids=list(context.get("operation_ids") or ()),
                progress=progress,
            )
        )
        lines = [f"Restored {item.get('path')}" for item in _entries(result.get("restored"))]
        problems = [
            f"{item.get('path')}: {item.get('message') or item.get('code') or 'not restored'}"
            for item in _entries(result.get("failed"))
        ]
        restored = int(result.get("restored_count") or len(lines))
        return ApplyOutcome(
            message=f"Restored {_plural(restored, 'file')}"
            + (f" · {len(problems):,} refused" if problems else ""),
            undo_operation_id=None,
            count=restored,
            problems=tuple(problems),
            lines=tuple(lines),
        )

    def undo(self, service: Any, operation_id: str) -> str:
        del service, operation_id
        return "A restore has no Undo of its own; the restored files are Library files again."

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        return WriteConfirmationSpec(
            title="Undo",
            summary="A restore has no Undo of its own.",
            rows=(),
            steps=(),
        )

    def choose(self, service: Any, row: ToolRow, value: str) -> str:
        del service, row, value
        return ""


__all__ = ["MAX_ROWS", "RECOVERY_LABELS", "BackupCompareTool"]
