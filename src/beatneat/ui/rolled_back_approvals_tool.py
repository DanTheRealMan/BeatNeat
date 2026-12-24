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
from beatneat.messages import load_catalog
from beatneat.ui import review_messages as words
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_run import (
    ActionOutcome,
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    RowText,
    ToolFilter,
    ToolRow,
)
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

KEY: Final = "rolled_back_approvals"
HELP_TOPIC: Final = "tool-rolled-back-approvals"
STATE_LABELS: Final[dict[str, str]] = {
    "give_back": words.TOOL_META_GIVE_BACK.text,
    "left_out": words.TOOL_META_LEFT_OUT.text,
    "not_in_library": NOT_IN_LIBRARY,
}


_STATES: Final = {
    "give_back": words.TOOL_META_GIVE_BACK,
    "left_out": words.TOOL_META_LEFT_OUT,
    "not_in_library": words.TOOL_META_NOT_IN_LIBRARY,
}
_REASONS: Final = {
    message.text: message
    for message in (
        words.TOOL_META_REASON_NEWER_DECISION,
        words.TOOL_META_REASON_UNDONE_ON_REQUEST,
        words.TOOL_META_REASON_BATCH_UNFINISHED,
        words.TOOL_META_REASON_KEPT_BY_CHECKPOINT,
        words.TOOL_META_REASON_WRITTEN_SINCE,
        words.TOOL_META_REASON_RESEARCHED_SINCE,
        words.TOOL_META_REASON_FINGERPRINTED_SINCE,
        words.TOOL_META_REASON_CANDIDATE_GONE,
        words.TOOL_META_REASON_RESEARCH_GONE,
        words.TOOL_META_REASON_EVIDENCE_MISSING,
        words.TOOL_META_REASON_REPAIR_UNPROVED,
        words.TOOL_META_REASON_FINGERPRINT_UNRESTORABLE,
        words.TOOL_META_REASON_NOT_READABLE,
        words.TOOL_META_REASON_FILE_CHANGED,
        words.TOOL_META_REASON_FILE_CHANGED_SINCE_PREVIEW,
        words.TOOL_META_REASON_CHANGED_SINCE_PREVIEW,
        words.TOOL_META_REASON_MOVED,
        words.TOOL_META_REASON_GONE,
        words.TOOL_META_REASON_MISSING,
        words.TOOL_META_REASON_RECORD_GONE,
    )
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


def _reason(original: str) -> str:
    """Keep journal evidence, including any extra service detail, verbatim."""
    known = _REASONS.get(original)
    return known() if known else original


def _row_text(row: ToolRow) -> RowText:
    item = _mapping(row.payload)
    cells = (*row.cells[:3], _STATES[item["state"]]())
    tip = str(item.get("path") or "") + "\n" + words.TOOL_META_APPROVED_TIP(value=row.cells[2])
    return cells, _reason(row.why), tip


def _give_status(original: str, count: int) -> str:
    """Translate only the exact service summary for this count."""
    if original == load_catalog("en").render(words.TOOL_META_GIVE_DONE, n=count):
        return words.TOOL_META_GIVE_DONE(n=count)
    for message in (words.TOOL_META_GIVE_UNCERTAIN, words.TOOL_META_GIVE_FAILED):
        if original == message.text:
            return message()
    return original


class RolledBackApprovalsTool:
    """The give-back's part of the five steps (see the module)."""

    key = KEY
    apply_kind = "change"
    apply_progress = "Putting back approvals…"
    undo_progress = "Marking the approvals as used again…"
    name = TOOL_NAME
    description = words.TOOL_META_GIVE_INTRO.text
    help_topic = HELP_TOPIC
    columns = (
        words.TOOL_ADAPTER_FILE.text,
        words.FIELD_ARTIST.text,
        words.TOOL_META_APPROVED_VALUE.text,
        words.ACTIVITY_COLUMN_STATE.text,
    )
    why_column = words.TOOL_ADAPTER_WHY.text
    noun = "file"
    cancellable = False
    # No window of its own: the five steps are the whole tool.
    has_full_tool = False
    filters = (
        ToolFilter(
            "state",
            words.LIBRARY_SHOW.text,
            kind="choice",
            tooltip=words.TOOL_META_STATE_TIP.text,
            choices=(
                (words.TOOL_META_EVERY_FILE.text, ""),
                *((label, key) for key, label in STATE_LABELS.items()),
            ),
            live=True,
            match=_state_match,
        ),
    )
    apply_text = words.TOOL_META_GIVE_BUTTON.text
    undo_text = words.TOOL_RUN_UNDO_BUTTON.text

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
            display_summary=lambda: (
                words.TOOL_META_GIVE_HEAD(n=len(items)) if items else words.TOOL_META_GIVE_EMPTY(),
                words.TOOL_META_GIVE_READ(n=len(rows), left=len(left), gone=len(gone)),
            ),
        )

    def _row(self, item: Mapping[str, Any], state: str) -> ToolRow:
        path = str(item.get("path") or "")
        approved = _mapping(item.get("approved"))
        tooltip = path + "\nApproved: " + approved_text(approved)
        return ToolRow(
            key=f"{item.get('record_id')}:{state}",
            cells=(
                # 0.9.8: the File column names the file (it showed the title).
                PureWindowsPath(path).name or str(item.get("title") or ""),
                str(item.get("artist") or ""),
                approved_text(approved),
                STATE_LABELS[state],
            ),
            why=str(item.get("reason_text") or ""),
            selectable=state == "give_back",
            tooltip=tooltip,
            display_text=_row_text,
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
            return PreviewOutcome(None, 0, words.TOOL_META_GIVE_TICK())
        preview = _mapping(service.preview_rolled_back_approvals(record_ids=ids))
        items = _entries(preview.get("items"))
        if not items or not preview.get("confirmation_id"):
            left = _entries(preview.get("left_out")) + _entries(preview.get("not_in_library"))
            reason = (
                _reason(str(left[0].get("reason_text"))) if left else words.TOOL_META_GIVE_NONE()
            )
            return PreviewOutcome(None, 0, words.TOOL_META_GIVE_REASON(reason=reason))
        count = len(items)
        spec = WriteConfirmationSpec(
            kind="change",
            eyebrow=words.EFFECT_BEATNEAT(),
            title=words.TOOL_META_GIVE_TITLE(n=count),
            summary=words.TOOL_META_GIVE_SUMMARY(n=count),
            rows=tuple(
                ChangeRow(
                    str(item.get("title") or PureWindowsPath(str(item.get("path"))).name),
                    words.TOOL_META_APPROVAL(),
                    words.TOOL_META_USED(),
                    words.TOOL_META_READY(value=approved_text(_mapping(item.get("approved")))),
                    str(item.get("path") or ""),
                )
                for item in items
            ),
            steps=(
                words.TOOL_META_GIVE_CHECK(),
                words.TOOL_META_GIVE_SELECT(),
                words.TOOL_META_GIVE_RECORD(),
            ),
            unchanged=(
                words.TOOL_META_UNCHANGED_ALL(),
                words.TOOL_ADAPTER_TAGS(),
                words.TOOL_META_UNCHANGED_VALUES(),
                words.ACTIVITY_TRIM_OTHERS(),
            ),
            confirm_label=words.TOOL_META_GIVE_TITLE(n=count),
        )
        return PreviewOutcome(
            spec,
            count,
            words.TOOL_META_GIVE_PREVIEW(n=count),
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
            message=_give_status(str(result.get("message") or ""), len(restored))
            + (" · " + words.TOOL_META_GIVE_LEFT(n=len(left)) if left else ""),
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
            kind="change",
            eyebrow=words.EFFECT_BEATNEAT(),
            title=words.TOOL_META_GIVE_UNDO(n=count),
            summary=words.TOOL_META_GIVE_REVERSE(n=count),
            rows=(),
            steps=(
                words.TOOL_META_GIVE_UNDO_CHECK(),
                words.TOOL_META_GIVE_UNDO_PUT(),
            ),
            confirm_label=words.TOOL_META_GIVE_UNDO(n=count),
            unchanged=(words.TOOL_META_UNCHANGED_ALL(), words.TOOL_ADAPTER_TAGS()),
        )

    def choose(self, service: Any, row: ToolRow, value: str) -> str:
        del service, row, value
        return ""


__all__ = ["HELP_TOPIC", "KEY", "STATE_LABELS", "RolledBackApprovalsTool", "approved_text"]
