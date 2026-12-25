"""Tools > Audio files > Compare with backup copies (0.8.37 part QX): the five-step page's adapter.

* **Audit** runs ``library.backup_compare.audit`` (read-only) off the GUI thread: every audio
  file of each mirror folder is looked for in the Library, and each missing, changed or emptied
  file gets its class (Unexpected, Removed by the app, A poorer duplicate, Gone before the first
  scan). 0.9.9: what could not be read is "Left out", and "Nothing is missing" is said only
  after every backup file was compared. "Run a Library manifest check first" runs
  ``library.manifest.check`` before it; the latest check's findings join the list either way.
  Pause keeps what was found and Continue goes on from the first file not compared (the operation
  keeps a paused comparison); Cancel forgets the place, and the next audit compares every file
  again.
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

from beatneat.application.backup_comparison import CLASS_LABELS, FINDING_CLASSES, KIND_LABELS
from beatneat.application.restored_file import shown_notices
from beatneat.ui import review_messages as words
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_run import (
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    RowText,
    ToolFilter,
    ToolOption,
    ToolRow,
)
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

# The rows one audit lists at most (pages of the kept report).
MAX_ROWS: Final = 20_000
_PAGE: Final = 1_000


_CLASSES: Final = {
    "unexpected": words.TOOL_META_CLASS_SURPRISE,
    "not_compared": words.TOOL_META_LEFT_OUT,
    "removed_by_app": words.TOOL_META_CLASS_REMOVED,
    "poorer_duplicate": words.TOOL_META_CLASS_DUPLICATE,
    "before_first_scan": words.TOOL_META_CLASS_BEFORE,
}
_KINDS: Final = {
    "missing": words.TOOL_META_MISSING,
    "changed": words.TOOL_META_KIND_CHANGED,
    "zero_length": words.TOOL_META_KIND_EMPTY,
    "unreadable": words.HOME_NOT_CHECKED,
}
# The classes that say something about the Library is wrong or not known.
_ATTENTION: Final = ("unexpected", "before_first_scan", "not_compared")
_RECOVERY: Final = {
    "present": words.TOOL_META_RECOVERY_PRESENT,
    "changed": words.TOOL_META_RECOVERY_CHANGED,
    "missing": words.TOOL_META_RECOVERY_MISSING,
    "recycle_bin": words.TOOL_META_RECOVERY_BIN,
    "none": words.TOOL_META_RECOVERY_NONE,
}
RECOVERY_LABELS: Final[dict[str, str]] = {key: value.text for key, value in _RECOVERY.items()}
_NOTES: Final = {
    message.text: message
    for message in (
        words.TOOL_META_NOTE_POORER,
        words.TOOL_META_NOTE_LOST,
        words.TOOL_META_NOTE_NONE,
        words.TOOL_META_NOTE_REMOVED,
        words.TOOL_META_NOTE_BEFORE,
        words.TOOL_META_NOTE_UNRECORDED,
        words.TOOL_META_NOTE_EMPTY,
        words.TOOL_META_NOTE_UNSCANNED,
        words.TOOL_META_NOTE_CHANGED,
        words.TOOL_META_NOTE_LATER,
        words.TOOL_ADAPTER_CHANGED,
        words.CHANGED_SOUND_UNCERTAIN_ROW,
        words.LIBRARY_OUTSIDE,
        words.AUDIO_GAIN_FOLDER,
        words.COVERS_WRITE_TRACK_ERROR,
    )
}


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _entries(value: object) -> list[Mapping[str, Any]]:
    return [item for item in value if isinstance(item, Mapping)] if isinstance(value, list) else []


def _plural(count: int, noun: str) -> str:
    return f"{count:,} {noun if count == 1 else noun + 's'}"


def _class_match(row: ToolRow, value: str) -> bool:
    return not value or _mapping(row.payload).get("class") == value


def _recovery(item: Mapping[str, Any]) -> str:
    return str(item.get("recovery") or "none") if item.get("removal") else "none"


def _row_text(row: ToolRow) -> RowText:
    """Only the built-in labels and complete stock findings are translated."""
    item = _mapping(row.payload)
    klass = _CLASSES.get(str(item.get("class") or ""))
    kind = _KINDS.get(str(item.get("kind") or ""))
    recovery = _RECOVERY.get(_recovery(item))
    cells = (
        row.cells[0],
        klass() if klass else row.cells[1],
        kind() if kind else row.cells[2],
        recovery() if recovery else row.cells[3],
    )
    note = _NOTES.get(row.why)
    tip = str(item.get("library_path") or "")
    if item.get("mirror_path"):
        tip += "\n" + words.TOOL_META_BACKUP_PATH(path=str(item["mirror_path"]))
    if item.get("current_path"):
        tip += "\n" + words.TOOL_META_KEPT_PATH(path=str(item["current_path"]))
    if item.get("problem"):
        tip += f"\n{item['problem']}"
    return cells, note() if note else row.why, tip


class BackupCompareTool:
    """The comparison's part of the five steps (see the module)."""

    key = "backup_compare"
    name = "Compare with backup copies"
    # 0.9.8: a restore has no Undo of its own: no Undo step on the step rail.
    has_undo = False
    description = words.TOOL_META_BACKUP_INTRO.text
    help_topic = "tool-backup-compare"
    columns = (
        words.TOOL_ADAPTER_FILE.text,
        words.TOOL_SERVER_CLASS.text,
        words.TOOL_META_HAPPENED.text,
        words.TOOL_META_RECOVERY.text,
    )
    why_column = words.TOOL_ADAPTER_WHY.text
    noun = "file"
    cancellable = True
    resumable = True
    takes_query = True
    has_full_tool = False
    filters = (
        ToolFilter(
            "class",
            words.TOOL_SERVER_CLASS.text,
            kind="choice",
            tooltip=words.TOOL_META_CLASS_TIP.text,
            choices=(
                (words.TOOL_META_CLASS_ALL.text, ""),
                *((CLASS_LABELS[key], key) for key in FINDING_CLASSES),
            ),
            live=True,
            match=_class_match,
        ),
    )
    options = (
        ToolOption(
            "manifest_check",
            words.TOOL_META_MANIFEST.text,
            words.TOOL_META_MANIFEST_TIP.text,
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
        by_class = _mapping(result.get("by_class"))
        unread = int(counts.get("not_compared") or 0)
        differ = len(rows) - sum(
            _mapping(row.payload).get("class") == "not_compared" for row in rows
        )
        skipped = any(mirror.get("skipped") for mirror in _entries(result.get("mirrors")))
        partial = stopped or skipped or unread > 0
        headings = self._headings(differ, restorable, listed, partial=partial)
        unchanged = int(counts.get("unchanged") or 0)
        return AuditOutcome(
            rows=rows,
            headline=headings[0](),
            read_note=f"{listed:,} backup files compared, {unchanged:,} unchanged",
            # The hub calls a tool with 0 found OK.
            found=max(
                restorable,
                sum(int(by_class.get(key) or 0) for key in _ATTENTION),
                int(partial or not listed),
            ),
            more_available=total > len(documents),
            cancelled=stopped,
            next_offset=result.get("next_offset") if stopped else None,
            read=int(result.get("next_offset") or listed) if stopped else listed,
            total=listed,
            lines=lines,
            display_summary=lambda: (
                headings[1](),
                words.TOOL_META_BACKUP_READ(listed=listed, unchanged=unchanged),
            ),
        )

    def found_in(self, rows: Sequence[ToolRow]) -> int:
        """What a list a Continue added to counts as found: a lost song without a recovery copy
        is found too (the hub calls a tool with 0 found OK)."""

        return sum(
            row.selectable or _mapping(row.payload).get("class") in _ATTENTION for row in rows
        )

    @staticmethod
    def _headings(
        differ: int, restorable: int, listed: int, *, partial: bool
    ) -> tuple[Callable[[], str], Callable[[], str]]:
        """The headline in English and as shown. "Nothing is missing" is only said after every
        backup file was compared."""

        rest: Any = None
        if not listed:
            rest = words.HOME_NOT_CHECKED
        elif partial:
            rest = words.CHANGED_PARTIAL
        elif not differ:
            rest = words.TOOL_META_BACKUP_EMPTY
        english = (
            f"{_plural(differ, 'file')} missing, changed or empty, {restorable:,} restorable"
            if differ
            else ""
        )

        def plain() -> str:
            return " · ".join(filter(None, (english, rest and rest.text)))

        def shown() -> str:
            found = words.TOOL_META_BACKUP_HEAD(n=differ, restorable=restorable) if differ else ""
            return " · ".join(filter(None, (found, rest and rest())))

        return plain, shown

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
        recovery = _recovery(item)
        restore = item.get("restore_operation_id")
        tooltip = path
        if item.get("mirror_path"):
            tooltip += f"\nBackup copy: {item['mirror_path']}"
        if item.get("current_path"):
            tooltip += f"\nKept copy: {item['current_path']}"
        if item.get("problem"):
            tooltip += f"\n{item['problem']}"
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
            display_text=_row_text,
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
            return PreviewOutcome(None, 0, words.TOOL_META_RESTORE_TICK())
        preview = _mapping(service.preview_recovery_restore(operation_ids=ids))
        restorable = _entries(preview.get("restorable"))
        refused = _entries(preview.get("refused"))
        if not restorable or not preview.get("confirmation_id"):
            reason = str(refused[0].get("message")) if refused else words.TOOL_META_RESTORE_NONE()
            return PreviewOutcome(None, 0, words.TOOL_META_RESTORE_REASON(reason=reason))
        count = len(restorable)
        companions = int(preview.get("album_companion_count") or 0)
        rows_out = tuple(
            ChangeRow(
                PureWindowsPath(str(item.get("path") or "")).name,
                words.TOOL_ADAPTER_FILE(),
                words.TOOL_META_MISSING(),
                words.TOOL_META_COMPANION()
                if item.get("companion")
                else words.TOOL_META_RESTORED(),
                str(item.get("path") or ""),
            )
            for item in restorable
        )
        spec = WriteConfirmationSpec(
            title=words.TOOL_META_RESTORE_TITLE(n=count),
            summary=(
                words.TOOL_META_RESTORE_SUMMARY(n=count)
                + (" " + words.TOOL_META_RESTORE_MORE(n=companions) if companions else "")
            ),
            rows=rows_out,
            steps=(
                words.TOOL_META_RESTORE_CHECK(),
                words.TOOL_META_RESTORE_MOVE(),
                words.TOOL_META_RESTORE_CARRIES(),
                words.TOOL_META_RESTORE_SCAN(),
            ),
            problems=tuple(
                f"{PureWindowsPath(str(item.get('path') or '')).name}: {item.get('message')}"
                for item in refused
            ),
            unchanged=(
                words.ACTIVITY_TRIM_OTHERS(),
                words.TOOL_ADAPTER_TAGS(),
                words.TOOL_META_UNCHANGED_BACKUPS(),
            ),
            confirm_label=words.TOOL_META_RESTORE_TITLE(n=count),
            # 0.9.8: in view, as the page shows no Undo step for it.
            reversibility=words.TOOL_META_RESTORE_NO_UNDO(),
            no_undo=True,
        )
        return PreviewOutcome(
            spec,
            count,
            words.TOOL_META_RESTORE_PREVIEW(n=count),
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
        back = _entries(result.get("restored"))
        lines = [f"Restored {item.get('path')}" for item in back]
        failed = _entries(result.get("failed"))
        problems = [
            f"{item.get('path')}: "
            f"{item.get('message') or item.get('code') or words.TOOL_META_RESTORE_FAILED()}"
            for item in failed
        ]
        # The file is back. A recovery copy had to stay, and the text says where.
        problems += shown_notices([str(item["notice"]) for item in back if item.get("notice")])
        restored = int(result.get("restored_count") or len(lines))
        return ApplyOutcome(
            message=words.TOOL_META_RESTORE_DONE(n=restored)
            + (" · " + words.TOOL_META_RESTORE_REFUSED(n=len(failed)) if failed else ""),
            undo_operation_id=None,
            count=restored,
            problems=tuple(problems),
            lines=tuple(lines),
        )

    def undo(self, service: Any, operation_id: str) -> str:
        del service, operation_id
        return words.TOOL_META_RESTORE_NO_UNDO()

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
