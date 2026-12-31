"""What Release IDs, Credits and Copied comments share (0.9.9): one check of every file BeatNeat
wrote, and a repair of the ticked ones.

* **Check** (``_check``) calls the tool's audit once for the whole scope. A check that was paused
  goes on where it stopped only in the same list of files: another folder, or files that came or
  went, make it start over, and what it finds then replaces the list.
* **After Apply and Undo** (``recheck``) only the files of that write are read again.
* **What a check leaves open** is counted by reason and listed (``not_checked``): files the last
  scan could not reach or could not read, files that can't be read now or changed since that scan,
  and what a tool can't tell or can't repair. With any of them no heading says that all is right.
* **A file that is gone** (deleted or moved, ``db/left_out_files.py``) is only named, in the small
  line under the heading: nobody can check it, and nobody has to.
* **Without Undo** (**Backup strategy** set to *Database history only*) no file starts ticked, the
  header, the line under the heading and the confirmation say so, and the person has to agree
  there.
* **The result** (``_applied``) names every file that was not written, and why. A write that
  changed nothing says "Nothing was written", but never while a file could not be put back.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Final

from beatneat.application.write_history_progress import watching_history
from beatneat.db.left_out_files import GONE, SCAN_FAILED, UNREACHABLE, left_out_files
from beatneat.messages import Message
from beatneat.ui import review_messages as words
from beatneat.ui.gui_thread_priority import long_lived_build
from beatneat.ui.messages_pages import LIBRARY_SCOPE_NAMED
from beatneat.ui.named_files import (
    MOST_LISTED,
    all_listed,
    files_text,
    folder_answers,
    folder_is_gone,
    why_answer,
)
from beatneat.ui.selection_tools import FileSelection
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_adapters_tags import RepairTool, undo_offered
from beatneat.ui.tool_common import entries, mapping, plural
from beatneat.ui.tool_left_open import SCAN, UNREADABLE, files_left_out
from beatneat.ui.tool_model import ApplyOutcome, AuditOutcome, ToolRow, Why
from beatneat.ui.tool_server_service import undo_with_backups
from beatneat.ui.write_results import files_in_doubt, write_problems

# Of each kind of file a repair does not change, a check lists the first ones and counts all.
# So many files at a time are read again after a write: then none of them goes unlisted.
_LISTED: Final = 1_000
# Reasons of these tools for what a check leaves open (the others are in ``tool_left_open``).
NOT_AT_SCAN: Final = "not_at_scan"
NO_PROOF: Final = "no_proof"
UNEXPLAINED: Final = "unexplained"
# The status of a file the last scan left out, which no audit gives.
_LEFT_OUT: Final = "left_out"
_BADGES: Final[Mapping[str, Message]] = {
    "changed_since_write": words.RELEASE_IDS_CHANGED,
    "changed_since_scan": words.RELEASE_IDS_CHANGED_NOW,
    "unreadable": words.RELEASE_IDS_UNREADABLE,
    UNREACHABLE: words.TAGS_LEFT_NOT_AT_SCAN,
    SCAN_FAILED: words.TAGS_LEFT_SCAN_FAILED,
}
_WHY_LEFT_OUT: Final[Mapping[str, Message]] = {
    UNREACHABLE: words.TAGS_WHY_NOT_AT_SCAN,
    SCAN_FAILED: words.TAGS_WHY_SCAN_FAILED,
}
# The words for the reasons these tools have of their own.
REASON_WORDS: Final[Mapping[str, Message]] = {
    NOT_AT_SCAN: words.TAGS_NOT_AT_SCAN,
    NO_PROOF: words.TAGS_NO_PROOF,
    UNEXPLAINED: words.TAGS_UNEXPLAINED,
}


def left_out_items(files: object) -> list[dict[str, Any]]:
    """The files the last scan left out (``db/left_out_files.py``), as items of a check: they are
    read by no audit, and their status says so."""

    return [
        {"path": file.get("path"), "status": "unreadable", _LEFT_OUT: str(file.get("reason"))}
        for file in entries(files)
    ]


def scan_reasons(by_reason: object) -> dict[str, int]:
    """How many files the last scan left out, by the reasons a page has words for."""

    counts = mapping(by_reason)
    return {
        NOT_AT_SCAN: int(counts.get(UNREACHABLE) or 0),
        SCAN: int(counts.get(SCAN_FAILED) or 0),
    }


def with_gone(said: str, left_out: object) -> str:
    """``said``, the small line under a heading, and how many files are no longer there (0.9.9)."""

    gone = int(mapping(left_out).get(GONE) or 0)
    return " ".join(part for part in (said, words.TAGS_GONE(n=gone) if gone else "") if part)


def away_text(answer: object) -> str:
    """The files that no check of saved facts compares, in sentences (0.9.10): those that the last
    scan could not reach, and quietly those that are no longer there. ``answer`` has the numbers
    of ``LeftOutFiles.document``."""

    away, gone = (
        int(mapping(answer).get(name) or 0) for name in ("out_of_reach_count", "gone_count")
    )
    return files_left_out(away, gone, named=words.TAGS_NOT_AT_SCAN)


def library_coverage(service: Any) -> str:
    """The same before a check of the whole Library. It only reads the inventory."""

    with service.session_factory() as session:
        return away_text(left_out_files(session).document())


def left_out_badge(item: Mapping[str, Any]) -> str:
    """Why a file is not part of the change, in a word or two; "" when the item does not say."""

    badge = _BADGES.get(str(item.get(_LEFT_OUT) or item.get("status")))
    return badge() if badge else ""


def why_left_out(item: Mapping[str, Any]) -> str:
    """Why the last scan left a file out; "" when it did not."""

    why = _WHY_LEFT_OUT.get(str(item.get(_LEFT_OUT) or ""))
    return why() if why else ""


def named_reasons(reasons: Mapping[str, int]) -> dict[str, int]:
    """The reasons with a number."""

    return {reason: count for reason, count in reasons.items() if count > 0}


def open_heading(found: str, checked: int, rest: str) -> str:
    """The heading of a check that leaves files open: what was found ("" for nothing), and the
    rest. Nothing is called right that was not checked."""

    if found:
        return f"{found} · {rest}"
    return words.TAGS_CHECKED_REST(n=checked, rest=rest) if checked else rest


def folder_of(query: Mapping[str, Any] | None) -> str:
    """The folder of the Scope part; "" is everything BeatNeat wrote."""

    return str(mapping(query).get("folder") or "").strip()


class _HistoryStopped(Exception):
    """The check stopped before it knew which files to compare."""


class WholeCheckTool(FileSelection, RepairTool):
    """A repair whose check reads every written file of its scope (see the module)."""

    page_style = "scope"
    touches = ("files", "undo")
    read_undo = staticmethod(undo_with_backups)
    why_column = ""  # the detail pane says why
    cancellable = True
    resumable = True
    progress_unit = "files"
    has_full_tool = False
    takes_query = True
    reason_words = REASON_WORDS
    # The check asks for every status, so a file that does not come back was not read.
    recheck_names_all = True
    change_column = ""
    # What the list says of a file in a chosen folder that the check has no answer for; None: it
    # is right.
    unlisted: Message | None = words.TAGS_NOT_WRITTEN

    def __init__(self) -> None:
        # Which list of files a paused check stopped in, and whether what the last check found
        # replaces the listed results although it was to go on.
        self._stopped_in: str | None = None
        self.continue_replaces = False
        # The files of the scope, and those of them that the whole check read so far: one that goes
        # on after a stop counts on.
        self._scope_files = self._read_files = 0
        # What the last scan left out of the scope, counted by the first part of a check.
        self._missed: Mapping[str, Any] = {}

    def scope_text(self, query: Mapping[str, Any]) -> str:
        if paths := self.named_files(query):
            return LIBRARY_SCOPE_NAMED(count=len(paths))
        return folder_of(query) or words.RELEASE_IDS_LOOK_IN_HINT()

    def _read(self, service: Any) -> Callable[..., Any]:
        """The service's audit."""

        raise NotImplementedError

    def _ask(
        self, service: Any, progress: Progress, is_cancelled: Callable[[], bool], **scope: Any
    ) -> Mapping[str, Any]:
        def report(done: int, total: int | None, _said: str) -> None:
            progress(done, total or 0, "")  # the running line names the tool and its files

        with long_lived_build():
            return mapping(
                self._read(service)(
                    statuses=list(self.statuses),
                    limit=_LISTED,
                    progress=report,
                    is_cancelled=is_cancelled,
                    whole=True,
                    **scope,
                )
            )

    def _check(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        offset: int,
        query: Mapping[str, Any] | None,
    ) -> Mapping[str, Any]:
        """Every file of the scope, from ``offset`` on."""

        paths = self.named_files(query)
        folder = "" if paths else folder_of(query)
        known, self._stopped_in = self._stopped_in if offset else None, None

        last = -1

        def history(records: int) -> None:
            nonlocal last
            if last != records:
                progress(0, 0, words.TAGS_HISTORY(n=records))
                last = records
            if is_cancelled():
                raise _HistoryStopped

        try:
            with watching_history(history):
                result = (
                    {"missing_folder": True}
                    if folder and folder_is_gone(folder)
                    else self._ask(
                        service,
                        progress,
                        is_cancelled,
                        **({"paths": paths} if paths else {}),
                        folder=Path(folder) if folder else None,
                        offset=offset,
                        known_scope=known,
                    )
                )
        except _HistoryStopped:
            result = {"cancelled": True, "next_offset": 0}
        self._stopped_in = str(result.get("scope_id") or "") or None
        self.stopped_early = bool(result.get("cancelled"))
        self.continue_replaces = int(result.get("offset") or 0) != offset
        read = int(result.get("scanned") or 0) - self._unreadable(result)
        self._read_files = read + (self._read_files if result.get("offset") else 0)
        if not result.get("offset"):
            self._missed = mapping(result.get("left_out"))
        return result

    @staticmethod
    def _unreadable(result: Mapping[str, Any]) -> int:
        """How many files this call could not read."""

        by_status = mapping(mapping(result.get("summary")).get("by_status"))
        return int(by_status.get("unreadable") or 0)

    @staticmethod
    def _left_out(result: Mapping[str, Any]) -> dict[str, int]:
        """The files the last scan left out, by reason. They come with the first part of a check:
        one that goes on after a stop has counted them."""

        if result.get("offset"):
            return {}
        return scan_reasons(mapping(result.get("left_out")).get("by_reason"))

    def _items(self, result: Mapping[str, Any]) -> list[Mapping[str, Any]]:
        """What this call listed, the files the last scan left out included."""

        left_out = mapping(result.get("left_out")).get("files")
        return [
            *entries(result.get("items")),
            *([] if result.get("offset") else left_out_items(left_out)),
        ]

    def _outcome(
        self,
        service: Any,
        result: Mapping[str, Any],
        rows: Sequence[ToolRow],
        query: Mapping[str, Any] | None,
        *,
        found: int,
        counts: Mapping[str, int],
        unread: Mapping[str, int],
        unsolved: Mapping[str, int],
    ) -> AuditOutcome:
        """What the page gets. ``unread`` and ``unsolved`` are the tool's own reasons; what could
        not be read, and what the last scan left out, is counted here."""

        left_out = self._left_out(result)
        # Part of the scope, and gone through from the start.
        before = int(mapping(result.get("left_out")).get("count") or 0)
        next_offset = result.get("next_offset")
        self._scope_files = before + int(result.get("written_files_total") or 0)
        read = before + int(result.get("offset") or 0) + int(result.get("scanned") or 0)
        reasons = named_reasons({**left_out, UNREADABLE: self._unreadable(result), **unread})
        # A check that ended without a stop has read every file; one it did not get to is open.
        missed = 0 if result.get("cancelled") else max(0, self._scope_files - read)
        outcome = AuditOutcome(
            rows=tuple(rows),
            # The saved record of the last check stays in English.
            headline=f"{plural(found, 'file')} to repair"
            if found
            else "Nothing to repair"
            if self._scope_files
            else "No file to check",
            read_note=self._read_note(result, query),
            found=found,
            cancelled=bool(result.get("cancelled")),
            next_offset=next_offset if isinstance(next_offset, int) else None,
            read=read + missed,
            total=self._scope_files,
            counts={**counts, "unreadable": counts["unreadable"] + sum(left_out.values())},
            unread=sum(reasons.values()) + missed,
            unread_reasons=reasons,
            unsolved_reasons=named_reasons(unsolved),
        )
        paths = self.named_files(query)
        if (
            paths
            and result.get("written_files_total") == 0
            and not (self._scope_files or self._missed.get(GONE) or rows or outcome.cancelled)
        ):
            # A copied-comment check can omit files it read. Only an empty write history
            # proves that none of these songs was written, even when its list is empty.
            note = words.TAGS_NO_SELECTED_WRITES()
            column = self.columns.index(self.change_column)
            answers = []
            for path in paths[:MOST_LISTED]:
                cells = [""] * len(self.columns)
                cells[0], cells[column] = path.name, words.TAGS_NOT_WRITTEN()
                answers.append(
                    ToolRow(
                        str(path),
                        tuple(cells),
                        "",
                        selectable=False,
                        tooltip=str(path),
                        answer="other",
                    )
                )
            return all_listed(replace(outcome, rows=tuple(answers), read_note=note))
        return folder_answers(
            outcome,
            service,
            "" if result.get("offset") else folder_of(query),
            is_right=self._is_right,
            columns=len(self.columns),
            column=self.columns.index(self.change_column),
            rest=self.unlisted,
            missing=bool(result.get("missing_folder")),
        )

    def _is_right(self, row: ToolRow) -> bool:
        """Whether a listed file has nothing to put right."""

        raise NotImplementedError

    def answers_text(self, rows: Sequence[ToolRow], _counts: Mapping[str, int]) -> str:
        """How the files of a chosen folder came out (0.9.10)."""

        if not self._scope_files and rows[0].answer != "absent":
            return ""  # "BeatNeat wrote no file here"
        return files_text(rows, rest=words.TAGS_N_NOT_WRITTEN)

    def _why_answer(self, row: ToolRow) -> Why:
        return why_answer(row, words.TAGS_WHY_NOT_WRITTEN())

    def found_text(self, found: int) -> str:
        if found or self.stopped_early or self._scope_files:
            return super().found_text(found)
        return words.TAGS_NO_FILES()

    def open_text(self, found: int, checked: int, rest: str) -> str:
        """The heading of a check that leaves files open; ``rest`` names them."""

        said = found or self.stopped_early
        return open_heading(self.found_text(found) if said else "", checked, rest)

    def recheck(
        self,
        service: Any,
        keys: Sequence[str],
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        query: Mapping[str, Any] | None = None,
    ) -> tuple[ToolRow, ...]:
        """The files of the last write as they are now: only these are read (a few hundred, where
        a check reads every file of the scope)."""

        rows: list[ToolRow] = []
        for start in range(0, len(keys), _LISTED):
            if is_cancelled():
                break
            paths = [Path(key) for key in keys[start : start + _LISTED]]
            result = self._ask(service, progress, is_cancelled, paths=paths)
            found = [self._row(item) for item in self._items(result)]
            rows.extend(self._ticked(found, result))
        return self.adjust_rows(rows, query)

    def _ticked(self, rows: Sequence[ToolRow], result: Mapping[str, Any]) -> tuple[ToolRow, ...]:
        """A file whose repair can't be undone is ticked by the person, never for them."""

        if undo_offered(result):
            return tuple(rows)
        return tuple(replace(row, starts_unchecked=True) if row.selectable else row for row in rows)

    def _read_note(self, result: Mapping[str, Any], query: Mapping[str, Any] | None) -> str:
        """How many files the check read, of how many, and without Undo why none is ticked."""

        folder = bool(folder_of(query))
        if result.get("missing_folder"):
            return words.TAGS_MISSING_FOLDER(folder=folder_of(query))
        if not self._scope_files:
            whole = words.RELEASE_IDS_READ_FOLDER if folder else words.RELEASE_IDS_READ
            return with_gone("" if result.get("cancelled") else whole(n=0), self._missed)
        if self._read_files < self._scope_files:
            part = words.RELEASE_IDS_READ_PART_FOLDER if folder else words.RELEASE_IDS_READ_PART
            said = part(read=self._read_files, n=self._scope_files)
        else:
            whole = words.RELEASE_IDS_READ_FOLDER if folder else words.RELEASE_IDS_READ
            said = whole(n=self._scope_files)
        said = with_gone(said, self._missed)
        return said if undo_offered(result) else f"{said} {words.RELEASE_IDS_UNTICKED()}"

    # Apply -------------------------------------------------------------------------------------

    def apply_label(self, count: int) -> str:
        return words.RELEASE_IDS_APPLY(n=count)

    def _done_text(self, count: int, result: Mapping[str, Any]) -> str:
        """What the repair did to ``count`` files (at least one)."""

        raise NotImplementedError

    def _applied(self, result: Mapping[str, Any]) -> ApplyOutcome:
        done = super()._applied(result)
        if done.count:
            message = self._done_text(done.count, result)
            if done.undo_operation_id is None:
                message += " " + words.RELEASE_IDS_DONE_NO_UNDO()
        else:
            # "Nothing was written" is only true when every file is as it was.
            message = "" if files_in_doubt(result) else words.RELEASE_IDS_NOTHING_WRITTEN()
        return replace(done, message=message)


__all__ = [
    "NOT_AT_SCAN",
    "NO_PROOF",
    "REASON_WORDS",
    "UNEXPLAINED",
    "WholeCheckTool",
    "files_in_doubt",
    "folder_of",
    "left_out_badge",
    "left_out_items",
    "named_reasons",
    "open_heading",
    "scan_reasons",
    "why_left_out",
    "with_gone",
    "write_problems",
]
