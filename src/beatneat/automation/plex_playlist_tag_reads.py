"""Chunked, resumable reads of BPM, key and mood into the current inventory.

0.9.7:

* **Tried songs.** A song whose tags could not be read is remembered by its identity when it
  was tried (``playlist-tag-reads.json`` in the data folder, at most :data:`_MAX_TRIED` songs,
  each for :data:`TRY_AGAIN_AFTER`). The background read (``automation/playlist_tag_catch_up``)
  skips them, so a reset flag elsewhere never makes it read every unreadable song again; a
  read the user starts reads them all. A changed file has another identity and is read again.
  The songs of the current read are never forgotten to make room; when the list is full, the
  look counts the waiting songs as read (until tries expire).
* **Storage outages.** A file that cannot be opened is asked about its Library folder (or its
  volume): when that does not answer (a NAS asleep, a computer awake before its network), the
  read pauses itself as ``source_unreachable`` with the folders it waits for, and those songs
  are neither counted nor remembered as tried. A missing file of a folder that answers is.
* **Low priority in the background.** The read the schedule started uses at most
  :data:`BACKGROUND_PROCESSES` file reads at once and waits between chunks while another write
  or a scan runs (this process's registered work, and the desktop window's own writes and
  scans through ``desktop_writes_running``), at most :data:`_MAX_WAIT_SECONDS` per chunk, so
  it always moves on. Other work never waits for it (``activity.file_read_should_yield``).
* **The person's click.** **Read BPM, key and mood tags** while the background read runs
  (:func:`request_full_speed`, from any process: the request is stored with the run) makes that
  read go on at full speed, without waiting, and read the songs it tried lately too, as a read
  the person starts does.
* **The writer only.** Like the measurements (``RunSpec.lease_bound``), a run's chunks commit
  under the writer permit its segment took: once the lease is another process's, nothing more
  of it is saved and the run is the writer's to recover.
"""

from __future__ import annotations

import contextlib
import json
import os
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

from sqlalchemy import func, select, update

from beatneat.application.cover_fact_reader import file_identity
from beatneat.application.cover_facts import left_out_of_library, library_scope
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.parallel_work import file_read_processes, ordered_map
from beatneat.application.playlist_audio_facts import (
    PlaylistAudioFacts,
    read_playlist_audio_facts,
)
from beatneat.application.volume_reachability import volume_answers_cached, volume_root_finder
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import RootRepository
from beatneat.db.writer_lease import WriterLeaseUnavailableError

if TYPE_CHECKING:
    from sqlalchemy.orm import Session
    from sqlalchemy.sql.elements import ColumnElement

    from beatneat.automation.service import AutomationService

OPERATION = "plex.playlists.tags.read"
# 0.9.7: the schedule name of the background read (``automation/playlist_tag_catch_up``,
# ``automation/runs.SCHEDULED_BY``); ``automation/activity.BACKGROUND_SCHEDULES`` names it too.
BACKGROUND_SCHEDULE: Final = "playlist_tag_catch_up"
_CHUNK = 64
# 0.9.7: the background read's file reads at once, and its wait between looks at other work.
BACKGROUND_PROCESSES: Final = 2
_YIELD_SECONDS: Final = 1.0
_MAX_WAIT_SECONDS: Final = 300.0
# 0.9.7: the tried songs a read remembers, and for how long (then it tries them again).
TRIES_FILE_NAME: Final = "playlist-tag-reads.json"
_TRIES_FORMAT: Final = "beatneat-playlist-tag-tries-v1"
TRY_AGAIN_AFTER: Final = 7 * 24 * 3600.0
_MAX_TRIED: Final = 50_000
_MAX_TRIES_BYTES: Final = 32 * 1024 * 1024
_STATUS: Final = "Reading BPM, key and mood tags"
LEASE_MOVED_ON: Final = (
    "This program no longer holds the database writer lease this read started under, so it "
    "stopped without saving its last songs. The program that writes carries it on."
)


def request_full_speed(service: AutomationService, run_id: str) -> bool:
    """The person's **Read BPM, key and mood tags** while the background read ``run_id`` is
    queued or running, in any process on this database: it goes on at full speed from its next
    chunk (see the module). False when it is no longer queued or running."""

    from beatneat.db.operation_run_repository import OperationRunRepository

    with service.session_factory.begin() as session:
        return OperationRunRepository(session.connection()).request_full_speed(
            run_id, operation=OPERATION
        )


def _full_speed(service: AutomationService, run_id: str | None) -> bool:
    if run_id is None:
        return False
    from beatneat.db.operation_run_repository import OperationRunRepository

    with service.session_factory() as session:
        return OperationRunRepository(session.connection()).full_speed_requested(run_id)


type _Target = tuple[int, str, int, int]
type _Outcome = Literal["read", "missing", "unreadable"]


def _read_one(target: _Target) -> tuple[_Outcome, PlaylistAudioFacts | None]:
    _, path, size, mtime = target
    before = file_identity(path)
    if before is None:
        return "missing", None
    if before[:2] != (size, mtime):
        return "unreadable", None
    facts = read_playlist_audio_facts(Path(path))
    if facts is None or before != file_identity(path):
        return "unreadable", None
    return "read", facts


def _scope(session: Session) -> list[ColumnElement[bool]]:
    """The Library songs playlist rules read: the saved roots, available and readable."""

    return [*library_scope(session), InventoryRecordModel.status.in_(("ok", "no_id3"))]


_UNREAD = InventoryRecordModel.playlist_audio_ready == False  # noqa: E712


def _pending(session: Session, scope: list[ColumnElement[bool]], upper: int) -> int:
    """The songs of this read still waiting (up to its last song ``upper``)."""

    model = InventoryRecordModel
    query = select(func.count()).select_from(model).where(*scope, _UNREAD, model.id <= upper)
    return int(session.scalar(query) or 0)


class TriedSongs:
    """The songs a read could not read: inventory ID -> (size, modification time, tried at)."""

    def __init__(self, path: Path, songs: dict[int, tuple[int, int, float]]) -> None:
        self.path = path
        self.songs = songs
        self.changed = False

    @classmethod
    def load(cls, data_dir: Path) -> TriedSongs:
        path = data_dir / TRIES_FILE_NAME
        songs: dict[int, tuple[int, int, float]] = {}
        with contextlib.suppress(OSError, ValueError, TypeError):
            if path.stat().st_size <= _MAX_TRIES_BYTES:
                document = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(document, Mapping) and document.get("format") == _TRIES_FORMAT:
                    for key, value in dict(document.get("songs") or {}).items():
                        size, modified, tried = value
                        songs[int(key)] = (int(size), int(modified), float(tried))
        return cls(path, songs)

    def fresh(self, now: float) -> dict[int, tuple[int, int]]:
        """The songs tried less than :data:`TRY_AGAIN_AFTER` ago, by their tried identity (a
        clock set back by less than that keeps them too)."""

        return {
            key: (size, modified)
            for key, (size, modified, tried) in self.songs.items()
            if abs(now - tried) < TRY_AGAIN_AFTER
        }

    def add(self, key: int, size: int, modified: int, now: float) -> None:
        self.songs[key] = (size, modified, now)
        self.changed = True

    def discard(self, key: int) -> None:
        if self.songs.pop(key, None) is not None:
            self.changed = True

    def save(self, *, keep_since: float | None = None) -> None:
        """Write the list, the newest tries first kept within :data:`_MAX_TRIED`; the tries made
        at or after ``keep_since`` (the current read's) are all kept."""

        if not self.changed:
            return
        ordered = sorted(self.songs.items(), key=lambda item: item[1][2])
        current = [item for item in ordered if keep_since is not None and item[1][2] >= keep_since]
        earlier = [item for item in ordered if keep_since is None or item[1][2] < keep_since]
        room = max(0, _MAX_TRIED - len(current))
        kept = (earlier[-room:] if room else []) + current
        document = {
            "format": _TRIES_FORMAT,
            "songs": {str(key): list(value) for key, value in kept},
        }
        staged = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
        with contextlib.suppress(OSError):
            staged.write_text(json.dumps(document, separators=(",", ":")), encoding="utf-8")
            os.replace(staged, self.path)
            self.changed = False
        with contextlib.suppress(OSError):
            staged.unlink(missing_ok=True)


def unread_playlist_tag_count(service: AutomationService) -> int:
    """0.9.7: how many Library songs still wait for their BPM, key and mood tags (the
    background read's look, ``automation/playlist_tag_catch_up``)."""

    model = InventoryRecordModel
    with service.session_factory() as session:
        return int(
            session.scalar(select(func.count()).select_from(model).where(*_scope(session), _UNREAD))
            or 0
        )


def untried_playlist_tag_count(service: AutomationService, unread: int, *, now: float) -> int:
    """0.9.7: how many of the ``unread`` songs no read has tried at their current identity
    lately (more than zero is all the look needs when it cannot tell exactly)."""

    fresh = TriedSongs.load(service.paths.data_dir).fresh(now)
    if unread <= 0 or not fresh:
        return max(0, unread)
    if len(fresh) >= _MAX_TRIED:
        # The list is full: the waiting songs count as read until tries expire, so the
        # background read never goes round forgetting and reading them again.
        return 0
    if unread > len(fresh):
        return unread - len(fresh)
    model = InventoryRecordModel
    with service.session_factory() as session:
        rows = session.execute(
            select(model.id, model.size_bytes, model.modified_time_ns).where(
                *_scope(session), _UNREAD
            )
        )
        return sum(fresh.get(row.id) != (row.size_bytes, row.modified_time_ns) for row in rows)


def _folders(service: AutomationService) -> list[Path]:
    with service.session_factory() as session:
        return [root.path for root in RootRepository(session).list_roots()]


def _folder_of(path: str, folders: list[Path], root_of: Callable[[str], Path]) -> Path:
    """The saved Library folder holding ``path`` (the longest), else its volume's root."""

    key = normalize_path(Path(path))
    best: Path | None = None
    for folder in folders:
        prefix = normalize_path(folder).rstrip("\\/")
        if (key == prefix or key.startswith(prefix + os.sep)) and (
            best is None or len(str(folder)) > len(str(best))
        ):
            best = folder
    return best if best is not None else root_of(path)


def _away(paths: list[str], folders: list[Path]) -> list[str]:
    """The Library folders (or volumes) of ``paths`` that do not answer now."""

    root_of = volume_root_finder()
    asked = {
        str(folder): folder for folder in (_folder_of(path, folders, root_of) for path in paths)
    }
    return [name for name, folder in asked.items() if not volume_answers_cached(folder)]


def _wait_while_busy(
    busy: Callable[[], bool],
    is_cancelled: Callable[[], bool] | None,
    full_speed: Callable[[], bool] = lambda: False,
) -> bool:
    """Wait while other work runs, at most :data:`_MAX_WAIT_SECONDS` (then one chunk is read
    anyway) or until a person asks for full speed; False when the run was asked to stop."""

    deadline = time.monotonic() + _MAX_WAIT_SECONDS
    while busy() and not full_speed() and time.monotonic() < deadline:
        if is_cancelled is not None and is_cancelled():
            return False
        time.sleep(_YIELD_SECONDS)
    return True


def _fence_of(service: AutomationService, controls: object | None) -> Callable[[Any], bool] | None:
    """A run's writer permit fence (as a measurement's), None for a direct call."""

    if controls is None:
        return None
    from beatneat.automation.tempo_key_batch import admit_writes

    return admit_writes(service, controls)


def read_playlist_tags(
    service: AutomationService,
    *,
    progress: Callable[[int, int, str], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    background: bool = False,
    controls: object | None = None,
) -> dict[str, Any]:
    """Read the unread songs' tags; ``background`` (the schedule's read) skips the songs it
    tried lately, reads slowly and gives way to other work (see the module). ``controls``: the
    run's, whose writer permit each chunk commits under."""

    fence = _fence_of(service, controls)
    run_id = getattr(controls, "run_id", None) if controls is not None else None
    run_id = run_id if isinstance(run_id, str) else None
    pass_started = time.time()

    model = InventoryRecordModel
    with service.session_factory() as session:
        scope = _scope(session)
        total = session.scalar(select(func.count()).select_from(model).where(*scope)) or 0
        unread = _UNREAD
        pending = session.scalar(select(func.count()).select_from(model).where(*scope, unread)) or 0
        upper = session.scalar(select(func.max(model.id)).where(*scope)) or 0
        left_out = left_out_of_library(session)
    full_processes = file_read_processes(service._settings())
    processes = full_processes
    if background:
        processes = max(1, min(BACKGROUND_PROCESSES, processes))
    folders = _folders(service)
    tries = TriedSongs.load(service.paths.data_dir)
    fresh = tries.fresh(time.time()) if background else {}
    desktop = getattr(service, "desktop_writes_running", None)

    def busy() -> bool:
        return bool(
            (callable(desktop) and desktop()) or service.activity.file_read_should_yield(OPERATION)
        )

    done = total - pending
    failed = written = skipped = cursor = 0
    away: list[str] = []
    if progress is not None:
        progress(done, total, _STATUS)
    stopped = False
    try:
        while True:
            if is_cancelled is not None and is_cancelled():
                stopped = True
                break
            if background and _full_speed(service, run_id):
                # The person asked: full speed from here, and the songs tried lately too. The
                # pass starts over, so its counts do too (a song that failed is read again).
                background, processes, fresh = False, full_processes, {}
                cursor = skipped = failed = 0
                with service.session_factory() as session:
                    done = total - _pending(session, scope, upper)
                if progress is not None:
                    progress(min(done, total), total, _STATUS)
            if background and not _wait_while_busy(
                busy, is_cancelled, lambda: _full_speed(service, run_id)
            ):
                stopped = True
                break
            if background and _full_speed(service, run_id):
                continue
            with service.session_factory() as session:
                rows = session.execute(
                    select(model.id, model.path, model.size_bytes, model.modified_time_ns)
                    .where(*scope, unread, model.id > cursor, model.id <= upper)
                    .order_by(model.id)
                    .limit(_CHUNK)
                )
                chunk: list[_Target] = [
                    (row.id, row.path, row.size_bytes, row.modified_time_ns) for row in rows
                ]
            if not chunk:
                break
            targets = [row for row in chunk if fresh.get(row[0]) != (row[2], row[3])]
            skipped += len(chunk) - len(targets)
            results = tuple(
                ordered_map(
                    _read_one,
                    targets,
                    processes=processes,
                    window=processes,
                    shared_reads=True,
                    minimum_items=2,
                    pause=pause_for_gui,
                )
            )
            missing = [
                target[1]
                for target, (outcome, _facts) in zip(targets, results, strict=True)
                if outcome == "missing"
            ]
            away = _away(missing, folders) if missing else []
            now = time.time()
            with service.session_factory.begin() as session:
                if fence is not None and not fence(session):
                    raise WriterLeaseUnavailableError(LEASE_MOVED_ON)
                for (identifier, path, size, mtime), (outcome, facts) in zip(
                    targets, results, strict=True
                ):
                    if facts is None:
                        if outcome == "missing" and away:
                            continue  # its folder is away: neither tried nor counted
                        failed += 1
                        tries.add(identifier, size, mtime, now)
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
                        tries.add(identifier, size, mtime, now)
                    else:
                        written += 1
                        tries.discard(identifier)
            if away:
                stopped = True
                break
            cursor = chunk[-1][0]
            done += len(chunk)
            if progress is not None:
                progress(min(done, total), total, _STATUS)
    finally:
        tries.save(keep_since=pass_started)
    result: dict[str, Any] = {
        "read": written,
        "unavailable": failed,
        "total": total,
        "stopped": stopped,
    }
    if skipped:
        result["tried_before"] = skipped
    # 0.9.9: the files this read never opens (``db/left_out_files``).
    missed = {
        "scan_errors": left_out.scan_failed,
        "not_found": left_out.unreachable,
        "gone": left_out.gone,
    }
    result.update((key, count) for key, count in missed.items() if count)
    if away:
        # 0.9.7: paused until the folders answer again (the outage resume, or the next look).
        result.update(
            paused=True, stop_reason="source_unreachable", unreachable={"roots": sorted(away)}
        )
    return result
