"""One question for all saved folders. Only a freshly matched album can reach a writer."""

from __future__ import annotations

import logging
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from math import ceil
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy.orm import Session

from beatneat.application import move_warnings, recovery_availability, run_capacity
from beatneat.application import move_without_copy as core
from beatneat.application.filename_playlist_recovery import recover_interrupted_filename_playlists
from beatneat.application.filename_rename import FilenameRenameError
from beatneat.application.folder_rest import FolderRestService
from beatneat.application.volume_reachability import volume_roots
from beatneat.application.whole_rename import (
    LibraryAlbum,
    SharedPlaylist,
    preview_library,
    recheck_album,
)
from beatneat.automation import rename_route
from beatneat.automation.tag_editor_batches import BatchControls
from beatneat.db import rename_batches as store
from beatneat.db.rename_batches import Document
from beatneat.db.repositories import RootRepository
from beatneat.domain.playlist_files import PlaylistEntryChange
from beatneat.domain.rename_batch_requests import (
    RenameBatchExecuteRequest,
    RenameBatchItemsRequest,
    RenameBatchPreviewRequest,
)
from beatneat.filesystem.file_identity import PreviewMounts

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

PREVIEW = "library.rename.batch.preview"
EXECUTE = "library.rename.batch.execute"
_GROUPS = ("move", "held", "unavailable", "unchanged")


class _Wait(Exception):
    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


class _Stop(Exception):
    pass


def _outcome_note(phase: str) -> str:
    if phase == "COMMITTED":
        return ""
    if phase == "ROLLED_BACK":
        return "The album was put back. Preview it again."
    if phase == "KEPT":
        return "You left these files where they were."
    if phase == "RECOVERY_REQUIRED":
        return "Check this album in Recovery attention."
    return "An album is waiting for recovery. Check its drive."


def _counts(counter: Counter[str]) -> dict[str, int]:
    return {kind: counter[kind] for kind in _GROUPS}


def _page(album: LibraryAlbum, run: str, seen: set[Path], mounts: PreviewMounts) -> Document:
    songs = [
        dict(
            source=str(song.source),
            target=str(song.target),
            status=song.status,
            inventory_id=song.record_id,
            reason=song.reason,
        )
        for song in album.songs
    ]
    playlists: list[Document] = []
    notes: list[str] = []
    move = None
    copy_reason = ""
    plan_id = None
    read_bytes = 0
    if preview := album.preview:
        plan_id = album.reviewed_id or preview.plan.plan_id
        if album.status == "move":
            read_bytes = sum(member.source.size_bytes for member in preview.plan.members)
            with mounts.capturing():
                move, copy_reason = rename_route.capture(
                    preview, album.digest, run, tracked_lyrics=album.tracked_lyrics
                )
        # 0.9.8: each album has its own edits, also of a playlist other albums share.
        for edit in preview.plan.playlist_edits:
            seen.add(edit.path)
            playlists.extend(
                dict(
                    source=entry.before,
                    target=entry.after or "",
                    reason=f"{edit.path}, line {entry.line}",
                    status=album.status,
                )
                for entry in edit.entries
            )
        notes.extend(preview.cue_sheet_notes)
        notes.extend(preview.folder_image_notes)
        notes.extend(preview.plan.lyrics_notes)
        notes.extend(
            problem.reason for problem in (*preview.playlist_notes, *preview.playlist_problems)
        )
        notes.extend(row.message for row in preview.album_years)
        notes.extend(row.message for row in preview.kept_album_folders)
        notes.extend(row.message for row in preview.moving_along)
        notes.extend(row.message for row in preview.staying_files)
        notes.extend(f"Shortened to fit the folder. {source}" for source in preview.renamed_to_fit)
        for companion in preview.plan.companion_moves:
            action = "Copy" if companion.copy else "Move"
            notes.append(f"{action} {companion.source.path} to {companion.target_path}.")
    notes.extend(f"Wait for the album containing {path}." for path in album.requires)
    warnings = [
        dict(source="", target="", status=album.status, reason=note) for note in notes if note
    ]
    counts = Counter(song.status for song in album.songs)
    counts.update(all=len(songs), playlists=len(playlists), warnings=len(warnings))
    return dict(
        name=album.name,
        read_bytes=read_bytes,
        songs=songs,
        playlists=playlists,
        warnings=warnings,
        counts=dict(counts),
        status=album.status,
        plan_id=plan_id,
        voter_changes={
            str(song.source): song.observation.changed
            for song in album.songs
            if song.status == "unchanged" and song.observation is not None
        },
        digest=album.digest,
        requires=[str(path) for path in album.requires],
        # 0.9.8: the playlists it shares with other albums, read again before it moves.
        shared_playlists=[item.document() for item in album.shared_playlists],
        move=move,
        move_digest=core.document_digest(move) if move else None,
        copy_reason=copy_reason,
    )


class WholeRename:
    def __init__(self, service: AutomationService):
        self.service = service
        self.factory = service.session_factory

    def scope(self) -> Document:
        settings = self.service._settings()
        if not self.service.derived_writes_allowed() or self.service._writer_epoch() is None:
            raise ValueError("Rename whole library needs the Library writer outside Safe Mode.")
        if settings.path_update_mode != "standardized":
            raise ValueError("Choose Standardize paths in Settings before renaming the library.")
        if not settings.backup_directory:
            raise ValueError("Choose a recovery folder in Backups and Undo first.")
        with self.factory() as session:
            roots = RootRepository(session).list_roots()
        if not roots:
            raise ValueError("Add a Library folder before renaming the library.")
        return dict(
            roots=[[r.id, str(r.path), r.recursive] for r in roots],
            settings=settings.model_dump(
                mode="json",
                include={
                    "path_update_mode",
                    "naming_template",
                    "include_disc_when_single",
                    "backup_directory",
                    "move_folder_rest",
                    "copy_shared_album_images",
                    "playlist_files_follow_changes",
                    "filename_max_characters",
                    "filename_max_utf8_bytes",
                    "path_length_limit",
                    "recovery_limit_mode",
                    "recovery_max_bytes",
                    "recovery_max_file_count",
                    "recovery_min_free_percent",
                    "recovery_limit_sizing",
                    "recovery_limit_proposal_share_percent",
                },
            ),
        )

    def submission(self, operation: str, values: Mapping[str, Any]) -> Document:
        scope = self.scope()
        if operation == PREVIEW:
            return RenameBatchPreviewRequest.model_validate(values).model_dump()
        request = RenameBatchExecuteRequest.model_validate(values)
        store.confirmed(self.factory, request.confirmation_id, request.keep_copies, scope)
        return request.model_dump()

    def preview(
        self, request: RenameBatchPreviewRequest, controls: BatchControls | None
    ) -> Document:
        if controls is None:
            return self.service.submit_operation_run(PREVIEW, request.model_dump())
        scope = self.scope()

        def progress(done: int, total: int, name: str) -> None:
            if controls.should_stop():
                raise _Stop
            controls.position_progress(done, total * 2, name)

        try:
            albums = preview_library(
                self.factory,
                naming_template=scope["settings"]["naming_template"],
                progress=progress,
                **(
                    {"selected": tuple(map(Path, request.selected_paths))}
                    if request.selected_paths is not None
                    else {}
                ),
            )
            return self.seal(albums, controls, scope, selected=request.selected_paths is not None)
        except _Stop:
            return {"stopped": True, "message": "The preview stopped before confirmation."}

    def _forecast(self, needs: list[tuple[int, int]]) -> Document:
        report = self.service._recovery_forecast(needs)
        files = sum(pair[0] for pair in needs)
        size = sum(pair[1] for pair in needs)
        if report is None:
            return dict(
                files=files, bytes=size, allowed=not files, headline="No song copies needed."
            )
        directory = self.service._settings().backup_directory
        if not directory:
            raise ValueError("Choose a recovery folder in Backups and Undo first.")
        root = Path(directory).expanduser().absolute()
        check = self.service._recovery_capacity(
            root, planned_file_count=files, planned_bytes=size, reserve=False
        )
        room = run_capacity.offer(root, check)
        return dict(
            files=files,
            bytes=size,
            raise_limits=room,
            allowed=bool(room)
            or (
                report["status"] in {"fits", "not_limited"}
                and check.allowed
                and size <= check.disk_free_bytes
            ),
            headline=report["headline"],
            first_exceeding=report.get("first_exceeding"),
        )

    def seal(
        self,
        albums: Sequence[LibraryAlbum],
        controls: BatchControls,
        scope: Document,
        *,
        selected: bool = False,
    ) -> Document:
        settings = self.service._settings()
        pages = []
        seen: set[Path] = set()
        copies: list[tuple[int, int]] = []
        normal: list[tuple[int, int]] = []
        mounts = PreviewMounts()
        for index, album in enumerate(albums):
            if controls.should_stop():
                raise _Stop
            controls.position_progress(len(albums) + index, 2 * len(albums), album.name)
            page = _page(album, controls.run_id, seen, mounts)
            pages.append(page)
            if album.status == "move" and album.preview:
                plan = album.preview.plan
                need = (plan.file_count, plan.backup_bytes)
                copies.append(need)
                normal.append(need if page["move"] is None else (0, 0))
        recovery = self._forecast(normal)
        size = sum(page["read_bytes"] for page in pages)
        speed = store.last_speed(self.factory, store.digest(store.encode(scope["roots"])))
        summary = dict(
            **({"selected_albums": True} if selected else {}),
            read_bytes=size,
            estimate_seconds=ceil(size / speed) if speed and size else None,
            albums=_counts(Counter(album.status for album in albums)),
            songs=_counts(Counter(song.status for album in albums for song in album.songs)),
            playlist_count=len(seen),
            approvals_reopened=sum(
                song.reopens_approval
                for album in albums
                for song in album.songs
                if song.status == "move"
            ),
            warning_count=sum(len(p["warnings"]) for p in pages),
            recovery=recovery,
            copy_recovery=recovery if normal == copies else self._forecast(copies),
            copy_albums=sum(1 for files, _ in normal if files),
            roots=[r[1] for r in scope["roots"]],
            naming_template=settings.naming_template,
            **move_warnings.preview_moves(
                settings,
                (
                    (song.source, song.target)
                    for album in albums
                    for song in album.songs
                    if song.status == "move"
                ),
            ),
        )
        if controls.should_stop():
            raise _Stop
        if self.scope() != scope:
            raise ValueError(store.STALE)
        result = store.save(
            self.factory, summary, scope, pages, settings.operation_run_retention_days
        )
        controls.position_progress(2 * len(albums), 2 * len(albums), "Preview ready")
        return result

    def items(self, request: RenameBatchItemsRequest) -> Document:
        key, kind = request.preview_id, request.kind
        rows: list[Document] = []
        total = 0
        with self.factory() as session:
            header = store.for_read(session, key)
            for index, (_, counts) in enumerate(header["pages"]):
                count = counts.get(kind, 0)
                start = total
                total += count
                if not count or total <= request.offset or len(rows) >= request.limit:
                    continue
                ((_, page),) = store.albums(session, key, header, index, index + 1)
                receipt = store.receipts(session, key, index, index + 1).get(index)
                operation, route, reason = receipt or (None, None, "")
                if operation and route:
                    reason = _outcome_note(store.phase_in(session, operation, route))
                if kind in {"playlists", "warnings"}:
                    selected = page[kind]
                else:
                    selected = [s for s in page["songs"] if kind == "all" or s["status"] == kind]
                offset = max(0, request.offset - start)
                for item in selected[offset : offset + request.limit - len(rows)]:
                    rows.append(
                        {
                            **item,
                            "album": page["name"],
                            "album_key": f"{key}/{index}",
                            "copy_reason": page["copy_reason"],
                            "operation_id": operation,
                            "route": route,
                            "reason": " ".join(filter(None, (reason, item["reason"]))),
                        }
                    )
        return dict(total=total, items=rows, offset=request.offset, limit=request.limit)

    def execute(
        self, request: RenameBatchExecuteRequest, controls: BatchControls | None
    ) -> Document:
        if controls is None:
            return self.service.submit_operation_run(EXECUTE, request.model_dump())
        return self._write(request, controls)

    def _write(self, request: RenameBatchExecuteRequest, controls: BatchControls) -> Document:
        scope = self.scope()
        epoch = self.service._writer_epoch()
        key, header = store.confirmed(
            self.factory, request.confirmation_id, request.keep_copies, scope, controls.run_id
        )
        total = header["summary"]["albums"]["move"]
        with self.factory() as session:
            known = store.receipts(session, key, 0, header["count"])
        if (
            getattr(controls, "segment", 1) > 1
            or getattr(controls, "resumed_from", None)
            or any(route == "move" for _, route, _ in known.values())
        ):
            recovered = core.MoveWithoutCopy(self.factory).recover_pending()
            if recovered.committed:
                # Recovery can finish the last album without another decorated write.
                # The follower reads both folders from the durable journal on its next scan.
                scanner = self.service.media_server_operations.navidrome
                if scanner is not None:
                    try:
                        scanner.follow_write()
                    except Exception:
                        logging.getLogger(__name__).warning(
                            "Navidrome could not be notified of recovered album moves."
                        )
        renamed = completed = failed = attempted = 0
        succeeded: set[str] = set()
        pause: Document = {}
        message = ""
        size = header["summary"]["read_bytes"]
        measured = read = skipped = 0
        seconds = 0.0
        # 0.9.8: the lines of the albums before this one in each shared playlist.
        earlier: dict[Path, list[PlaylistEntryChange]] = {}

        def progress(current: str) -> None:
            update = getattr(controls, "file_read_progress", None)
            done = completed + failed
            if update is None:
                controls.position_progress(done, total, current, pace_done=attempted)
                return
            position = dict(done=done, total=total, bytes_read=read, bytes_total=size)
            if measured and seconds:
                position.update(
                    bytes_per_second=max(1, round(measured / seconds)),
                    eta_seconds=ceil(max(0, size - read - skipped) * seconds / measured),
                )
            update(position, current)

        for start in range(0, header["count"], 64):
            # Take no SQLite read transaction into filesystem or server operations.
            with self.factory() as session:
                batch = list(
                    store.albums(session, key, header, start, min(header["count"], start + 64))
                )
            for index, page in batch:
                if page["status"] != "move":
                    continue
                prior = known.get(index)
                paths = [Path(song["source"]) for song in page["songs"]]
                progress(f"{page['name']} · {paths[0].name}")
                if prior is None and controls.should_stop():
                    break
                if epoch is None or self.service._writer_epoch() != epoch or self.scope() != scope:
                    raise ValueError(store.STALE)
                shared = [
                    SharedPlaylist.from_document(item) for item in page.get("shared_playlists", ())
                ]
                try:
                    started = time.monotonic()
                    if prior is None:
                        with run_capacity.allowed_for_run(
                            header["summary"][
                                "copy_recovery" if request.keep_copies else "recovery"
                            ].get("raise_limits")
                        ):
                            prior = self._attempt(
                                page,
                                key,
                                index,
                                paths,
                                request.keep_copies,
                                scope,
                                succeeded,
                                epoch,
                                shared=shared,
                                earlier={item.path: earlier.get(item.path, []) for item in shared},
                            )
                        attempted += 1
                    op, route, reason = prior
                    if op is not None:
                        reason = self._outcome(op, route, recover=index in known)
                    if reason:
                        skipped += page["read_bytes"]
                        failed += 1
                        message = reason
                    else:
                        read += page["read_bytes"]
                        if index not in known:
                            measured += page["read_bytes"]
                            seconds += time.monotonic() - started
                        completed += 1
                        renamed += page["counts"]["move"]
                        succeeded.update(str(p) for p in paths)
                except _Wait as wait:
                    message = str(wait)
                    pause = dict(paused=True, stop_reason=wait.reason)
                    if wait.reason == "source_unreachable":
                        roots = volume_roots([*paths, Path(scope["settings"]["backup_directory"])])
                        pause["unreachable"] = {"roots": [str(root) for root in roots]}
                    break
                finally:
                    for item in shared:
                        earlier.setdefault(item.path, []).extend(item.entries)
            if pause or controls.should_stop():
                break
        remaining = total - completed - failed
        progress(message or "Rename")
        stopped = remaining > 0 and not pause
        songs = "song" if renamed == 1 else "songs"
        albums = "album" if completed == 1 else "albums"
        return dict(
            preview_id=key,
            storage=store.digest(store.encode(scope["roots"])),
            keep_copies=request.keep_copies,
            bytes_per_second=max(1, round(measured / seconds)) if measured and seconds else None,
            renamed_count=renamed,
            completed_albums=completed,
            failed_albums=failed,
            remaining_albums=remaining,
            stopped=stopped,
            cancelled=stopped and getattr(controls, "control", None) == "cancel",
            message=message or f"Renamed {renamed:,} {songs} in {completed:,} {albums}.",
            **pause,
        )

    def _attempt(
        self,
        page: Document,
        key: str,
        index: int,
        paths: list[Path],
        copies: bool,
        scope: Document,
        succeeded: set[str],
        epoch: tuple[str, int],
        *,
        shared: list[SharedPlaylist],
        earlier: dict[Path, list[PlaylistEntryChange]],
    ) -> tuple[str | None, str, str]:
        move = None if copies else page["move"]
        route = "copy" if move is None else "move"

        def link(session: Session, op: str) -> None:
            if self.service._writer_epoch() != epoch or not self.service.derived_writes_allowed():
                raise ValueError("The Library writer is no longer available.")
            if move is None:
                store.link(
                    session,
                    key,
                    index,
                    op,
                    route,
                    reviewed_plan_id=page["plan_id"],
                    execution_plan_id=preview.plan.plan_id,
                )
            else:
                store.link(session, key, index, op, route)

        error = ""
        backup = Path(scope["settings"]["backup_directory"])
        places = paths if move else [*paths, backup]
        try:
            if not succeeded.issuperset(page["requires"]):
                raise FilenameRenameError(
                    "An earlier album did not free this folder. Preview again."
                )
            if not recovery_availability.accessible(places):
                raise _Wait("source_unreachable", "Reconnect the drive and choose Continue.")
            preview = recheck_album(
                self.factory,
                paths,
                naming_template=scope["settings"]["naming_template"],
                digest=page["digest"],
                for_copy=move is None,
                expected_plan_id=page["plan_id"],
                voter_changes=page["voter_changes"],
                shared_playlists=shared,
                earlier=earlier,
            )
            if self.scope() != scope:
                raise FilenameRenameError(store.STALE)
            if move is None:
                capacity = self.service._recovery_capacity(
                    backup,
                    planned_file_count=preview.plan.file_count,
                    planned_bytes=preview.plan.backup_bytes,
                    reserve=False,
                )
                if not capacity.allowed:
                    raise _Wait("fill_storage", "Check Backups and Undo, then choose Continue.")
            self.service._rename_album(preview, move, link)
        except (OSError, ValueError, FilenameRenameError) as exc:
            error = str(exc) or "The album did not pass the checks."
        with self.factory() as session:
            receipt = store.receipts(session, key, index, index + 1).get(index)
        if receipt:
            return receipt
        if not error:
            raise ValueError("Missing Rename receipt. Check Recovery attention before continuing.")
        if not recovery_availability.accessible(places, again=True):
            raise _Wait("source_unreachable", "Reconnect the drive and choose Continue.")
        with self.factory.begin() as session:
            store.link(session, key, index, None, "held", error)
        return None, "held", error

    def _outcome(self, op: str, route: str, *, recover: bool) -> str:
        phase = store.phase(self.factory, op, route)
        if (
            route == "copy"
            and recover
            and not recovery_availability.is_running(op)
            and phase not in {"COMMITTED", "ROLLED_BACK", "RECOVERY_REQUIRED"}
        ):
            recover_interrupted_filename_playlists(self.factory, only=op)
            phase = store.phase(self.factory, op, route)
        if phase == "COMMITTED":
            if route == "copy":
                extras = FolderRestService(self.factory).outcomes([op]).get(op)
                if extras and extras.waiting:
                    raise _Wait("source_unreachable", extras.message)
            return ""
        if phase in {"ROLLED_BACK", "RECOVERY_REQUIRED", "KEPT"}:
            return _outcome_note(phase)
        raise _Wait("source_unreachable", _outcome_note(phase))
