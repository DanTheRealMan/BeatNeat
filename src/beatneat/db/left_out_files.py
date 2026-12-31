"""The files a check of the Library never opens, counted: one rule for every tool (0.9.9).

A check opens the files the last scan could read. The others are one of three things, and a page
that says "every file" or "nothing found" has to know which:

* **gone**: a complete scan could look into the folder, and the file was not there. A person
  deleted or moved it. That is nothing to check and nothing to do, so a page only names it in a
  quiet note: it is never part of "n not checked" and takes no all-clear away.
* **unreachable**: the scan could not look, because the drive, the share or the folder did not
  answer. Nothing is known of the file.
* **scan_failed**: the scan found the file and could not read it.

``LeftOutFiles.unread`` is the last two. A file BeatNeat itself removed, renamed or converted says
so in its record: it is no Library file any more, and nothing here counts it.

The scan writes down which of the first two it was (``db/inventory_scope``: the two reasons). Older
versions wrote the first one for both, so it counts as unreachable while the last scan could not
reach the saved folder, and when that folder answers again the record says so until a complete scan
has looked (``RootRepository``).

Three ways to use the rule, always the same one:

* :func:`left_out_files`: the three numbers for the whole Library, a folder or a list of tracks;
* :func:`left_out_sql`: the three as conditions, for a query that reads the inventory anyway;
* :class:`LeftOut`: for a check that goes through the rows itself, also names the first files.

Only the inventory (through its index on ``status``) and the saved folders are read: no file is
opened, and no drive is asked.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, NamedTuple

from sqlalchemy import and_, false, func, or_, select, true
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from beatneat.db.inventory_scope import (
    ABSENT_AT_SCAN_REASONS,
    MISSING_FROM_SCAN_REASON,
    UNREACHABLE_AT_SCAN_REASON,
    SavedFolder,
    normalize_path,
)
from beatneat.db.models import InventoryRecordModel, ScanRootModel

GONE: Final = "gone"
# The documents of the operations call it ``not_found``: in the result of a paused run,
# ``unreachable`` names the folders it waits for.
UNREACHABLE: Final = "not_found"
SCAN_FAILED: Final = "scan_failed"
# Why nothing is known of a file. A file that is gone is no such reason.
UNREAD_REASONS: Final = (UNREACHABLE, SCAN_FAILED)
# The states of a record that no check reads.
UNUSABLE_STATES: Final = ("unavailable", "missing", "error")
# So many are named; all are counted.
_NAMED: Final = 1_000
_IN_CHUNK: Final = 500


class LeftOutFiles(NamedTuple):
    """How many files of a scope no check opens (see the module)."""

    gone: int = 0
    unreachable: int = 0
    scan_failed: int = 0

    @property
    def unread(self) -> int:
        """Those nothing is known of: they are not checked, and no page says all is right."""

        return self.unreachable + self.scan_failed

    def document(self) -> dict[str, int]:
        """The two that a tool which works with saved facts names in its answer (0.9.10): what the
        last scan could not reach, and what is no longer there. It counts the files that the scan
        could not read itself."""

        return {"out_of_reach_count": self.unreachable, "gone_count": self.gone}


class LeftOutSql(NamedTuple):
    """The three kinds as conditions on an inventory row. No row fits two of them."""

    gone: ColumnElement[bool]
    unreachable: ColumnElement[bool]
    scan_failed: ColumnElement[bool]
    # The rows of all three, found through the index on ``status``.
    every: ColumnElement[bool]

    @property
    def unread(self) -> ColumnElement[bool]:
        return or_(self.unreachable, self.scan_failed)

    def counts(self) -> tuple[ColumnElement[int], ColumnElement[int], ColumnElement[int]]:
        """The numbers of :class:`LeftOutFiles` as aggregates, in its order."""

        return (
            func.count().filter(self.gone),
            func.count().filter(self.unreachable),
            func.count().filter(self.scan_failed),
        )


@dataclass(frozen=True, slots=True)
class SavedFolders:
    """The saved library folders: which ones the last scan reached, and which it did not."""

    reached: tuple[SavedFolder, ...] = ()
    away: tuple[SavedFolder, ...] = ()

    @classmethod
    def read(cls, session: Session) -> SavedFolders:
        root = ScanRootModel
        reached: list[SavedFolder] = []
        away: list[SavedFolder] = []
        for path, recursive, available in session.execute(
            select(root.path, root.recursive, root.available)
        ):
            folder = SavedFolder.of(path, recursive=bool(recursive))
            (reached if available else away).append(folder)
        return cls(tuple(reached), tuple(away))

    def holds(self, key: str) -> bool:
        """Whether a file (its normalized path) is in the Library's folders; without any saved
        folder every file is."""

        folders = (*self.reached, *self.away)
        return not folders or any(folder.holds(key) for folder in folders)

    def out_of_reach(self, key: str) -> bool:
        """Whether the last scan of a file's saved folder could not reach it. A saved folder that
        is missing inside one that was reached was deleted with its files."""

        return any(folder.holds(key) for folder in self.away) and not any(
            folder.holds(key) for folder in self.reached
        )


def _inside(
    folders: Sequence[SavedFolder], model: Any, *, visible: bool = False
) -> ColumnElement[bool]:
    return or_(
        false(),
        *(
            and_(folder.rows(model), folder.visible(model)) if visible else folder.rows(model)
            for folder in folders
        ),
    )


def in_folders(
    folders: Iterable[Path | str], model: Any = InventoryRecordModel
) -> ColumnElement[bool]:
    """The rows of these folders and of all below them, to narrow the rule to."""

    return _inside([SavedFolder.of(folder) for folder in folders], model)


def left_out_sql(
    session: Session,
    model: Any = InventoryRecordModel,
    *,
    folders: SavedFolders | None = None,
    in_scope: bool = False,
) -> LeftOutSql:
    """The rule as conditions on ``model``'s rows (the inventory table or an alias of it).
    ``in_scope``: the query has the conditions of :func:`left_out_scope` too, so none of these
    asks for the saved folders again."""

    saved = SavedFolders.read(session) if folders is None else folders
    unavailable = model.status == "unavailable"
    reason = func.coalesce(func.nullif(model.error_message, ""), UNREACHABLE_AT_SCAN_REASON)
    missed = and_(unavailable, reason == MISSING_FROM_SCAN_REASON)
    unproven = or_(
        model.status == "missing", and_(unavailable, reason == UNREACHABLE_AT_SCAN_REASON)
    )
    failed = model.status == "error"
    away = (
        and_(_inside(saved.away, model), ~_inside(saved.reached, model)) if saved.away else false()
    )
    every_folder = (*saved.reached, *saved.away)
    kept = _inside(every_folder, model) if every_folder and not in_scope else true()
    return LeftOutSql(
        gone=and_(missed, ~away) if saved.away else missed,
        unreachable=or_(and_(missed, away), and_(unproven, kept))
        if saved.away
        else and_(unproven, kept),
        scan_failed=failed,
        every=or_(
            model.status == "error",
            and_(model.status == "missing", kept),
            and_(
                unavailable,
                # Most unavailable records are files BeatNeat retired: one test tells them.
                reason.in_(ABSENT_AT_SCAN_REASONS),
                or_(reason == MISSING_FROM_SCAN_REASON, kept),
            ),
        ),
    )


def left_out_scope(
    session: Session, model: Any = InventoryRecordModel, *, folders: SavedFolders | None = None
) -> tuple[ColumnElement[bool], ...]:
    """Where the Library's files are, as SQL: the saved folders (everywhere when none is saved),
    without the hidden files and those in hidden folders, which are no Library files."""

    saved = SavedFolders.read(session) if folders is None else folders
    every = (*saved.reached, *saved.away)
    return (
        *([_inside(every, model, visible=True)] if every else []),
        ~model.filename.startswith(".", autoescape=True),
    )


def left_out_files(
    session: Session,
    *,
    folder: Path | str | None = None,
    tracks: Collection[Path | str] | None = None,
    where: Sequence[ColumnElement[bool]] = (),
) -> LeftOutFiles:
    """The files a check of the whole Library leaves out, or of ``folder`` (and below it), or of
    the files ``tracks``. ``where`` narrows it further, to one file format for example."""

    record = InventoryRecordModel
    saved = SavedFolders.read(session)
    rule = left_out_sql(session, folders=saved, in_scope=True)
    scope = left_out_scope(session, folders=saved)
    query = select(*rule.counts()).where(rule.every, *scope, *where)
    if folder is not None:
        query = query.where(_inside((SavedFolder.of(folder),), record))
    if tracks is None:
        return LeftOutFiles(*map(int, session.execute(query).one()))
    keys = sorted({normalize_path(path) for path in tracks})
    found = LeftOutFiles()
    for start in range(0, len(keys), _IN_CHUNK):
        chunk = query.where(record.normalized_path.in_(keys[start : start + _IN_CHUNK]))
        row = session.execute(chunk).one()
        found = LeftOutFiles(*(old + int(new) for old, new in zip(found, row, strict=True)))
    return found


@dataclass(slots=True)
class LeftOut:
    """The files that a check going through the rows itself leaves out, by reason."""

    folders: SavedFolders = field(default_factory=SavedFolders)
    by_reason: Counter[str] = field(default_factory=Counter)
    # The first files nothing is known of. One that is gone is only counted.
    files: list[dict[str, str]] = field(default_factory=list)

    @classmethod
    def of(cls, session: Session) -> LeftOut:
        return cls(SavedFolders.read(session))

    @property
    def unread(self) -> int:
        return sum(self.by_reason[reason] for reason in UNREAD_REASONS)

    @property
    def gone(self) -> int:
        return self.by_reason[GONE]

    def reason(self, path: object, status: object, message: object) -> str | None:
        """Why no check reads a record in ``status``; None: it is read, or its file is no longer
        in the Library."""

        if status == "error":
            return SCAN_FAILED
        if status == "unavailable" and message == MISSING_FROM_SCAN_REASON:
            away = self.folders.out_of_reach(normalize_path(str(path)))
            return UNREACHABLE if away else GONE
        unproven = status == "unavailable" and (
            not message or message == UNREACHABLE_AT_SCAN_REASON
        )
        if (unproven or status == "missing") and self.folders.holds(normalize_path(str(path))):
            return UNREACHABLE
        return None

    def add(self, path: object, status: object, message: object) -> None:
        """Count a record in one of ``UNUSABLE_STATES``."""

        reason = self.reason(path, status, message)
        if reason is None:
            return
        self.by_reason[reason] += 1
        if reason != GONE and len(self.files) < _NAMED:
            self.files.append({"path": str(path), "reason": reason})

    def numbers(self) -> LeftOutFiles:
        return LeftOutFiles(self.gone, self.by_reason[UNREACHABLE], self.by_reason[SCAN_FAILED])

    def document(self, *, named: bool = False) -> dict[str, Any]:
        """The files nothing is known of (``count``, by reason), and how many are gone; with
        ``named`` the first ones."""

        return {
            "count": self.unread,
            "by_reason": {reason: self.by_reason[reason] for reason in UNREAD_REASONS},
            GONE: self.gone,
            **({"files": self.files} if named else {}),
        }


__all__ = [
    "GONE",
    "SCAN_FAILED",
    "UNREACHABLE",
    "UNREAD_REASONS",
    "UNUSABLE_STATES",
    "LeftOut",
    "LeftOutFiles",
    "LeftOutSql",
    "SavedFolder",
    "SavedFolders",
    "in_folders",
    "left_out_files",
    "left_out_scope",
    "left_out_sql",
]
