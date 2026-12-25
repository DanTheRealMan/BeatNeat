"""The Library's scope as SQL: the rows under the saved roots, available and not hidden.

``scope_expressions`` is the scope part of every inventory filter (``repositories``); 0.8.6 moved
it here, unchanged, so the Analytics drill-downs (``analytics_expressions``) can apply the same
scope to an aliased copy of the inventory table inside a subquery.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from sqlalchemy import and_, false, func, or_
from sqlalchemy.sql.elements import ColumnElement

from beatneat.db.models import InventoryRecordModel
from beatneat.domain.library import InventoryFilter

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


def scope_expressions(
    inventory_filter: InventoryFilter, model: Any = InventoryRecordModel
) -> list[ColumnElement[bool]]:
    """The roots, files and availability of ``inventory_filter`` over ``model`` (the inventory
    table or an alias of it)."""

    expressions: list[ColumnElement[bool]] = []
    if inventory_filter.scope_required:
        scope: list[ColumnElement[bool]] = []
        for root in inventory_filter.scope_roots:
            root_key = normalize_path(root.path)
            prefix = root_key.rstrip("\\/") + os.sep
            descendant = model.normalized_path.startswith(prefix, autoescape=True)
            if root.recursive:
                scope.append(descendant)
            else:
                relative = func.substr(model.normalized_path, len(prefix) + 1)
                scope.append(
                    and_(
                        descendant,
                        ~relative.contains("/", autoescape=True),
                        ~relative.contains("\\", autoescape=True),
                    )
                )
        scope.extend(
            model.normalized_path == normalize_path(path) for path in inventory_filter.scope_files
        )
        expressions.append(or_(*scope) if scope else false())
    if not inventory_filter.include_unavailable:
        expressions.append(model.status != "unavailable")
        # 0.7.29: a hidden file is not part of the current library even before a rescan
        # retires its row, so no listing selects it for processing.
        expressions.append(~model.filename.startswith(".", autoescape=True))
    return expressions


__all__ = [
    "ABSENT_AT_SCAN_REASONS",
    "MISSING_FROM_SCAN_REASON",
    "UNREACHABLE_AT_SCAN_REASON",
    "normalize_path",
    "scope_expressions",
]
