"""``RepairTool``, the base of the tag repairs on the shared tool page (0.9.9).

Artist names is in ``artist_names_tool.py``, Release IDs in ``release_ids_tool.py``, Credits and
Copied comments in ``earlier_writes_tools.py`` and Files named as another format in
``content_mismatch_tool.py``. The helpers every adapter shares are in ``ui/tool_common.py``.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from itertools import batched
from pathlib import Path
from typing import Any, Final
from uuid import uuid4

from beatneat.application.over_long_paths import renamed_to_fit_rows
from beatneat.messages import Message
from beatneat.ui import messages_review as run_words
from beatneat.ui import review_messages as words
from beatneat.ui import run_capacity
from beatneat.ui.audit_controls import AuditInterrupted
from beatneat.ui.credit_details import refusal_text
from beatneat.ui.gui_thread_priority import long_lived_build
from beatneat.ui.playlists_left_words import playlists_left_words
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
    server explicitly says Undo is unavailable."""

    return _mapping(result.get("undo")).get("available") is not False


@dataclass(frozen=True, slots=True)
class _RepairParts:
    plans: tuple[PreviewOutcome, ...]
    # The larger recovery limits that were confirmed for all parts together, and what plans a
    # part again: every part fills the folder, so the limits of the next one are other ones.
    room: Mapping[str, Any] | None = None
    groups: tuple[tuple[ToolRow, ...], ...] = ()
    query: Mapping[str, Any] | None = None


class RepairTool:
    """Audit written files, preview the repair of the chosen ones, apply it, undo it."""

    key = ""
    name = ""
    description = ""
    help_topic = ""
    columns: tuple[str, ...] = ()
    why_column = "Why"
    noun = "file"
    preview_progress = True
    preview_cancellable = True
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
    # Whether the service takes a larger recovery limit for one repair.
    raises_limits = True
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

    preview_title = words.TOOL_ADAPTER_REPAIR_FILES
    ready_text = words.TOOL_ADAPTER_PREVIEW_READY

    def preview(
        self,
        service: Any,
        rows: Sequence[ToolRow],
        query: Mapping[str, Any] | None = None,
        *,
        progress: Progress | None = None,
        is_cancelled: Callable[[], bool] = lambda: False,
    ) -> PreviewOutcome:
        if len({Path(row.key) for row in rows}) != len(rows):
            return PreviewOutcome(None, 0, words.RELEASE_IDS_OTHER_NOW(n=len(rows)))
        if len(rows) <= MAX_FILES:
            only = self._preview_part(service, rows, query)
            if only.spec is None:
                return only
            return replace(only, spec=run_capacity.recovery_question(only.spec, only.context))

        groups: list[tuple[ToolRow, ...]] = []
        parts: list[PreviewOutcome] = []
        specs: list[WriteConfirmationSpec] = []
        checked = 0
        for group in batched(rows, MAX_FILES):
            if is_cancelled():
                raise AuditInterrupted
            part = self._preview_part(service, group, query)
            checked += len(group)
            if progress:
                progress(checked, len(rows), part.message)
            if part.spec is None:
                return part
            if part.spec.no_undo:
                return PreviewOutcome(None, 0, words.TAGS_PARTS_BACKUP())
            specs.append(part.spec)
            groups.append(tuple(group))
            parts.append(part)

        try:
            room = run_capacity.cover_allowance(
                [
                    {
                        "recovery_capacity": part.context.get("capacity"),
                        "recovery_notice": part.context.get("recovery_notice"),
                        "backup_directory": part.context.get("backup_directory"),
                    }
                    for part in parts
                ],
                *run_capacity.saved_limits(service),
            )
        except ValueError as error:
            return PreviewOutcome(None, 0, str(error))
        if room and not self.raises_limits:
            detail = run_capacity.backup_words(room)
            return PreviewOutcome(None, 0, words.TOOL_ADAPTER_NO_CAPACITY(detail=detail))
        count = sum(part.count for part in parts)
        title = self.preview_title(n=count)
        message = self.ready_text(files_text=_files(count))
        # Keep every part's specific backup, path and playlist notices with its changes.
        spec = replace(
            specs[0],
            title=title,
            confirm_label=title,
            scope="",
            other_files="",
            summary=words.TAGS_PARTS_SUMMARY(),
            rows=tuple(row for spec in specs for row in spec.rows),
            steps=tuple(dict.fromkeys(step for spec in specs for step in spec.steps)),
            problems=tuple(reason for spec in specs for reason in spec.problems),
            unchanged=tuple(dict.fromkeys(text for spec in specs for text in spec.unchanged)),
            extra_details="\n\n".join(
                text for spec in specs for text in (spec.summary, spec.extra_details) if text
            ),
        )
        planned = tuple(path for part in parts for path in part.planned or ())
        return PreviewOutcome(
            run_capacity.recovery_question(spec.for_files(planned), {"raise_limits": room}),
            count,
            message,
            context=_RepairParts(tuple(parts), room, tuple(groups) if room else (), query),
            lines=tuple(line for part in parts for line in part.lines),
            planned=planned,
        )

    def _preview_part(
        self, service: Any, rows: Sequence[ToolRow], query: Mapping[str, Any] | None = None
    ) -> PreviewOutcome:
        paths = [Path(row.key) for row in rows]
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
        if not files or not run_capacity.token(preview):
            return PreviewOutcome(
                None,
                0,
                words.TOOL_ADAPTER_NOTHING_REPAIR(
                    excluded=len(refused), skipped=int(preview.get("skipped_count") or 0)
                ),
                lines=lines,
            )
        capacity = _mapping(preview.get("recovery_capacity"))
        if capacity.get("allowed") is False and not preview.get("raise_limits"):
            return PreviewOutcome(
                None,
                0,
                words.TOOL_ADAPTER_NO_CAPACITY(detail=str(capacity.get("message"))),
                lines=lines,
            )
        problems = self._refused_problems(refused)
        if notice := preview.get("recovery_notice"):
            problems = (str(notice), *problems)
        if other:
            problems = (words.RELEASE_IDS_OTHER_NOW(n=len(other)), *problems)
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
                    words.APPLY_RETAINED_ONE() if undo else words.RELEASE_IDS_BACKUP_GOES(),
                    words.TOOL_ADAPTER_FITTED(files_text=_files(fitted)),
                    words.TOOL_ADAPTER_OVER_LENGTH(),
                )
            )
        elif undo:
            summary += " " + words.TOOL_ADAPTER_SAME_PATH()
        else:
            summary += f" {words.RELEASE_IDS_KEEPS_PATH()} {words.RELEASE_IDS_BACKUP_GOES()}"
        changes, details = self._repair_confirmation(files, rows)
        spec = WriteConfirmationSpec(
            title=title,
            summary=summary,
            rows=changes,
            extra_details=details,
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
            planned=tuple(str(item["path"]) for item in files),
            context={
                "confirmation_id": str(run_capacity.token(preview)),
                "paths": [str(path) for path in paths],
                "query": dict(_mapping(query)),
                "keys": [row.key for row in rows],
                "left_out": reasons_by_file(refused),
                "capacity": capacity,
                "recovery_notice": preview.get("recovery_notice"),
                "backup_directory": preview.get("backup_directory"),
                "raise_limits": preview.get("raise_limits"),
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
            if (path := Path(str(item.get("path")))) not in shown
            or plain(shown[path]) != plain(_entries(item.get("changes")))
        }

    def _repair_confirmation(
        self, files: Sequence[Mapping[str, Any]], rows: Sequence[ToolRow]
    ) -> tuple[tuple[ChangeRow, ...], str]:
        return self._confirm_rows(files), ""

    def _confirm_rows(self, files: Sequence[Mapping[str, Any]]) -> tuple[ChangeRow, ...]:
        """Every change of the plan, as the confirmation lists it."""

        return change_rows(files, label=self._label, keeps_paths=True)

    def _summary(self, count: int) -> str:
        return words.TOOL_ADAPTER_REPAIR_SUMMARY(files_text=_files(count))

    def _preview_note(self, preview: Mapping[str, Any]) -> str:
        """A sentence the confirmation's summary adds (0.8.37); none by default."""

        del preview
        return ""

    @staticmethod
    def holds_between_items(preview: PreviewOutcome) -> bool:
        return isinstance(preview.context, _RepairParts)

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        return self.apply_with_stop(service, preview, progress, lambda: False)

    def apply_with_stop(
        self,
        service: Any,
        preview: PreviewOutcome,
        progress: Progress,
        stopped: Callable[[], bool],
    ) -> ApplyOutcome:
        if not isinstance(preview.context, _RepairParts):
            return self._apply_part(service, preview, progress)

        confirmed = preview.context
        parts = confirmed.plans
        results: list[ApplyOutcome] = []
        problems: list[str] = []
        receipts: list[str] = []
        count = attempted = 0
        cancelled = False
        for index, part in enumerate(parts):
            if stopped():
                cancelled = True
                break

            def report(
                done: int, total: int, text: str, start: int = count, size: int = part.count
            ) -> None:
                progress(start + min(size, done * size // max(1, total)), preview.count, text)

            try:
                if confirmed.room:  # before the call: the files of a refused part were not reached
                    part = self._planned_again(service, confirmed, index)
                attempted += 1
                result = self._apply_part(service, part, report)
            except Exception as error:
                # There is no receipt for this call. Do not retry it on the person's behalf.
                if not results:
                    raise
                problems.append(str(error))
                break
            results.append(result)
            problems.extend(result.problems)
            count += result.count
            if result.undo_operation_id:
                receipts.append(result.undo_operation_id)
            progress(count, preview.count, result.message)
            if result.count != part.count or not result.undo_operation_id or result.problems:
                break

        operation = None
        if receipts:
            operation = "parts:" + uuid4().hex
            self._undo_group = operation, receipts
        return ApplyOutcome(
            words.TAGS_PARTS_DONE(n=count, total=preview.count),
            operation,
            count,
            tuple(problems),
            lines=tuple(text for result in results for text in (result.message, *result.lines)),
            written=tuple(key for result in results for key in result.written or ()),
            result_files=tuple(key for result in results for key in result.result_files),
            left_out={k: v for result in results for k, v in result.left_out.items()},
            not_reached=(
                *(key for result in results for key in result.not_reached),
                *(key for part in parts[attempted:] for key in part.context["keys"]),
            ),
            next_step=next((result.next_step for result in results if result.next_step), None),
            cancelled=cancelled,
        )

    def _planned_again(self, service: Any, confirmed: _RepairParts, index: int) -> PreviewOutcome:
        """The same part with the folder as it is now: only what was confirmed, and never more
        room than was confirmed for all parts together."""

        before = confirmed.plans[index]
        now = self._preview_part(service, confirmed.groups[index], confirmed.query)
        if now.spec is None:
            raise ValueError(now.message)
        if (now.planned, now.spec.rows) != (before.planned, before.spec and before.spec.rows):
            raise ValueError(words.RELEASE_IDS_OTHER_NOW(n=before.count))
        room, needs = _mapping(confirmed.room), _mapping(now.context.get("raise_limits"))
        if any(int(needs.get(key) or 0) > int(room[key]) for key in ("files", "size")):
            raise ValueError(run_words.RUN_FOLDER_CHANGED())
        return now

    def _apply_part(
        self, service: Any, preview: PreviewOutcome, progress: Progress
    ) -> ApplyOutcome:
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

    _undo_group: tuple[str, list[str]] | None = None

    def undo(self, service: Any, operation_id: str) -> str | ActionOutcome:
        return self.undo_with_progress(service, operation_id, lambda *_: None)

    def undo_with_progress(
        self, service: Any, operation_id: str, progress: Progress
    ) -> str | ActionOutcome:
        if not operation_id.startswith("parts:"):
            return self._undone(_mapping(self._undo_call(service, operation_id)))
        if not self._undo_group or self._undo_group[0] != operation_id:
            raise ValueError(words.TOOL_RUN_NO_UNDO())
        pending = self._undo_group[1]
        total = len(pending)
        count = 0
        lines: list[str] = []
        files: list[str] = []
        while pending:
            try:
                result = _mapping(self._undo_call(service, pending[-1]))
            except Exception as error:
                return ActionOutcome(
                    words.TAGS_UNDO_PARTLY(n=count, why=str(error)),
                    tuple(lines),
                    keep_undo=True,
                    result_files=tuple(files),
                )
            outcome = self._undone(result)
            count += int(result.get("restored_count") or 0)
            message = outcome if isinstance(outcome, str) else outcome.message
            lines.append(message)
            if isinstance(outcome, ActionOutcome):
                lines.extend(outcome.lines)
                files.extend(outcome.result_files)
                if outcome.keep_undo:
                    return ActionOutcome(
                        message, tuple(lines), keep_undo=True, result_files=tuple(files)
                    )
            pending.pop()
            progress(total - len(pending), total, message)
        self._undo_group = None
        return ActionOutcome(
            words.ARTIST_NAMES_UNDONE(n=count), tuple(lines), result_files=tuple(files)
        )

    @staticmethod
    def _undone(result: Mapping[str, Any]) -> str | ActionOutcome:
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
        if playlists := playlists_left_words([result]):
            message += f" {playlists}"
        restored = [
            str(entry.get("path") or f"{entry.get('from')} → {entry.get('to')}")
            if isinstance(entry, Mapping)
            else str(entry)
            for entry in result.get("restored") or []
            if entry
        ]
        # The content-mismatch rename returns its file names as restored_paths.
        paths = tuple(str(path) for path in result.get("restored_paths") or () if path)
        if not restored and not partly and not paths:
            return message
        return ActionOutcome(
            message,
            tuple(f"  restored: {path}" for path in restored or paths),
            keep_undo=partly,
            result_files=paths,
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
