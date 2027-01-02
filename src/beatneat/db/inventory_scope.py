"""The Library's scope as SQL: the rows under the saved roots, available and not hidden.

``scope_expressions`` is the scope part of every inventory filter (``repositories``); 0.8.6 moved
it here, unchanged, so the Analytics drill-downs (``analytics_expressions``) can apply the same
scope to an aliased copy of the inventory table inside a subquery.

0.9.10: ``library_filter`` is the one definition of "your library": the files of the saved folders
(every folder when none is saved) that are there and not hidden, as the Library page lists them.
``library_files`` is the same as conditions, ``library_sql`` as plain SQL. Every page and every
answer that counts the Library uses one of them, or ``db/left_out_files`` for the files that no
check can open; a count never spells its own scope (``tests/unit/test_v0910_one_library.py``
compares them all). What a run over the whole library reads or writes, and what the library decides
by the number of its songs, uses it too. A file that a person picked, or that a repair or Undo
brings back, needs no scope.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy import and_, case, false, func, literal_column, or_, select, true
from sqlalchemy.dialects import sqlite
from sqlalchemy.orm import Session, aliased
from sqlalchemy.sql.elements import ColumnElement, UnaryExpression
from sqlalchemy.sql.operators import custom_op

from beatneat.db.folded_text import folded_text, text_key
from beatneat.db.models import AppSettingModel, InventoryRecordModel, ScanRootModel
from beatneat.db.saved_settings import USER_SETTINGS_KEY
from beatneat.domain.library import InventoryFilter
from beatneat.domain.scope import ScanRoot

# Persisted by a completed scan, for a file it did not find. 0.9.9: the first one says that the
# scan could look into the file's folder, so the file was deleted or moved; the second one that it
# could not (the drive, the share or the folder did not answer). Older versions wrote the first
# for both; ``db/left_out_files`` tells what a row means.
MISSING_FROM_SCAN_REASON = "File was not present in the completed library rescan."
UNREACHABLE_AT_SCAN_REASON = "The file's folder could not be reached at the last library rescan."
# A frozen measurement can encounter either when a disconnected drive returns before the next scan.
ABSENT_AT_SCAN_REASONS = (MISSING_FROM_SCAN_REASON, UNREACHABLE_AT_SCAN_REASON)


def normalize_path(path: str | Path) -> str:
    """Return a case-normalized absolute key without requiring the path to exist."""
    return os.path.normcase(os.path.abspath(os.fspath(path)))


@dataclass(frozen=True, slots=True)
class SavedFolder:
    """A folder of the library: which files are in it, in Python and in SQL."""

    root: ScanRoot
    # The start of every normalized path in it.
    prefix: str

    @classmethod
    def of(cls, path: Path | str, *, recursive: bool = True) -> SavedFolder:
        root = ScanRoot(Path(path), recursive=recursive)
        return cls(root, normalize_path(root.path).rstrip("\\/") + os.sep)

    def holds(self, key: str) -> bool:
        return key.startswith(self.prefix) and (
            self.root.recursive or os.sep not in key[len(self.prefix) :]
        )

    def rows(self, model: Any, *, use_index: bool = True) -> ColumnElement[bool]:
        """``holds`` as SQL. Comparing the start is several times as fast as LIKE, which also
        takes "/Music" and "/music" for one folder. ``use_index``: False keeps SQLite from walking
        the index on the path; for a folder that holds most of the library that takes longer than
        reading the table."""

        key = model.normalized_path
        start = key if use_index else UnaryExpression(key, operator=custom_op("+"), type_=key.type)
        inside = and_(start >= self.prefix, start < self.prefix[:-1] + chr(ord(os.sep) + 1))
        if self.root.recursive:
            return inside
        return and_(inside, func.instr(func.substr(key, len(self.prefix) + 1), os.sep) == 0)

    def visible(self, model: Any) -> ColumnElement[bool]:
        """No folder between this one and the file has a hidden name (one that starts with "."),
        unless *Scan hidden folders* is on. This folder's own path may hold one."""

        if not self.root.recursive:
            return true()
        below = func.substr(model.normalized_path, len(self.prefix))
        return or_(func.instr(below, os.sep + ".") == 0, _hidden_folders_scanned())


def _hidden_folders_scanned() -> ColumnElement[bool]:
    """*Scan hidden folders* as it is saved, read once by the query itself."""

    setting = AppSettingModel
    saved = case(
        (
            func.json_valid(setting.value) == 1,
            func.json_extract(setting.value, "$.scan_hidden_folders"),
        )
    )
    value = select(saved).where(setting.key == USER_SETTINGS_KEY).scalar_subquery()
    return func.coalesce(value, 0) == 1


def scope_expressions(
    inventory_filter: InventoryFilter, model: Any = InventoryRecordModel
) -> list[ColumnElement[bool]]:
    """The roots, files and availability of ``inventory_filter`` over ``model`` (the inventory
    table or an alias of it)."""

    expressions: list[ColumnElement[bool]] = []
    if inventory_filter.folder is not None:
        chosen = inventory_filter.folder
        # Keep the normalized path index available even with overlapping scan roots.
        selected = SavedFolder.of(chosen.path, recursive=chosen.recursive)
        expressions.append(selected.rows(model))
        if not inventory_filter.include_unavailable:
            expressions.append(selected.visible(model))
    if inventory_filter.scope_required:
        scope: list[ColumnElement[bool]] = []
        for root in inventory_filter.scope_roots:
            folder = SavedFolder.of(root.path, recursive=root.recursive)
            scope.append(
                folder.rows(model, use_index=False)
                if inventory_filter.include_unavailable
                else and_(folder.rows(model, use_index=False), folder.visible(model))
            )
        if len(inventory_filter.scope_files) > 500:
            # SQLite limits expression depth and the number of bound parameters.
            names = json.dumps([normalize_path(path) for path in inventory_filter.scope_files])
            scope.append(
                model.normalized_path.in_(
                    select(func.json_each(names).table_valued("value").c.value)
                )
            )
        else:
            scope.extend(
                model.normalized_path == normalize_path(path)
                for path in inventory_filter.scope_files
            )
        expressions.append(or_(*scope) if scope else false())
    if not inventory_filter.include_unavailable:
        expressions.append(model.status != "unavailable")
        # 0.9.10: a record that says "missing" is counted among the files out of reach.
        expressions.append(model.status != "missing")
        # 0.7.29: a hidden file is not part of the current library even before a rescan
        # retires its row, so no listing selects it for processing.
        expressions.append(~model.filename.startswith(".", autoescape=True))
    return expressions


def library_filter(
    session: Session, *, intake: bool = False, files: Iterable[Path] = ()
) -> InventoryFilter:
    """Your library, as the Library page lists it (see the module).

    ``intake``: and the songs in your intake folders, which are on their way into it. What
    BeatNeat prepares by itself (fingerprints, lookups, proposals) is for them too, and so is
    their vote on a spelling. ``files``: and these, which a person picked."""

    root = ScanRootModel
    roots = tuple(
        ScanRoot(Path(path), recursive=bool(recursive))
        for path, recursive in session.execute(
            select(root.path, root.recursive).order_by(root.path)
        )
    )
    if roots and intake:
        roots += tuple(ScanRoot(folder, recursive=True) for folder in _intake_folders(session))
    if roots and (picked := tuple(files)):
        return InventoryFilter(
            scope_roots=roots, scope_files=picked, scope_required=True, include_unavailable=False
        )
    return InventoryFilter(scope_roots=roots, scope_required=bool(roots), include_unavailable=False)


def _intake_folders(session: Session) -> list[Path]:
    setting = AppSettingModel
    saved = case((func.json_valid(setting.value) == 1, setting.value))
    folders = session.scalar(
        select(func.json_extract(saved, "$.intake_folders")).where(
            setting.key == USER_SETTINGS_KEY,
            func.json_type(saved, "$.intake_folders") == "array",
        )
    )
    # 0.9.12: the entries that are folder names, as the settings themselves read a list.
    return [
        Path(folder).expanduser()
        for folder in json.loads(folders or "[]")
        if isinstance(folder, str) and folder.strip()
    ]


def library_files(
    session: Session, model: Any = InventoryRecordModel, *, intake: bool = False
) -> list[ColumnElement[bool]]:
    """:func:`library_filter` as conditions on ``model`` (the inventory table or an alias of it).
    The files whose inspection failed are among them: they are there, and often damaged."""

    return scope_expressions(library_filter(session, intake=intake), model)


def companion_filter(session: Session, path: Path | str, folder: Path) -> InventoryFilter:
    """The files that may join ``path`` in one group, an album or a shared cover: the library's.
    A song from elsewhere (an intake folder, a file that a person added) also has the files of
    ``folder``, its album's."""

    record, library = InventoryRecordModel, library_filter(session)
    own = select(record.id).where(
        record.normalized_path == normalize_path(path), *scope_expressions(library)
    )
    if session.scalar(own.limit(1)) is not None:
        return library
    return replace(library, scope_roots=(*library.scope_roots, ScanRoot(folder, recursive=True)))


def library_sql(
    session: Session, table: str = "inventory_records", *, intake: bool = False
) -> tuple[str, dict[str, Any]]:
    """:func:`library_files` for a statement in plain SQL that reads the inventory as ``table``:
    the condition, and the values it names."""

    model = InventoryRecordModel if table == "inventory_records" else _named(table)
    condition = and_(true(), *library_files(session, model, intake=intake))
    compiled = condition.compile(dialect=sqlite.dialect(paramstyle="named"))
    return f"({compiled})", dict(compiled.params)


@lru_cache(maxsize=32)
def _named(table: str) -> Any:
    return aliased(InventoryRecordModel, name=table)


def of_album(c: Any, album: str) -> ColumnElement[bool]:
    """The songs of ``album`` in each of its spellings (0.9.12). Reads every album name once, in the
    index of the Library's saved views, and not a row per song: 65 ms instead of 235 ms with
    300,000 songs."""

    key = folded_text(album.strip())
    if not key:
        return false()
    # The index matches this literal, never a bound value.
    nothing: ColumnElement[str] = literal_column("''")
    names = (
        select(func.coalesce(InventoryRecordModel.album, nothing).label("album"))
        .distinct()
        .cte()
        .prefix_with("MATERIALIZED")
    )
    spellings = select(names.c.album).where(text_key(func.trim(names.c.album)) == key)
    found: ColumnElement[bool] = func.coalesce(c.album, nothing).in_(spellings)
    return found


__all__ = [
    "ABSENT_AT_SCAN_REASONS",
    "MISSING_FROM_SCAN_REASON",
    "UNREACHABLE_AT_SCAN_REASON",
    "SavedFolder",
    "companion_filter",
    "library_files",
    "library_filter",
    "library_sql",
    "normalize_path",
    "of_album",
    "scope_expressions",
]
