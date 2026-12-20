"""Chunked, resumable reads of BPM, key and mood into the current inventory."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy import func, select, update

from beatneat.application.cover_fact_reader import file_identity
from beatneat.application.cover_facts import library_scope
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.parallel_work import file_read_processes, ordered_map
from beatneat.application.playlist_audio_facts import (
    PlaylistAudioFacts,
    read_playlist_audio_facts,
)
from beatneat.db.models import InventoryRecordModel

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

OPERATION = "plex.playlists.tags.read"
_CHUNK = 64

type _Target = tuple[int, str, int, int]


def _read_one(target: _Target) -> PlaylistAudioFacts | None:
    _, path, size, mtime = target
    before = file_identity(path)
    if before is None or before[:2] != (size, mtime):
        return None
    facts = read_playlist_audio_facts(Path(path))
    return facts if before == file_identity(path) else None


def read_playlist_tags(
    service: AutomationService,
    *,
    progress: Callable[[int, int, str], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> dict[str, int | bool]:
    model = InventoryRecordModel
    with service.session_factory() as session:
        scope = [*library_scope(session), model.status.in_(("ok", "no_id3"))]
        total = session.scalar(select(func.count()).select_from(model).where(*scope)) or 0
        unread = model.playlist_audio_ready == False  # noqa: E712
        pending = session.scalar(select(func.count()).select_from(model).where(*scope, unread)) or 0
        upper = session.scalar(select(func.max(model.id)).where(*scope)) or 0
    processes = file_read_processes(service._settings())
    done = total - pending
    failed = written = cursor = 0
    if progress is not None:
        progress(done, total, "Reading BPM, key and mood tags")
    stopped = False
    while True:
        if is_cancelled is not None and is_cancelled():
            stopped = True
            break
        with service.session_factory() as session:
            rows = session.execute(
                select(model.id, model.path, model.size_bytes, model.modified_time_ns)
                .where(*scope, unread, model.id > cursor, model.id <= upper)
                .order_by(model.id)
                .limit(_CHUNK)
            )
            targets: list[_Target] = [
                (row.id, row.path, row.size_bytes, row.modified_time_ns) for row in rows
            ]
        if not targets:
            break
        results = tuple(
            ordered_map(
                _read_one,
                targets,
                processes=processes,
                window=processes,
                minimum_items=2,
                pause=pause_for_gui,
            )
        )
        with service.session_factory.begin() as session:
            for (identifier, path, size, mtime), facts in zip(targets, results, strict=True):
                if facts is None:
                    failed += 1
                    continue
                current = session.execute(
                    update(model)
                    .where(
                        model.id == identifier,
                        model.path == path,
                        model.size_bytes == size,
                        model.modified_time_ns == mtime,
                        unread,
                    )
                    .values(**facts.document())
                    .returning(model.id)
                ).scalar_one_or_none()
                if current is None:
                    failed += 1
                else:
                    written += 1
        cursor = targets[-1][0]
        done += len(targets)
        if progress is not None:
            progress(min(done, total), total, "Reading BPM, key and mood tags")
    return {"read": written, "unavailable": failed, "total": total, "stopped": stopped}
