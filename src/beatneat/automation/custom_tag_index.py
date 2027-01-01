"""Index custom text for tracks whose current file has no stored projection."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING, Final

from mutagen import MutagenError
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from beatneat.application.cover_fact_reader import changed_between, file_identity
from beatneat.application.cover_facts import library_scope
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.parallel_work import file_read_processes, ordered_map
from beatneat.audio.formats import media_format_for_path
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.audio.tag_editor import read_custom_tags
from beatneat.db.custom_tag_values import (
    CUSTOM_TAG_VALUES,
    CustomTagSnapshot,
    custom_tag_identity_match,
    store_custom_tag_snapshots,
)
from beatneat.db.models import InventoryRecordModel

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

OPERATION: Final = "library.tags.custom.index"
_CHUNK: Final = 64
_COMMIT_SECONDS: Final = 1.5
_COMMIT_TRACKS: Final = 512
_COMMIT_TEXT_BYTES: Final = 4 * 1024 * 1024
_STATUS: Final = "Indexing custom tags"
_MODEL = InventoryRecordModel

type _Target = tuple[int, str, str, int, int]


def _read_one(target: _Target) -> CustomTagSnapshot | None:
    identifier, name, key, size, modified = target
    path = Path(name)
    media_format = media_format_for_path(path)
    if media_format is None:
        return None
    before = file_identity(path)
    if before is None or before[:2] != (size, modified):
        return None
    try:
        values = (
            read_custom_tags(path)
            if media_format.tag_system in {"id3", "vorbis", "mp4", "apev2"}
            else {}
        )
    except (ID3WriteError, MutagenError, OSError, ValueError):
        return None
    if changed_between(before, file_identity(path)):
        return None
    return CustomTagSnapshot(identifier, key, size, modified, values)


def _store_pending(
    session: Session,
    candidates: Sequence[CustomTagSnapshot],
    scope: Sequence[ColumnElement[bool]],
) -> int:
    if not candidates:
        return 0
    # Recheck the inventory and missing projection under the same writer transaction as the upsert.
    # Reading files stays outside this transaction.
    session.connection().exec_driver_sql("BEGIN IMMEDIATE")
    pending = session.execute(
        select(_MODEL.id, _MODEL.normalized_path, _MODEL.size_bytes, _MODEL.modified_time_ns)
        .outerjoin(CUSTOM_TAG_VALUES, custom_tag_identity_match())
        .where(
            *scope,
            CUSTOM_TAG_VALUES.c.inventory_record_id.is_(None),
            _MODEL.id.in_(candidate.inventory_id for candidate in candidates),
        )
    )
    current = {tuple(row) for row in pending}
    snapshots = [
        candidate
        for candidate in candidates
        if (
            candidate.inventory_id,
            candidate.normalized_path,
            candidate.size_bytes,
            candidate.modified_time_ns,
        )
        in current
    ]
    store_custom_tag_snapshots(session, snapshots)
    return len(snapshots)


def index_missing_custom_tags(
    service: AutomationService,
    *,
    progress: Callable[[int, int, str], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> dict[str, int | bool]:
    if not service.derived_writes_allowed():
        raise ValueError("Reading custom tags needs the database writer to store its results.")
    factory = service.session_factory
    with factory() as session:
        scope = (*library_scope(session), _MODEL.status.in_(("ok", "no_tags", "no_id3")))
        pending = (
            *scope,
            CUSTOM_TAG_VALUES.c.inventory_record_id.is_(None),
        )
        total, already_indexed, upper = session.execute(
            select(
                func.count(),
                func.count(CUSTOM_TAG_VALUES.c.inventory_record_id),
                func.max(_MODEL.id),
            )
            .select_from(_MODEL)
            .outerjoin(CUSTOM_TAG_VALUES, custom_tag_identity_match())
            .where(*scope)
        ).one()
    pending_total = total - already_indexed
    last_id = upper or 0
    cursor = indexed = unavailable = done = 0
    stopped = False
    if progress is not None:
        progress(0, pending_total, _STATUS)
    processes = file_read_processes(service._settings())
    snapshots: list[CustomTagSnapshot] = []
    waiting = buffered_bytes = 0
    last_commit = monotonic()

    def commit_pending() -> None:
        nonlocal done, indexed, unavailable, waiting, buffered_bytes, last_commit
        if not waiting:
            return
        with factory.begin() as session:
            stored = _store_pending(session, snapshots, scope)
        indexed += stored
        unavailable += waiting - stored
        done += waiting
        waiting = buffered_bytes = 0
        snapshots.clear()
        last_commit = monotonic()
        if progress is not None:
            progress(min(done, pending_total), pending_total, _STATUS)

    while done + waiting < pending_total and cursor < last_id:
        if is_cancelled is not None and is_cancelled():
            stopped = True
            break
        with factory() as session:
            # Bound the ID page first. Applying status predicates in the ordered LIMIT query
            # lets SQLite scan and sort the entire remaining status-index range on each page.
            window = session.scalars(
                select(_MODEL.id)
                .where(_MODEL.id > cursor, _MODEL.id <= last_id)
                .order_by(_MODEL.id)
                .limit(_CHUNK)
            ).all()
            if not window:
                break
            cursor = window[-1]
            targets: list[_Target] = [
                (row.id, row.path, row.normalized_path, row.size_bytes, row.modified_time_ns)
                for row in session.execute(
                    select(
                        _MODEL.id,
                        _MODEL.path,
                        _MODEL.normalized_path,
                        _MODEL.size_bytes,
                        _MODEL.modified_time_ns,
                    )
                    .outerjoin(CUSTOM_TAG_VALUES, custom_tag_identity_match())
                    .where(*pending, _MODEL.id.in_(window))
                    .order_by(_MODEL.id)
                )
            ]
        if not targets:
            continue
        candidates = tuple(
            entry
            for entry in ordered_map(
                _read_one,
                targets,
                processes=processes,
                window=processes,
                shared_reads=True,
                minimum_items=2,
                pause=pause_for_gui,
            )
            if entry is not None
        )
        waiting += len(targets)
        snapshots.extend(candidates)
        buffered_bytes += sum(
            4 * (len(name) + sum(map(len, values))) + 64
            for snapshot in candidates
            for name, values in snapshot.values.items()
        )
        if (
            waiting >= _COMMIT_TRACKS
            or buffered_bytes >= _COMMIT_TEXT_BYTES
            or monotonic() - last_commit >= _COMMIT_SECONDS
        ):
            commit_pending()
    # Finish the already-read page on Pause or Stop. Continue sees its committed projection.
    commit_pending()
    return {"indexed": indexed, "unavailable": unavailable, "total": total, "stopped": stopped}
