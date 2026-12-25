"""Compare stored genre order against a canonical graph without opening the media."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from sqlalchemy import func, select

from beatneat.application.genre_taxonomy import GenreTaxonomy, bundled_genre_taxonomy
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import normalize_path, scope_expressions
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.genre_policy import GenrePolicy
from beatneat.domain.genre_values import writable_genres_refusal
from beatneat.domain.library import InventoryFilter

_BATCH: Final = 256


@dataclass(frozen=True, slots=True)
class GenreOrderFinding:
    record_id: int
    path: str
    size_bytes: int
    modified_time_ns: int
    current: tuple[str, ...]
    proposed: tuple[str, ...]
    hold: str | None


@dataclass(frozen=True, slots=True)
class GenreHierarchyAudit:
    snapshot: str
    taxonomy_sha256: str
    total: int
    examined: int
    unread: int
    findings: tuple[GenreOrderFinding, ...]
    stopped: bool
    # 0.9.9: tracks whose genres go the other way round, but can't be written as they are.
    unwritable: int = 0


def complete_stored_genres(document: str | None) -> tuple[str, ...] | None:
    """Read a complete inventory genre list, including an explicitly empty one."""
    if document is None:
        return None
    try:
        names = json.loads(document)
    except ValueError:
        return None
    if not isinstance(names, list) or any(not isinstance(name, str) or not name for name in names):
        return None
    return tuple(names)


def genre_order_hold(
    policy: GenrePolicy,
    current: tuple[str, ...],
    proposed: tuple[str, ...],
    *,
    album: str | None,
    title: str | None,
) -> str | None:
    """Keep the existing genre rules and protected labels ahead of specificity ordering."""
    if policy.values == "single":
        return "one_genre"
    if any(policy.is_content_label(name) for name in current):
        return "content_label"
    if policy.classify_genres(current, album=album, title=title).changes or any(
        policy.is_descriptor(name) and name != after
        for name, after in zip(current, proposed, strict=True)
    ):
        return "genre_rules"
    return None


def audit_genre_hierarchy(
    session_factory: SessionFactory,
    policy: GenrePolicy,
    scope: InventoryFilter,
    *,
    taxonomy: GenreTaxonomy | None = None,
    paths: Sequence[Path] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> GenreHierarchyAudit:
    """Count and evaluate one inventory snapshot in batches using the complete stored lists."""
    taxonomy = taxonomy or bundled_genre_taxonomy()
    model = InventoryRecordModel
    filters = [model.status == "ok", *scope_expressions(scope, model)]
    if paths is not None:
        keys = json.dumps(sorted({normalize_path(path) for path in paths}))
        selected = func.json_each(keys).table_valued("value")
        filters.append(model.normalized_path.in_(select(selected.c.value)))
    # The uncorrelated count runs in the same statement snapshot as the rows.
    count = select(func.count()).select_from(model).where(*filters).scalar_subquery()
    statement = (
        select(
            model.id,
            model.path,
            model.size_bytes,
            model.modified_time_ns,
            model.genres,
            model.album,
            model.title,
            count,
        )
        .where(*filters)
        .order_by(model.id)
        .execution_options(yield_per=_BATCH)
    )
    total = examined = unread = unwritable = 0
    findings: list[GenreOrderFinding] = []
    stopped = False
    with session_factory() as session:
        for batch in session.execute(statement).partitions():
            total = batch[0][-1]
            if is_cancelled is not None and is_cancelled():
                stopped = True
                break
            for record_id, path, size, modified, document, album, title, _ in batch:
                current = complete_stored_genres(document)
                if current is None:
                    unread += 1
                    continue
                if len(current) < 2:
                    continue
                proposed = taxonomy.hierarchy.specific_first(current)
                if current != proposed and writable_genres_refusal(current) is not None:
                    unwritable += 1
                elif current != proposed:
                    findings.append(
                        GenreOrderFinding(
                            record_id,
                            path,
                            size,
                            modified,
                            current,
                            proposed,
                            genre_order_hold(policy, current, proposed, album=album, title=title),
                        )
                    )
            examined += len(batch)
            if progress is not None:
                progress(examined, total, "checking genre order")
    return GenreHierarchyAudit(
        taxonomy.snapshot,
        taxonomy.sha256,
        total,
        examined,
        unread,
        tuple(findings),
        stopped,
        unwritable,
    )
