"""``RepairTool``, the base of the tag repairs on the shared tool page (0.9.9).

Artist names is in ``artist_names_tool.py``, Release IDs in ``release_ids_tool.py``, Credits and
Copied comments in ``earlier_writes_tools.py`` and Files named as another format in
``content_mismatch_tool.py``. The helpers every adapter shares are in ``ui/tool_common.py``.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any, Final

from beatneat.application.over_long_paths import renamed_to_fit_rows
from beatneat.messages import Message
from beatneat.ui import review_messages as words
from beatneat.ui.credit_details import refusal_text
from beatneat.ui.gui_thread_priority import long_lived_build
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_common import (
    MAX_FILES,
    change_rows,
    entries,
    mapping,
    plural,
    refused_lines,
)
from beatneat.ui.tool_run import (
    ActionOutcome,
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    ToolFilter,
    ToolOption,
    ToolRow,
)
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec
from beatneat.ui.write_results import write_problems

# Why a file was not written when the person stopped the write between two parts
# (``automation/isolated_writes.py``: STOPPED_REASON).
STOPPED: Final = "stopped"


# Shared helpers (0.8.37: in ui/tool_common.py, shared with the adapters of the retired
# windows) ------------------------------------------------------------------------------------

_mapping = mapping
_entries = entries
_plural = plural


def _files(count: int) -> str:
    return words.TOOL_ADAPTER_NUMBER_FILES(n=count)


def _repair_summary(count: int, repairable: int, scanned: int, total: int) -> tuple[str, str]:
    return (
        words.TOOL_ADAPTER_REPAIRABLE(files_text=_files(count), repairable=repairable)
        if count
        else words.TOOL_ADAPTER_NO_REPAIR(),
        words.TOOL_ADAPTER_SCANNED(done=scanned, n=total),
    )


def repair_undo_spec(name: str, outcome: ApplyOutcome, extra: str = "") -> WriteConfirmationSpec:
    count = max(1, outcome.count)
    title = words.TOOL_ADAPTER_UNDO_FILES(n=count)
    return WriteConfirmationSpec(
        title=title,
        summary=words.TOOL_ADAPTER_UNDO_SUMMARY(operation=name) + (f" {extra}" if extra else ""),
        rows=(),
        steps=(
            words.TOOL_ADAPTER_UNDO_VERIFY(),
            words.TOOL_ADAPTER_UNDO_BACKUP(),
            words.TOOL_ADAPTER_UNDO_LOG(),
        ),
        confirm_label=title,
        unchanged=(words.TOOL_ADAPTER_AUDIO(), words.TOOL_ADAPTER_UNCHANGED()),
    )


# The repair tools (release IDs, credits, copied comments) ------------------------------------


def plain(value: object) -> str:
    """0.9.9: a value of a check or a plan in one form, to compare two of them: the background
    server's answers hold lists where the window's own hold tuples."""

    return json.dumps(value, sort_keys=True, default=str)


def reasons_by_file(items: Sequence[Mapping[str, Any]]) -> dict[Path, str]:
    """0.9.9: why each of these files was not changed, by its path."""

    return {
        Path(str(item.get("path"))): str(item.get("message") or "")
        or refusal_text(item, display=True)
        for item in items
    }


def undo_offered(result: Mapping[str, Any]) -> bool:
    """0.9.9: whether a check or a plan says that its repair can be undone. It can't be when the
    backups go after the write (**Backup strategy**: *Database history only*)."""

    return _mapping(result.get("undo")).get("available") is not False


class RepairTool:
    """Audit written files, preview the repair of the chosen ones, apply it, undo it."""

    key = ""
    name = ""
    description = ""
    help_topic = ""
    columns: tuple[str, ...] = ()
    why_column = "Why"
    noun = "file"
    # 0.9.8: Preview plans at most this many files (the page says so).
    preview_limit = MAX_FILES
    statuses: tuple[str, ...] = ()
    repair_noun = words.TOOL_ADAPTER_UNDO_NOUN_REPAIRS
    verb = "Repair"
    cancellable = False
    # 0.8.20: the audit pauses and stops between two chunks of files with what it
    # read so far, and a Resume goes on at the next file (``offset``).
    resumable = False
    # 0.8.21: each row is one file (its key is the path): the results' right-click menu plays
    # and shows it (ui/track_menu_controller.py).
    rows_are_files = True
    # 0.8.36 (6A stage 1): a tool whose window retired reads the page's filters and options
    # (``takes_query``), pages through its results (``pages``) and shows a file in full
    # (``has_details``); see ui/tool_run.py.
    takes_query = False
    pages = False
    has_details = False
    filters: tuple[ToolFilter, ...] = ()
    options: tuple[ToolOption, ...] = ()
    # 0.9.9: the heading of the result, and whether the last check ended before its last file.
    found_words: Message
    none_words: Message
    stopped_early = False

    def _audit_call(
        self,
        service: Any,
        progress: Any,
        is_cancelled: Callable[[], bool],
        offset: int = 0,
        query: Mapping[str, Any] | None = None,
    ) -> Any:
        raise NotImplementedError

    def _row(self, item: Mapping[str, Any]) -> ToolRow:
        raise NotImplementedError

    def _preview_call(
        self, service: Any, paths: list[Path], query: Mapping[str, Any] | None = None
    ) -> Any:
        raise NotImplementedError

    def _execute_call(
        self,
        service: Any,
        confirmation_id: str,
        paths: list[Path],
        progress: Progress,
        query: Mapping[str, Any] | None = None,
    ) -> Any:
        raise NotImplementedError

    def _undo_call(self, service: Any, operation_id: str) -> Any:
        raise NotImplementedError

    def _label(self, field: object) -> str:
        return str(field)

    def _details(self, item: Mapping[str, Any]) -> str:
        return ""

    def details_text(self, row: ToolRow) -> str:
        return self._details(_mapping(row.payload))

    def adjust_rows(
        self, rows: Sequence[ToolRow], query: Mapping[str, Any] | None
    ) -> tuple[ToolRow, ...]:
        """The rows as the options now list them (an option changed on the page)."""

        del query
        return tuple(rows)

    def _audit_lines(self, result: Mapping[str, Any], rows: Sequence[ToolRow]) -> tuple[str, ...]:
        return ()

    def _refused_problems(self, refused: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
        return refused_lines(refused)

    def _apply_lines(self, result: Mapping[str, Any]) -> tuple[str, ...]:
        return ()

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        offset: int = 0,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        def report(done: int, total: int | None, text: str) -> None:
            progress(offset + done, offset + total if total else 0, text)

        # 0.8.35 (part QB): the write journal (175,000 writes on production) is a large,
        # long-lived build (gui_thread_priority).
        with long_lived_build():
            result = _mapping(self._audit_call(service, report, is_cancelled, offset, query))
        rows = self.adjust_rows(
            tuple(self._row(item) for item in _entries(result.get("items"))), query
        )
        repairable = sum(row.selectable for row in rows)
        scanned = int(result.get("offset") or 0) + int(result.get("scanned") or 0)
        total = int(result.get("written_files_total") or scanned)
        next_offset = result.get("next_offset")
        page_end = min(total, int(result.get("offset") or 0) + int(result.get("limit") or 0))
        return AuditOutcome(
            display_summary=partial(_repair_summary, len(rows), repairable, scanned, total),
            rows=rows,
            headline=(
                f"{_plural(len(rows), 'file')} to look at, {repairable:,} repairable"
                if rows
                else "Nothing to repair"
            ),
            read_note=f"{scanned:,} of {_plural(total, 'written file')} read",
            found=repairable,
            more_available=result.get("next_offset") is not None,
            cancelled=bool(result.get("cancelled")),
            next_offset=next_offset if isinstance(next_offset, int) else None,
            read=scanned,
            total=page_end or total,
            lines=self._audit_lines(result, rows),
        )

    def preview(
        self, service: Any, rows: Sequence[ToolRow], query: Mapping[str, Any] | None = None
    ) -> PreviewOutcome:
        paths = [Path(row.key) for row in rows][:MAX_FILES]
        preview = _mapping(self._preview_call(service, paths, query))
        files = _entries(preview.get("files"))
        # 0.9.9: never more than the list showed. A file with other changes now is left out.
        other = self._other_changes(rows, files)
        if other:
            paths = [path for path in paths if path not in other]
            preview = _mapping(self._preview_call(service, paths, query)) if paths else {}
            files = _entries(preview.get("files"))
            if not files or self._other_changes(rows, files):
                return PreviewOutcome(None, 0, words.RELEASE_IDS_OTHER_NOW(n=len(other)))
        refused = _entries(preview.get("refused"))
        lines: tuple[str, ...] = tuple(
            f"  not repaired: {item.get('path')} · "
            + " · ".join(part for part in self._refused_problems([item]) if part)
            for item in refused[:50]
        )
        if len(rows) > MAX_FILES:
            lines = (
                f"A repair names at most {MAX_FILES} files; planning the first {MAX_FILES} of "
                f"{len(rows):,}.",
                *lines,
            )
        if not files or not preview.get("confirmation_id"):
            return PreviewOutcome(
                None,
                0,
                words.TOOL_ADAPTER_NOTHING_REPAIR(
                    excluded=len(refused), skipped=int(preview.get("skipped_count") or 0)
                ),
                lines=lines,
            )
        capacity = _mapping(preview.get("recovery_capacity"))
        if capacity.get("allowed") is False:
            return PreviewOutcome(
                None,
                0,
                words.TOOL_ADAPTER_NO_CAPACITY(detail=str(capacity.get("message"))),
                lines=lines,
            )
        problems = self._refused_problems(refused)
        if other:
            problems = (words.RELEASE_IDS_OTHER_NOW(n=len(other)), *problems)
        if len(rows) > MAX_FILES:
            problems += (
                words.TOOL_ADAPTER_FILE_LIMIT(limit=MAX_FILES, first=MAX_FILES, selected=len(rows)),
            )
        if capacity.get("low_disk_warning"):
            problems += (words.TOOL_ADAPTER_LOW_CAPACITY(detail=str(capacity.get("message"))),)
        count = len(files)
        # 0.8.x (unreleased; over_long_paths): files whose path was too long to keep.
        fitted = len(renamed_to_fit_rows(files))
        # 0.8.37: what else the write does (Copied comments: emptied trailer comments restored).
        note = self._preview_note(preview)
        summary = self._summary(count) + (f" {note}" if note else "")
        undo = undo_offered(preview)
        title = words.TOOL_ADAPTER_REPAIR_FILES(n=count)
        if fitted:
            summary += " " + " ".join(
                (
                    words.TOOL_ADAPTER_BACKUP_UNDO() if undo else words.RELEASE_IDS_BACKUP_GOES(),
                    words.TOOL_ADAPTER_FITTED(files_text=_files(fitted)),
                    words.TOOL_ADAPTER_OVER_LENGTH(),
                )
            )
        elif undo:
            summary += " " + words.TOOL_ADAPTER_SAME_PATH()
        else:
            summary += f" {words.RELEASE_IDS_KEEPS_PATH()} {words.RELEASE_IDS_BACKUP_GOES()}"
        spec = WriteConfirmationSpec(
            title=title,
            summary=summary,
            rows=self._confirm_rows(files),
            steps=(
                words.TOOL_ADAPTER_CHECK_FILE(),
                words.TOOL_ADAPTER_BACKUP(),
                words.TOOL_ADAPTER_TAG_REPAIR(),
                words.TOOL_ADAPTER_LOG_REPAIR(),
            ),
            problems=problems,
            unchanged=(
                (
                    words.TOOL_ADAPTER_OTHER_TAG(),
                    words.TOOL_ADAPTER_NAMES_FOLDERS(),
                    words.TOOL_ADAPTER_AUDIO(),
                )
                if not fitted
                else (
                    words.TOOL_ADAPTER_OTHER_TAG(),
                    words.TOOL_ADAPTER_OTHER_NAMES_FOLDERS(),
                    words.TOOL_ADAPTER_AUDIO(),
                )
            ),
            confirm_label=title,
            reversibility="" if undo else words.APPLY_BACKUP_NO_UNDO(),
            no_undo=not undo,
            required_acknowledgement="" if undo else words.RELEASE_IDS_NO_UNDO_TICK(),
        )
        return PreviewOutcome(
            spec,
            count,
            words.TOOL_ADAPTER_PREVIEW_READY(files_text=_files(count)),
            context={
                "confirmation_id": str(preview["confirmation_id"]),
                "paths": [str(path) for path in paths],
                "query": dict(_mapping(query)),
                "keys": [row.key for row in rows],
                "left_out": reasons_by_file(refused),
            },
            lines=(
                f"Repair preview: {_plural(count, 'file')}"
                + (f", {_plural(len(refused), 'file')} left out" if refused else ""),
                *lines,
            ),
        )

    def found_text(self, found: int) -> str:
        """The heading of the result (0.9.9). A check that stopped early never says that all is
        right: it did not read the rest."""

        if found:
            return self.found_words(n=found)
        return words.RELEASE_IDS_NONE_YET() if self.stopped_early else self.none_words()

    def _shown_changes(self, row: ToolRow) -> list[Mapping[str, Any]]:
        """The changes the results showed for a file, in the form a plan has them."""

        return _entries(_mapping(_mapping(row.payload).get("planned")).get("changes"))

    def _other_changes(
        self, rows: Sequence[ToolRow], files: Sequence[Mapping[str, Any]]
    ) -> set[Path]:
        """The planned files whose changes are no longer the ones their row showed."""

        shown = {Path(row.key): self._shown_changes(row) for row in rows}
        return {
            path
            for item in files
            if (path := Path(str(item.get("path")))) in shown
            and plain(shown[path]) != plain(_entries(item.get("changes")))
        }

    def _confirm_rows(self, files: Sequence[Mapping[str, Any]]) -> tuple[ChangeRow, ...]:
        """Every change of the plan, as the confirmation lists it."""

        return change_rows(files, label=self._label, keeps_paths=True)

    def _summary(self, count: int) -> str:
        return words.TOOL_ADAPTER_REPAIR_SUMMARY(files_text=_files(count))

    def _preview_note(self, preview: Mapping[str, Any]) -> str:
        """A sentence the confirmation's summary adds (0.8.37); none by default."""

        del preview
        return ""

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        context = _mapping(preview.context)
        result = _mapping(
            self._execute_call(
                service,
                str(context["confirmation_id"]),
                [Path(str(path)) for path in context.get("paths") or []],
                progress,
                _mapping(context.get("query")),
            )
        )
        written = self._written_paths(result)
        keys = {Path(key): str(key) for key in context.get("keys") or ()}
        not_written = _entries(result.get("not_written"))
        # 0.9.9: why a file comes back without its tick. Only one that a stopped write never got
        # to keeps it; a write that broke off says why, and every tick it had is asked for again.
        planned: Mapping[Path, str] = context.get("left_out") or {}
        reasons = {
            **planned,
            **reasons_by_file([*not_written, *_entries(result.get("failed_files"))]),
        }
        return replace(
            self._applied(result),
            written=tuple(key for path, key in keys.items() if path in written),
            left_out={keys[path]: why for path, why in reasons.items() if path in keys},
            not_reached=tuple(
                keys[path]
                for item in not_written
                if item.get("reason") == STOPPED and (path := Path(str(item.get("path")))) in keys
            ),
        )

    def _written_paths(self, result: Mapping[str, Any]) -> frozenset[Path]:
        """The files the write changed, as they were named before it (0.9.9)."""

        return frozenset(Path(str(item.get("path"))) for item in _entries(result.get("files")))

    def _applied(self, result: Mapping[str, Any]) -> ApplyOutcome:
        """What the write did, from the operation's own result."""

        undo = _mapping(result.get("undo"))
        count = int(result.get("file_count") or 0)
        return ApplyOutcome(
            f"{self._done_verb()} {_plural(count, 'file')}.",
            str(undo.get("operation_id"))
            if undo.get("available") and undo.get("operation_id")
            else None,
            count,
            write_problems(result),
            lines=self._apply_lines(result),
        )

    def _done_verb(self) -> str:
        return "Repaired"

    def undo(self, service: Any, operation_id: str) -> str | ActionOutcome:
        """Put the files back. A repair of many files is undone part by part, newest first: when
        one part is refused, the result says so and Undo stays offered for the rest (0.9.9)."""

        result = _mapping(self._undo_call(service, operation_id))
        count = int(result.get("restored_count") or 0)
        message = f"Undo restored {_plural(count, 'file')}."
        partly = bool(result.get("chunks_not_undone"))
        if partly:
            left_out = _entries(result.get("left_out"))
            why = str(result.get("refusal") or "") or next(
                (text for item in left_out if (text := str(item.get("message") or ""))),
                words.TAGS_UNDO_STOPPED(),
            )
            message = words.TAGS_UNDO_PARTLY(n=count, why=why)
        restored = [
            str(entry.get("path") or f"{entry.get('from')} → {entry.get('to')}")
            if isinstance(entry, Mapping)
            else str(entry)
            for entry in result.get("restored") or []
            if entry
        ]
        if not restored and not partly:
            return message
        return ActionOutcome(
            message, tuple(f"  restored: {path}" for path in restored), keep_undo=partly
        )

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        return repair_undo_spec(self.repair_noun(), outcome)

    def choose(self, service: Any, row: ToolRow, value: str) -> str:
        del service, row, value
        return "This tool has no choices to make."


__all__ = [
    "RepairTool",
    "plain",
    "reasons_by_file",
    "repair_undo_spec",
    "undo_offered",
]
