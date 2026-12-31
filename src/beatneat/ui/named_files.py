"""A line for every file of a folder that the person chose (0.9.10).

A check of the whole Library lists what needs something. Who chooses one folder with a few files
wants to know of each of them, so a tool with a **Look in** field adds the rest here: the files
that are right get a green check mark, and a folder without a file of the Library says so. The
chip **All** (:func:`with_all`) holds them; the page shows it only after such a check.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path, PureWindowsPath
from typing import Any, Final, Literal

from beatneat.application.folder_tracks import tracks_in_folder
from beatneat.db.repositories import normalize_path
from beatneat.messages import Message
from beatneat.ui import review_messages as words
from beatneat.ui.tool_model import AuditOutcome, ToolRow, Why

# The value of the chip that holds every answer (``ToolFilter.named``).
NAMED: Final = "named"
# A larger folder is listed as the whole Library is: what needs something.
MOST_LISTED: Final = 200


def with_all(choices: Sequence[tuple[str, Any]]) -> tuple[tuple[str, Any], ...]:
    """A tool's chips with **All** before them."""

    return ((words.TOOL_ANSWERS_ALL.text, NAMED), *choices)


def right_row(row: ToolRow, column: int) -> ToolRow:
    """The row of a file that has nothing to change, as an answer. ``column``: which cell says
    so."""

    cells = list(row.cells)
    cells[column] = words.TOOL_ANSWERS_RIGHT()
    return replace(row, cells=tuple(cells), selectable=False, answer="right", why="")


def files_of(service: Any, folder: str) -> list[str] | None:
    """The Library's files in ``folder``; None when they are too many for a line each."""

    return tracks_in_folder(service.session_factory, Path(folder), MOST_LISTED)


def all_listed(outcome: AuditOutcome) -> AuditOutcome:
    """``outcome`` of a check that lists every file the person chose: the list starts with all of
    them. Unchanged after a stop, and for more than ``MOST_LISTED`` files."""

    if outcome.cancelled or not 0 < len(outcome.rows) <= MOST_LISTED:
        return outcome
    return replace(outcome, counts={**(outcome.counts or {}), NAMED: len(outcome.rows)}, named=True)


def folder_answers(
    outcome: AuditOutcome,
    service: Any,
    folder: str,
    *,
    is_right: Callable[[ToolRow], bool],
    columns: int,
    column: int,
    rest: Message | None = None,
    missing: bool = False,
) -> AuditOutcome:
    """``outcome`` with an answer for every file of ``folder``: those that the check lists as
    right (``is_right``), and those that it doesn't list. These are right too, unless ``rest``
    has other words for them. Unchanged without a folder, after a stop, and for more than
    ``MOST_LISTED`` files."""

    if not folder or outcome.cancelled or outcome.more_available:
        return outcome
    paths = [] if missing else files_of(service, folder)
    if paths is None or len(outcome.rows) > MOST_LISTED:
        return outcome
    rows = [right_row(row, column) if is_right(row) else row for row in outcome.rows]
    listed = {normalize_path(Path(row.key)) for row in rows}
    said = words.TOOL_ANSWERS_RIGHT if rest is None else rest
    for path in paths:
        if normalize_path(Path(path)) not in listed:
            cells = [""] * columns
            cells[0], cells[column] = PureWindowsPath(path).name, said()
            rows.append(
                ToolRow(
                    path, tuple(cells), "", selectable=False, tooltip=path, answer=_answer(rest)
                )
            )
    if not rows:
        rows.append(_folder_row(folder, columns, column, missing))
    return all_listed(replace(outcome, rows=tuple(rows)))


def _answer(rest: Message | None) -> Literal["right", "other"]:
    return "right" if rest is None else "other"


def files_text(
    rows: Sequence[ToolRow],
    to_change: Message = words.TOOL_ANSWERS_N_REPAIR,
    rest: Message = words.TOOL_ANSWERS_N_RIGHT,
) -> str:
    """The heading of such a check: how the files came out, in one sentence. ``rest`` counts the
    files that ``folder_answers`` had other words for."""

    right, other = (sum(row.answer == answer for row in rows) for answer in ("right", "other"))
    if [row.answer for row in rows] == ["absent"]:
        return _no_file(rows[0])
    if len(rows) == right == 1:
        return words.TOOL_ANSWERS_ONE_RIGHT(name=rows[0].cells[0])
    if rows and all(row.unread for row in rows):
        return ""  # "1 file checked: 1 not checked" says less than the page's own reason
    parts = (
        (sum(row.selectable for row in rows), to_change),
        (sum(row.unread for row in rows), words.TOOL_PAGE_UNREAD),
        (sum(row.unsolved for row in rows), words.TOOL_PAGE_UNSOLVED),
        (right, words.TOOL_ANSWERS_N_RIGHT),
        (other, rest),
    )
    said = ", ".join(message(n=n) for n, message in parts if n)
    files = words.TOOL_ANSWERS_FILES(n=len(rows))
    return words.TOOL_ANSWERS_SUM(checked=files, parts=said) if said else ""


def folder_is_gone(folder: str) -> bool:
    """Whether there is no such folder. It asks the drive, so never call it in the window's
    thread."""

    return not Path(folder.strip()).is_dir()


def _folder_row(folder: str, columns: int, column: int, missing: bool) -> ToolRow:
    """The line of a folder without a song of the Library. ``payload``: whether it is there."""

    there = not missing and not folder_is_gone(folder)
    said = words.TOOL_ANSWERS_NO_FILE if there else words.TOOL_ANSWERS_NO_FOLDER
    cells = [""] * columns
    cells[0], cells[column] = folder, said()
    return ToolRow(folder, tuple(cells), "", selectable=False, payload=there, answer="absent")


def _no_file(row: ToolRow) -> str:
    said = words.TOOL_ANSWERS_NO_FILE_IN if row.payload else words.TOOL_ANSWERS_NO_FOLDER_AT
    return said(folder=row.cells[0])


def why_answer(row: ToolRow, said: str) -> Why:
    """The detail pane of a file without a change (``said`` says why), or of a folder without a
    file."""

    if row.answer == "absent":
        help_with_it = (
            words.TOOL_ANSWERS_NO_FILE_HELP if row.payload else words.TOOL_ANSWERS_NO_FOLDER_HELP
        )
        return Why(title=row.cells[0], text=f"{_no_file(row)}\n\n{help_with_it()}")
    return Why(title=row.cells[0], path=row.key, text=said)


__all__ = [
    "MOST_LISTED",
    "NAMED",
    "files_text",
    "folder_answers",
    "right_row",
    "why_answer",
    "with_all",
]
