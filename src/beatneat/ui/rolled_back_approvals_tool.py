"""Tools > Tags and names > Approvals put back by a failed Apply (0.8.63): the five-step page's
adapter.

Before 0.8.62, a Bulk Apply that stopped part-way put every file it had written back from its
verified backup, but left each one's approval marked as used, so Review showed the file as
applied and its Approved queue no longer offered it. This page gives those approvals back.

* **Audit** runs ``review.rolled_back_approvals.preview`` (read-only; it reads each file to
  compare it with its bytes from before the write) off the GUI thread. Each file that qualifies
  is a ticked row with what was approved and why it qualifies; a file in doubt is a row that
  cannot be ticked, with its reason; a file no longer in the library is listed apart, with no
  action ("File no longer in the library").
* **Preview** binds the ticked rows (``record_ids``) into one confirmation; **Apply…** confirms
  once and runs ``review.rolled_back_approvals.execute``: the database only, no file is written.
  The files are approved and ready to write again in Review.
* **Undo…** runs ``review.rolled_back_approvals.undo`` with the run's id: each approval is
  marked as used again, exactly as before; a file about which anything changed since stays.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import PureWindowsPath
from typing import Any, Final

from beatneat.automation.rolled_back_approval_operations import NOT_IN_LIBRARY, TOOL_NAME
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_run import (
    ActionOutcome,
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    ToolFilter,
    ToolRow,
)
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

KEY: Final = "rolled_back_approvals"
HELP_TOPIC: Final = "tool-rolled-back-approvals"
STATE_LABELS: Final[dict[str, str]] = {
    "give_back": "Approval can be given back",
    "left_out": "Left out",
    "not_in_library": NOT_IN_LIBRARY,
}


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _entries(value: object) -> list[Mapping[str, Any]]:
    return [item for item in value if isinstance(item, Mapping)] if isinstance(value, list) else []


def _plural(count: int, noun: str) -> str:
    return f"{count:,} {noun if count == 1 else noun + 's'}"


def approved_text(approved: Mapping[str, Any]) -> str:
    """What was approved, in one line: "Title · Artist · Album (date)"."""

    parts = [str(approved.get(name) or "") for name in ("title", "artist", "album")]
    text = " · ".join(part for part in parts if part)
    date = str(approved.get("date") or "")
    return f"{text} ({date})" if date else text


def _state_match(row: ToolRow, value: str) -> bool:
    return not value or _mapping(row.payload).get("state") == value


class RolledBackApprovalsTool:
    """The give-back's part of the five steps (see the module)."""

    key = KEY
    name = TOOL_NAME
    description = (
        "In earlier versions, a Bulk Apply that stopped part-way put every file it had written "
        "back from its verified backup, but left the files' approvals marked as used: Review "
        "showed them as applied and no longer offered them to write. This tool finds those "
        "files from the journal and gives their approvals back, in the database only. No file "
        "is written; Undo marks them as used again."
    )
    help_topic = HELP_TOPIC
    columns = ("File", "Artist", "What was approved", "State")
    why_column = "Why"
    noun = "file"
    cancellable = False
    # No window of its own: the five steps are the whole tool.
    has_full_tool = False
    filters = (
        ToolFilter(
            "state",
            "Show",
            kind="choice",
            tooltip="Show the files of one state",
            choices=(
                ("Every file", ""),
                *((label, key) for key, label in STATE_LABELS.items()),
            ),
            live=True,
            match=_state_match,
        ),
    )
    apply_text = "Give back…"
    undo_text = "Undo…"

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
    ) -> AuditOutcome:
        del is_cancelled  # a few files are read; nothing to stop between

        def report(done: int, total: int, text: str) -> None:
            progress(done, total, text)

        result = _mapping(service.preview_rolled_back_approvals(progress=report))
        items = _entries(result.get("items"))
        left = _entries(result.get("left_out"))
        gone = _entries(result.get("not_in_library"))
        rows = (
            *(self._row(item, "give_back") for item in items),
            *(self._row(item, "left_out") for item in left),
            *(self._row(item, "not_in_library") for item in gone),
        )
        lines = [
            f"{STATE_LABELS['left_out']}: {item.get('path')} · {item.get('reason_text')}"
            for item in left
        ] + [f"{item.get('path')} · {item.get('reason_text')}" for item in gone]
        return AuditOutcome(
            rows=rows,
            headline=(
                f"{_plural(len(items), 'approval')} can be given back"
                if items
                else "No approval put back by a failed Apply needs giving back"
            ),
            read_note=(
                f"{_plural(len(items) + len(left) + len(gone), 'file')} found in the journal · "
                f"{len(left):,} left out · {len(gone):,} no longer in the library"
            ),
            found=len(items),
            total=len(rows),
            read=len(rows),
            lines=tuple(lines),
        )

    def _row(self, item: Mapping[str, Any], state: str) -> ToolRow:
        path = str(item.get("path") or "")
        approved = _mapping(item.get("approved"))
        tooltip = path + "\nApproved: " + approved_text(approved)
        return ToolRow(
            key=f"{item.get('record_id')}:{state}",
            cells=(
                str(item.get("title") or PureWindowsPath(path).name),
                str(item.get("artist") or ""),
                approved_text(approved),
                STATE_LABELS[state],
            ),
            why=str(item.get("reason_text") or ""),
            selectable=state == "give_back",
            tooltip=tooltip,
            payload={**dict(item), "state": state},
        )

    def preview(
        self, service: Any, rows: Sequence[ToolRow], query: Mapping[str, Any] | None = None
    ) -> PreviewOutcome:
        del query
        ids = [
            int(_mapping(row.payload)["record_id"])
            for row in rows
            if _mapping(row.payload).get("state") == "give_back"
        ]
        if not ids:
            return PreviewOutcome(None, 0, "Nothing to give back: tick the files to give back.")
        preview = _mapping(service.preview_rolled_back_approvals(record_ids=ids))
        items = _entries(preview.get("items"))
        if not items or not preview.get("confirmation_id"):
            left = _entries(preview.get("left_out")) + _entries(preview.get("not_in_library"))
            reason = str(left[0].get("reason_text")) if left else "nothing qualifies now"
            return PreviewOutcome(None, 0, f"Nothing to give back · {reason}")
        count = len(items)
        spec = WriteConfirmationSpec(
            title=f"Give back {_plural(count, 'approval')}",
            summary=(
                f"Each of {_plural(count, 'file')} gets back the approval a failed Apply marked "
                "as used, and is approved and ready to write in Review again. Only the "
                "database changes: no file is written, and Undo marks them as used again."
            ),
            rows=tuple(
                ChangeRow(
                    str(item.get("title") or PureWindowsPath(str(item.get("path"))).name),
                    "Approval",
                    "Marked as used",
                    "Approved, ready to write: " + approved_text(_mapping(item.get("approved"))),
                    str(item.get("path") or ""),
                )
                for item in items
            ),
            steps=(
                "Read each file again and check it still holds its bytes from before the write, "
                "and that nothing newer was decided about it.",
                "Select its approved proposal again and give the file its approved state.",
                "Record what each file's record held in the journal, so Undo can put it back.",
            ),
            unchanged=("every file", "tags", "the approvals' values", "other files"),
            confirm_label=f"Give back {_plural(count, 'approval')}",
        )
        return PreviewOutcome(
            spec,
            count,
            f"Preview ready: {_plural(count, 'approval')} would be given back. Give back… asks "
            "once; no file is written.",
            context={"confirmation_id": str(preview["confirmation_id"]), "record_ids": ids},
        )

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        context = _mapping(preview.context)
        result = _mapping(
            service.execute_rolled_back_approvals(
                confirmation_id=str(context["confirmation_id"]),
                record_ids=list(context.get("record_ids") or ()),
                progress=progress,
            )
        )
        restored = _entries(result.get("restored"))
        left = _entries(result.get("left_out"))
        return ApplyOutcome(
            message=str(result.get("message") or "")
            + (f" · {len(left):,} left out" if left else ""),
            # Also when the journal could not tell whether an approval was given back.
            undo_operation_id=(
                (str(result.get("run_id") or "") or None) if result.get("undo") else None
            ),
            count=len(restored),
            problems=tuple(f"{item.get('path')}: {item.get('reason_text')}" for item in left),
            lines=tuple(f"Approved again: {item.get('path')}" for item in restored),
        )

    def undo(self, service: Any, operation_id: str) -> str | ActionOutcome:
        result = _mapping(service.undo_rolled_back_approvals(operation_id))
        undone = int(result.get("undone_count") or 0)
        left = _entries(result.get("results"))
        lines = tuple(
            f"{item.get('path')}: {item.get('message')}"
            for item in left
            if item.get("state") == "left"
        )
        return ActionOutcome(
            message=f"Undone: {_plural(undone, 'approval')} marked as used again"
            + (f" · {len(lines):,} left as they are" if lines else ""),
            lines=lines,
            reaudit=True,
        )

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        count = max(1, outcome.count)
        return WriteConfirmationSpec(
            title=f"Undo {_plural(count, 'approval')}",
            summary=(
                f"The {_plural(count, 'approval')} given back are marked as used again, and each "
                "file's record gets back exactly what it held before. No file is written."
            ),
            rows=(),
            steps=(
                "Check each file, its record and its decisions are still as the give-back left "
                "them; one that changed stays as it is.",
                "Put back what the journal kept for each record.",
            ),
            confirm_label=f"Undo {_plural(count, 'approval')}",
            unchanged=("every file", "tags"),
        )

    def choose(self, service: Any, row: ToolRow, value: str) -> str:
        del service, row, value
        return ""


__all__ = ["HELP_TOPIC", "KEY", "STATE_LABELS", "RolledBackApprovalsTool", "approved_text"]
