"""Tools > Tags and names > Give back lost approvals (0.8.63; until 0.9.8: Approvals put back by a
failed Apply), on the redesigned tool page since 0.9.9.

Before 0.8.62, a Bulk Apply that stopped part-way put every file it had written back from its
verified backup, but left each one's approval marked as used, so Review showed the file as
applied and its Approved queue no longer offered it. This page gives those approvals back.

* **Check** runs ``review.rolled_back_approvals.preview`` (read-only; it reads each file to
  compare it with its bytes from before the write) off the GUI thread. Each file that qualifies
  is a ticked row with what was approved and what happened; a file in doubt is left out with its
  reason; a file no longer in the Library is listed apart, with no action.
* **Give back n approvals…** binds the ticked rows (``record_ids``) into one confirmation, asks
  once and runs ``review.rolled_back_approvals.execute``: BeatNeat's records only, no file is
  written. The files are approved and ready to write again in Review.
* **Undo…** runs ``review.rolled_back_approvals.undo`` with the run's id: each approval is
  marked as used again, exactly as before; a file about which anything changed since stays.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime
from pathlib import PureWindowsPath
from typing import Any, Final

from beatneat.messages import Message
from beatneat.ui import review_messages as words
from beatneat.ui.program_undo import approvals_answer, approvals_question
from beatneat.ui.selection_tools import FileSelection
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_adapters_tags import plain
from beatneat.ui.tool_left_open import MISSING, UNREACHABLE, UNREADABLE
from beatneat.ui.tool_model import (
    ActionOutcome,
    ApplyOutcome,
    AuditOutcome,
    Change,
    NextStep,
    PreviewOutcome,
    ToolFilter,
    ToolRow,
    Why,
    review_place,
)
from beatneat.ui.whole_check_tool import NOT_AT_SCAN, REASON_WORDS
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

KEY: Final = "rolled_back_approvals"
HELP_TOPIC: Final = "tool-rolled-back-approvals"
_BACK: Final = "give_back"
# So many files at a time are looked at again after a give-back (the operation takes 5,000).
_AT_ONCE: Final = 1_000
_CHIPS: Final[tuple[tuple[str, Message], ...]] = (
    (_BACK, words.LOST_APPROVALS_BACK),
    ("left_out", words.TOOL_META_LEFT_OUT),
    ("not_in_library", words.LOST_APPROVALS_GONE),
)
# The values of an approval that the file's own record holds too: now, and as approved.
_VALUES: Final[Mapping[str, Message]] = {
    "title": words.FIELD_TITLE,
    "artist": words.FIELD_ARTIST,
    "album": words.FIELD_ALBUM,
}
# Why a file is left out, in a word or two; the detail pane has the whole reason.
_LEFT: Final[Mapping[str, Message]] = {
    **dict.fromkeys(
        (
            "newer_decision",
            "written_since",
            "researched_since",
            "fingerprinted_since",
            "changed_since_preview",
        ),
        words.LOST_APPROVALS_LEFT_NEWER,
    ),
    **dict.fromkeys(
        ("file_changed", "file_changed_since_preview", "moved"), words.LOST_APPROVALS_LEFT_CHANGED
    ),
    "undone_on_request": words.LOST_APPROVALS_LEFT_UNDONE,
    "kept_by_checkpoint": words.LOST_APPROVALS_LEFT_KEPT,
    "batch_unfinished": words.LOST_APPROVALS_LEFT_UNFINISHED,
    "not_readable": words.RELEASE_IDS_UNREADABLE,
    "drive_away": words.RELEASE_IDS_UNREADABLE,
    "not_at_scan": words.TAGS_LEFT_NOT_AT_SCAN,
}
# The approvals that wait for a file nobody could look at (``outcome``): why, as the page words it.
_NOT_CHECKED: Final[Mapping[str, str]] = {
    "drive_away": UNREACHABLE,
    "not_readable": UNREADABLE,
    "missing": MISSING,
    "not_at_scan": NOT_AT_SCAN,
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
        words.LOST_APPROVALS_REASON_AWAY,
        words.LOST_APPROVALS_REASON_NOT_AT_SCAN,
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


def _values_text(item: Mapping[str, Any]) -> str:
    """The approved values that differ from the file's record: "Paper Moons (2004)". The pane
    names each one."""

    approved = _mapping(item.get("approved"))
    day = str(approved.get("date") or "")
    parts = []
    for name in _VALUES:
        value = str(approved.get(name) or "")
        if value and value != str(item.get(name) or ""):
            dated = f"{value} ({day})" if name == "album" and day else value
            parts.append(dated)
    return " · ".join(parts) or approved_text(approved)


def _in_chip(row: ToolRow, value: str) -> bool:
    return _state(row) == value


def _state(row: ToolRow) -> str:
    return str(_mapping(row.payload).get("state") or "")


def _day(value: object) -> date | None:
    """A recorded moment's day, in local time."""

    if not value:
        return None
    moment = datetime.fromisoformat(str(value))
    aware = moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
    return aware.astimezone().date()


def _reason(original: str) -> str:
    """Keep journal evidence, including any extra service detail, verbatim."""
    known = _REASONS.get(original)
    return known() if known else original


def _happened(item: Mapping[str, Any]) -> str:
    """What the failed Apply did with the file, for its row."""

    put_back = _mapping(item.get("put_back"))
    if put_back.get("kind") == "recovered":
        return words.LOST_APPROVALS_INTERRUPTED()
    position, count = put_back.get("member_position"), put_back.get("member_count")
    if position and count:
        return words.LOST_APPROVALS_PLACE(position=int(position), count=int(count))
    return words.LOST_APPROVALS_PUT_BACK()


def _story(item: Mapping[str, Any]) -> str:
    """The same as sentences: when it was approved, what the Apply did, what stayed behind."""

    put_back = _mapping(item.get("put_back"))
    said = []
    if (decided := _day(item.get("decided_at"))) is not None:
        said.append(words.LOST_APPROVALS_YOU(date=decided))
    if (day := _day(put_back.get("put_back_at"))) is not None:
        position, count, failed = (
            put_back.get(name) for name in ("member_position", "member_count", "failed_position")
        )
        if put_back.get("kind") == "recovered":
            said.append(words.LOST_APPROVALS_STORY_INTERRUPTED(date=day))
        elif position and count and failed:
            said.append(
                words.LOST_APPROVALS_STORY_PLACE(
                    date=day, count=int(count), position=int(position), failed=int(failed)
                )
            )
        else:
            said.append(words.LOST_APPROVALS_STORY(date=day))
    return " ".join((*said, words.LOST_APPROVALS_USED()))


def _read_note(items: Sequence[Mapping[str, Any]], total: int) -> str:
    """Which Apply the approvals are from when it is one, else how many files were found."""

    from_one = {
        (_day(put_back.get("put_back_at")), put_back.get("failed_position"))
        for item in items
        if (put_back := _mapping(item.get("put_back"))) is not None
    }
    batches = {_mapping(item.get("put_back")).get("batch_operation_id") for item in items}
    if len(batches) == len(from_one) == 1:
        [(day, failed)] = from_one
        if day is not None and failed:
            return words.LOST_APPROVALS_FROM_ONE(date=day, position=int(failed))
    return words.LOST_APPROVALS_READ(n=total)


def _give_status(original: str) -> str:
    """The service's own sentence when nothing, or nothing certain, was given back."""
    for message in (words.TOOL_META_GIVE_UNCERTAIN, words.TOOL_META_GIVE_FAILED):
        if original == message.text:
            return message()
    return original


class RolledBackApprovalsTool(FileSelection):
    """The give-back's part of the five steps (see the module)."""

    key = KEY
    apply_kind = "change"
    apply_progress = "Putting back approvals…"
    undo_progress = "Marking the approvals as used again…"
    name = words.LOST_APPROVALS_NAME.text
    page_style = "scope"
    takes_query = True
    touches = ("records", "can_undo")
    subtitle = words.LOST_APPROVALS_SUBTITLE.text
    description = words.LOST_APPROVALS_START.text
    start_text = words.LOST_APPROVALS_START.text
    help_topic = HELP_TOPIC
    columns = (
        words.LOST_APPROVALS_TRACK.text,
        words.LOST_APPROVALS_APPROVED.text,
        words.LOST_APPROVALS_HAPPENED.text,
    )
    change_column = words.LOST_APPROVALS_HAPPENED.text
    # What was approved (an album and its year) needs as much room as the track.
    column_widths = (200, 200, 170)
    why_column = ""  # the detail pane says why
    noun = "file"
    cancellable = False
    has_full_tool = False
    reason_words = REASON_WORDS
    filters = (
        ToolFilter(
            "show",
            words.RELEASE_IDS_SHOW.text,
            kind="chips",
            choices=tuple((label.text, value) for value, label in _CHIPS),
            match=_in_chip,
        ),
    )

    def scope_text(self, query: Mapping[str, Any]) -> str:
        if paths := self.named_files(query):
            return words.LIBRARY_SCOPE_NAMED(count=len(paths))
        return words.LOST_APPROVALS_SCOPE()

    def apply_label(self, count: int) -> str:
        return words.LOST_APPROVALS_APPLY(n=count)

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        del is_cancelled  # a few files are read; nothing to stop between

        def report(done: int, total: int, text: str) -> None:
            progress(done, total, text)

        options: dict[str, Any] = {}
        if paths := self.named_files(query):
            from beatneat.db.repositories import InventoryRepository

            with service.session_factory() as session:
                records = InventoryRepository(session).get_by_paths(paths)
            ids = [record.id for record in records if record is not None]
            if len(ids) != len(paths):
                raise ValueError(words.LIBRARY_MENU_UNAVAILABLE())
            options["record_ids"] = ids
        result = _mapping(service.preview_rolled_back_approvals(progress=report, **options))
        items = _entries(result.get("items"))
        left = _entries(result.get("left_out"))
        gone = _entries(result.get("not_in_library"))
        rows = self._rows(result)
        unread = Counter(
            _NOT_CHECKED.get(str(item.get("reason")), UNREADABLE)
            for item in (*left, *gone)
            if item.get("outcome") == "not_checked"
        )
        return AuditOutcome(
            rows=rows,
            # The saved record of the last check stays in English.
            headline=(
                f"{_plural(len(items), 'approval')} can be given back"
                if items
                else "No approval needs giving back"
            ),
            read_note=_read_note(items, len(rows)),
            found=len(items),
            total=len(rows),
            read=len(rows),
            counts={_BACK: len(items), "left_out": len(left), "not_in_library": len(gone)},
            unread_reasons=dict(unread),
            # Lost, and nothing here can give them back.
            unsolved=sum(row.unsolved for row in rows),
        )

    def recheck(
        self,
        service: Any,
        keys: Sequence[str],
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        query: Mapping[str, Any] | None = None,
    ) -> tuple[ToolRow, ...]:
        """The files of the last give-back or Undo as they are now; only these are read."""

        del query
        rows: list[ToolRow] = []
        records = sorted({int(key.partition(":")[0]) for key in keys})
        for start in range(0, len(records), _AT_ONCE):
            if is_cancelled():
                break
            ids = records[start : start + _AT_ONCE]
            result = _mapping(
                service.preview_rolled_back_approvals(record_ids=ids, progress=progress)
            )
            rows.extend(self._rows(result))
        return tuple(rows)

    def _rows(self, result: Mapping[str, Any]) -> tuple[ToolRow, ...]:
        return tuple(
            self._row(item, state)
            for name, state in (
                ("items", _BACK),
                ("left_out", "left_out"),
                ("not_in_library", "not_in_library"),
            )
            for item in _entries(result.get(name))
        )

    def found_in(self, rows: Sequence[ToolRow]) -> int:
        return sum(_in_chip(row, _BACK) for row in rows)

    def found_text(self, found: int) -> str:
        return words.LOST_APPROVALS_FOUND(n=found) if found else words.LOST_APPROVALS_NONE()

    def _row(self, item: Mapping[str, Any], state: str) -> ToolRow:
        path = str(item.get("path") or "")
        track = [str(item.get(name) or "") for name in ("title", "artist")]
        left_out = ""
        if state == "not_in_library":
            left_out = words.LOST_APPROVALS_GONE()
        elif state == "left_out":
            left_out = _LEFT.get(str(item.get("reason")), words.LOST_APPROVALS_LEFT_UNPROVED)()
        return ToolRow(
            # A file can have several approvals: each has its row, whatever became of it.
            key=f"{item.get('record_id')}:{item.get('decision_id')}",
            cells=(
                " · ".join(part for part in track if part) or PureWindowsPath(path).name,
                _values_text(item),
                _happened(item),
            ),
            why="",
            selectable=state == _BACK,
            tooltip=path,
            payload={**dict(item), "state": state},
            left_out=left_out,
            unread=item.get("outcome") == "not_checked",
            unsolved=item.get("outcome") == "cannot",
        )

    def why(self, row: ToolRow) -> Why:
        item = _mapping(row.payload)
        approved = _mapping(item.get("approved"))
        back = _state(row) == _BACK
        changes = tuple(
            (label(), Change(now, value))
            for name, label in _VALUES.items()
            if (value := str(approved.get(name) or "")) != (now := str(item.get(name) or ""))
            and value
        )
        facts = tuple(
            (label(), str(approved[name]))
            for name, label in (("date", words.FIELD_DATE), ("genre", words.FIELD_GENRE))
            if approved.get(name)
        )
        return Why(
            title=str(item.get("title") or "") or PureWindowsPath(str(item.get("path"))).name,
            path=str(item.get("path") or ""),
            text=_story(item) if back else _reason(str(item.get("reason_text") or "")),
            changes=changes,
            facts=facts,
            note=words.LOST_APPROVALS_PROOF() if back else "",
        )

    def preview(
        self, service: Any, rows: Sequence[ToolRow], query: Mapping[str, Any] | None = None
    ) -> PreviewOutcome:
        del query
        rows = [row for row in rows if _state(row) == _BACK]
        ids = [int(_mapping(row.payload)["record_id"]) for row in rows]
        if not ids:
            return PreviewOutcome(None, 0, words.TOOL_META_GIVE_TICK())
        preview = _mapping(service.preview_rolled_back_approvals(record_ids=ids))
        # Never another approval than the list showed: a file that would get one is left out.
        other = self._other_approvals(rows, preview)
        if other:
            ids = [record_id for record_id in ids if record_id not in other]
            preview = _mapping(service.preview_rolled_back_approvals(record_ids=ids)) if ids else {}
            if not ids or self._other_approvals(rows, preview):
                return PreviewOutcome(None, 0, words.LOST_APPROVALS_OTHER_NOW(n=len(other)))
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
            summary=words.LOST_APPROVALS_CONFIRM(),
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
            problems=(words.LOST_APPROVALS_OTHER_NOW(n=len(other)),) if other else (),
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
            context={
                "confirmation_id": str(preview["confirmation_id"]),
                "record_ids": ids,
                "keys": {str(_mapping(row.payload)["record_id"]): row.key for row in rows},
                "left_out": [
                    *_entries(preview.get("left_out")),
                    *_entries(preview.get("not_in_library")),
                ],
            },
        )

    @staticmethod
    def _other_approvals(rows: Sequence[ToolRow], preview: Mapping[str, Any]) -> set[int]:
        shown = {
            _mapping(row.payload).get("record_id"): plain(_mapping(row.payload).get("approved"))
            for row in rows
        }
        return {
            int(item["record_id"])
            for item in _entries(preview.get("items"))
            if item.get("record_id") in shown
            and plain(item.get("approved")) != shown[item["record_id"]]
        }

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
        keys = _mapping(context.get("keys"))
        done = (
            words.LOST_APPROVALS_DONE(n=len(restored))
            if restored
            else _give_status(str(result.get("message") or ""))
        )
        return ApplyOutcome(
            message=done + (" · " + words.TOOL_META_GIVE_LEFT(n=len(left)) if left else ""),
            # Also when the journal could not tell whether an approval was given back.
            undo_operation_id=(
                (str(result.get("run_id") or "") or None) if result.get("undo") else None
            ),
            count=len(restored),
            written=tuple(
                key for item in restored if (key := keys.get(str(item.get("record_id"))))
            ),
            left_out={
                str(key): _reason(str(item.get("reason_text") or ""))
                for item in (*_entries(context.get("left_out")), *left)
                if (key := keys.get(str(item.get("record_id"))))
            },
            next_step=NextStep(
                words.LOST_APPROVALS_OPEN(),
                place=review_place("approved", paths=tuple(str(item["path"]) for item in restored)),
            )
            if restored
            else None,
            problems=tuple(f"{item.get('path')}: {item.get('reason_text')}" for item in left),
            lines=tuple(f"Approved again: {item.get('path')}" for item in restored),
        )

    def undo(self, service: Any, operation_id: str) -> str | ActionOutcome:
        message, left = approvals_answer(_mapping(service.undo_rolled_back_approvals(operation_id)))
        return ActionOutcome(message, left)

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        return approvals_question(max(1, outcome.count))

    def choose(self, service: Any, row: ToolRow, value: str) -> str:
        del service, row, value
        return ""


__all__ = ["HELP_TOPIC", "KEY", "RolledBackApprovalsTool", "approved_text"]
