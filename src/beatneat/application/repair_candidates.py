"""The Library files that Repair files can look at (0.9.10).

The repairs themselves are in ``automation/repair_files.py`` and take up to 256 files at a time.
Here is which files to hand them: those whose saved integrity check names damage that a repair
fixes, or those of one folder. Only the database is read, never a file.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from pathlib import Path
from typing import Final

from sqlalchemy import ColumnElement, case, false, func, or_, select
from sqlalchemy.orm import Session

from beatneat.audio.media import MP4_MEDIA_SUFFIXES
from beatneat.db.audit_currency_sql import current_audit_expression
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import library_files, normalize_path, scope_expressions
from beatneat.db.left_out_files import left_out_files
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.apply_damage import PLANNED_REPAIRS
from beatneat.domain.library import InventoryFilter
from beatneat.domain.scope import ScanRoot

# The file names each repair fits (``repair_files.repairs_for`` says the same of one file).
_SUFFIXES: Final[dict[str, tuple[str, ...]]] = {
    "final_frames": (".mp3",),
    "duration_header": (".mp3",),
    "flac_rebuild": (".flac",),
    "mp4_container": tuple(sorted(MP4_MEDIA_SUFFIXES)),
}
_NAMES_AT_ONCE: Final = 500


def _fits(kinds: Collection[str]) -> ColumnElement[bool]:
    suffixes = sorted({suffix for kind in kinds for suffix in _SUFFIXES[kind]})
    name = func.lower(InventoryRecordModel.filename)
    return or_(*(name.like(f"%{suffix}") for suffix in suffixes))


def _flagged(kinds: Collection[str]) -> tuple[ColumnElement[bool], ...]:
    """The verdicts of today's integrity check that name damage one of ``kinds`` repairs."""

    record = InventoryRecordModel
    findings = record.audio_integrity_findings
    details = func.json_each(case((func.json_valid(findings), findings), else_="[]")).table_valued(
        "value"
    )
    codes = sorted(code for code, kind in PLANNED_REPAIRS.items() if kind in kinds)
    return (
        record.audio_integrity_state.in_(("fail", "attention")),
        current_audit_expression(),
        select(1)
        .select_from(details)
        .where(func.json_extract(details.c.value, "$.code").in_(codes))
        .exists(),
    )


def _below(session: Session, folder: Path | None) -> list[ColumnElement[bool]]:
    # A file too damaged to be read at the last scan belongs here too.
    scope = list(library_files(session))
    if folder is not None:
        below = (ScanRoot(folder, recursive=True),)
        scope += scope_expressions(InventoryFilter(scope_roots=below, scope_required=True))
    return scope


def _where(
    session: Session, kinds: Collection[str], flagged: bool, folder: Path | None
) -> list[ColumnElement[bool]]:
    return [*_below(session, folder), *(_flagged(kinds) if flagged else ()), _fits(kinds)]


def repair_candidates(
    factory: SessionFactory, kinds: Collection[str], *, flagged: bool, folder: Path | None = None
) -> tuple[Path, ...]:
    """The Library's files that one of ``kinds`` fits, in folder order: all of them, or with
    ``flagged`` those where the integrity check found such damage. ``folder`` keeps the files
    there and below."""

    if not kinds:
        return ()
    record = InventoryRecordModel
    with factory() as session:
        found = session.scalars(
            select(record.path)
            .where(*_where(session, kinds, flagged, folder))
            .order_by(record.normalized_path)
        )
        return tuple(Path(path) for path in found)


def count_repair_candidates(
    factory: SessionFactory, kinds: Collection[str], *, flagged: bool, folder: Path | None = None
) -> int:
    """How many files ``repair_candidates`` lists."""

    if not kinds:
        return 0
    with factory() as session:
        statement = select(func.count()).select_from(InventoryRecordModel)
        return int(session.scalar(statement.where(*_where(session, kinds, flagged, folder))) or 0)


def count_by_fit(
    factory: SessionFactory, kinds: Collection[str], *, folder: Path | None = None
) -> tuple[int, int]:
    """How many files of ``folder`` (None: the whole Library) one of ``kinds`` fits, and how
    many none does. One pass over the files gives both."""

    fits = func.count(case((_fits(kinds) if kinds else false(), 1)))
    with factory() as session:
        statement = select(func.count(), fits).select_from(InventoryRecordModel)
        every, fitting = session.execute(statement.where(*_below(session, folder))).one()
    return int(fitting), int(every) - int(fitting)


def count_out_of_reach(
    factory: SessionFactory, kinds: Collection[str], *, flagged: bool, folder: Path | None = None
) -> int:
    """How many files of the same scope the last scan could not reach: nobody can look at them
    now. Without ``flagged`` that is every file of ``folder``, as in ``count_by_fit``."""

    where = (*_flagged(kinds), _fits(kinds)) if flagged and kinds else ()
    with factory() as session:
        return left_out_files(session, folder=folder, where=where).unreachable


def flagged_repairs(session: Session) -> int:
    """The files Repair files counts in the Library check-up: any of its four repairs."""

    kinds = tuple(_SUFFIXES)
    statement = select(func.count()).select_from(InventoryRecordModel)
    return int(session.scalar(statement.where(*_where(session, kinds, True, None))) or 0)


def still_in_library(factory: SessionFactory, paths: Iterable[Path]) -> frozenset[Path]:
    """Those of ``paths`` that the Library still lists: a file can move or go after a check."""

    named = {normalize_path(path): path for path in paths}
    names = list(named)
    found: set[Path] = set()
    record = InventoryRecordModel
    with factory() as session:
        for start in range(0, len(names), _NAMES_AT_ONCE):
            some = names[start : start + _NAMES_AT_ONCE]
            listed = select(record.normalized_path).where(record.normalized_path.in_(some))
            found.update(named[name] for name in session.scalars(listed))
    return frozenset(found)


__all__ = [
    "count_by_fit",
    "count_out_of_reach",
    "count_repair_candidates",
    "flagged_repairs",
    "repair_candidates",
    "still_in_library",
]
