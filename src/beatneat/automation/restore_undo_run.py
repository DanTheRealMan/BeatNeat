"""0.9.10: the confirmed Undo of a restore, unit by unit (planned by ``automation/restore_undo``).

Each unit first gives its kept copies back what the restore took from them, then moves its songs to
the recovery folder. Songs that share a gift are one unit: they leave together or not at all.

**When a step fails.** What happened is read from the files and the journal, never assumed:

* every song of the unit is still at its path (one that left is put back first): what was given is
  taken away again, and the songs stay;
* a song left, but its record could not be finished: nothing is taken away. The durable intent
  lets the next start finish the move, and the Undo stops there and says so;
* a song could not be put back: the kept copy keeps everything, and the result names it.

So a rating, a play or a tag is never taken from the only copy that can still hold it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast
from uuid import uuid4

from beatneat.application.companion_files import path_present
from beatneat.application.companion_removal import recycle_orphan
from beatneat.application.duplicate_recycle import same_physical_file
from beatneat.application.metadata_mutation import capture_file_identity, receipt_from_event
from beatneat.application.mutation_plan import PathIdentity, SourceIdentity
from beatneat.application.removal_playlists import RemovalPlaylistBatch
from beatneat.application.tool_run_activity import record_summary
from beatneat.automation.isolated_writes import check_unread_moves
from beatneat.automation.restore_undo import (
    _CARRY_KEYS,
    _MERGED_WRITE,
    _REMOVAL_LIMIT,
    _WRITTEN,
    ACTIVITY_TOOL,
    EXECUTE_OPERATION,
    PUT_BACK_KEY,
    REFUSALS,
    RUN_KEY,
    UNDO_KEY,
    UndoMove,
    _chunks,
    _File,
    _part,
    _Plan,
    _RatingGift,
    _stat,
    _TagGift,
    _text,
    give_back_run_id,
    undo_moves,
    unfinished_text,
)
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.repositories import normalize_path as _key

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

UNFINISHED: Final = (
    "The file left the Library, but BeatNeat could not finish its record. It finishes at the next "
    "start of BeatNeat, or of the background server when the server does the writing."
)
_KEPT_ALL: Final = "The kept copy keeps the ratings, plays and tags it got back."

# What became of one song: it left; it left without a finished record; its file is gone and no
# record says why; it is still at its path.
_MOVED, _PENDING, _GONE, _STAYS = "moved", "unfinished", "gone", "stays"


def _count(count: int, noun: str) -> str:
    return f"{count:,} {noun}{'' if count == 1 else 's'}"


def _message(error: Exception) -> str:
    return str(error) or type(error).__name__


def undo_result(
    run_id: str,
    *,
    status: str,
    elapsed_seconds: float,
    moved: Sequence[Mapping[str, Any]] = (),
    companions: Sequence[Mapping[str, Any]] = (),
    unfinished: Sequence[Mapping[str, Any]] = (),
    failed: Sequence[Mapping[str, Any]] = (),
    refused: Sequence[Mapping[str, Any]] = (),
    remaining: int = 0,
    gave_back: Sequence[Mapping[str, Any]] = (),
    problems: Sequence[str] = (),
    plex: Mapping[str, Any] | None = None,
    activity_id: str | None = None,
) -> dict[str, Any]:
    """The result of an Undo, finished, stopped or failed."""

    # Companion files have journal entries of their own: a restore names them with the songs.
    operations = [str(item["operation_id"]) for item in (*moved, *companions)]
    return {
        "status": status,
        "restore_run_id": run_id,
        "operation_ids": operations,
        "moved_to_recovery": list(moved),
        "moved_count": len(moved),
        "companions_moved": list(companions),
        "unfinished": list(unfinished),
        "unfinished_count": len(unfinished),
        "failed": list(failed),
        "failed_count": len(failed),
        "refused": list(refused),
        "remaining_count": remaining,
        "gave_back": list(gave_back),
        "problems": list(problems),
        "plex_rescan": (plex or {}).get("plex_rescan"),
        "plex_sync": (plex or {}).get("plex_sync"),
        "activity_id": activity_id,
        "undo": {
            "available": bool(operations),
            "operation": "library.recovery.restore.execute",
            "operation_ids": operations,
            "note": "Restore these files again from the recovery folder.",
        },
        "elapsed_seconds": round(elapsed_seconds, 3),
    }


@dataclass(slots=True)
class _Given:
    """What the kept copies of one unit got back, in the order it was given."""

    # Each write of a file: the journaled write it repeats, and its own id.
    writes: list[tuple[_TagGift, str]] = field(default_factory=list)
    # Each rating carry's new id, with its own write of the rating frames.
    carries: list[tuple[str, str | None]] = field(default_factory=list)
    # Each old carry's new id.
    now: dict[str, str] = field(default_factory=dict)
    documents: list[dict[str, Any]] = field(default_factory=list)

    def write_of(self, operation_id: str) -> str | None:
        return next((new for gift, new in self.writes if gift.operation_id == operation_id), None)


class UndoRun:
    """One confirmed Undo (see the module)."""

    def __init__(
        self,
        service: AutomationService,
        plan: _Plan,
        progress: Callable[[int, int, str], None] | None,
    ) -> None:
        self._service = service
        self._plan = plan
        self._progress = progress
        self._batch = RemovalPlaylistBatch(plan.playlists)
        self._total = len(plan.songs)
        self._undo_run_id = uuid4().hex
        self._kept = dict(plan.kept)
        self._retagged: list[str] = []
        # Songs that left a moment ago and are at their paths again.
        self._came_back: list[Path] = []
        self._plex: dict[str, Any] = {}
        self._activity_id: str | None = None
        self.stopped = False
        # A move without a finished record: nothing more is changed until the next start.
        self.halted = False
        self.moved: list[dict[str, Any]] = []
        self.unfinished: list[dict[str, Any]] = []
        self.failed: list[dict[str, Any]] = []
        self.gave_back: list[dict[str, Any]] = []
        self.problems: list[str] = []
        self.companions_moved: list[dict[str, Any]] = []

    def run(self, is_cancelled: Callable[[], bool] | None) -> None:
        """Every unit, then the companion files, Plex and one Activity row."""

        for unit in self._plan.units:
            if is_cancelled is not None and is_cancelled():
                self.stopped = True
            if self.stopped or self.halted:
                break
            self._unit(unit, is_cancelled)
        # The songs are settled. A failure from here on is told, and never hides their outcome.
        for step in (
            self._remove_companions,
            lambda: self._synchronize(is_cancelled),
            self._record_activity,
        ):
            try:
                step()
            except Exception as exc:
                self.problems.append(f"The Undo could not finish everything. {_message(exc)}")

    def result(self, elapsed_seconds: float) -> dict[str, Any]:
        done = len(self.moved) + len(self.unfinished) + len(self.failed)
        return undo_result(
            self._plan.run_id,
            status=(
                "stopped"
                if self.stopped
                else "completed"
                if not self.failed and not self.unfinished
                else "partial"
                if self.moved or self.unfinished
                else "failed"
            ),
            moved=self.moved,
            companions=self.companions_moved,
            unfinished=self.unfinished,
            failed=self.failed,
            refused=[item.document() for item in self._plan.files if not item.undoable],
            remaining=self._total - done,
            gave_back=self.gave_back,
            problems=self.problems,
            plex=self._plex,
            activity_id=self._activity_id,
            elapsed_seconds=elapsed_seconds,
        )

    def _fail(self, song: _File, message: str) -> None:
        self.failed.append({**song.document(), "message": message})

    # One unit.

    def _unit(self, songs: Sequence[_File], is_cancelled: Callable[[], bool] | None) -> None:
        tags, ratings = self._plan.gifts_of(songs)
        if not ratings and not tags:
            for chunk in _chunks(songs, _REMOVAL_LIMIT):
                self._move(chunk, {}, is_cancelled)
                if self.stopped or self.halted:
                    return
            return
        given = _Given()
        try:
            self._give(songs, tags, ratings, given)
        except Exception as exc:
            self._take_again(songs, given)
            for song in songs:
                self._fail(song, f"The kept copy could not get everything back. {_message(exc)}")
            return
        # The songs of one unit share what was given: a Stop waits for them all.
        if self._leave_together(songs, given.now):
            self.gave_back.extend(given.documents)
            self._retagged.extend(str(gift.plan.path) for gift in tags.values())
        else:
            self._take_again(songs, given)

    def _leave_together(self, songs: Sequence[_File], now: Mapping[str, str]) -> bool:
        """Move the songs one by one; whether the kept copies keep what they got.

        False only when every song is at its path: none left, or each that left was put back."""

        playlists = self._batch.snapshots()
        left: list[_File] = []
        gone = False
        stays: tuple[_File, str] | None = None
        for song in songs:
            if (reason := self._not_ready(song)) is not None:
                stays = song, reason
                break
        for song in songs if stays is None else ():
            became, message = self._leave([song], now, None)[song.restore_id]
            if became == _STAYS:
                stays = song, message
                break
            if became == _PENDING:
                return True
            gone = gone or became == _GONE
            left.append(song)
        if stays is None:
            return True
        back = [] if gone else [song for song in reversed(left) if self._put_back(song)]
        returned = {song.restore_id for song in back}
        self.moved = [item for item in self.moved if item["restore_operation_id"] not in returned]
        if back:
            self._batch.put_back(playlists)
        settled = {song.restore_id for song in left} - returned
        for song in songs:
            if song.restore_id not in settled:
                self._fail(song, stays[1] if song is stays[0] else REFUSALS["belongs_together"])
        if settled:
            self.problems.append(
                f"{stays[0].path.name}: it could not leave with the other songs that share its "
                f"ratings or tags. {_KEPT_ALL}"
            )
        return bool(settled)

    def _put_back(self, song: _File) -> bool:
        """Restore a song this unit moved a moment ago; whether it is at its path again."""

        entry = next(item for item in self.moved if item["restore_operation_id"] == song.restore_id)
        try:
            self._service.restore_duplicate(
                str(entry["operation_id"]),
                _context={PUT_BACK_KEY: song.restore_id},
                _plex_run=self._undo_run_id,
            )
            self._came_back.append(song.path)
        except Exception as exc:
            back = self._at_its_path(song)
            self.problems.append(
                f"{song.path.name}: it is back in the Library, but its record is not finished. "
                f"It finishes at the next start of BeatNeat. {_message(exc)}"
                if back
                else f"{song.path.name}: it could not be put back into the Library. It is in the "
                f"recovery folder. {_message(exc)}"
            )
            return back
        return self._at_its_path(song)

    @staticmethod
    def _at_its_path(song: _File) -> bool:
        found = _stat(song.path)
        return found is not None and found[0] == cast(PathIdentity, song.identity).size_bytes

    # What the kept copies get.

    def _give(
        self,
        songs: Sequence[_File],
        tags: Mapping[str, _TagGift],
        ratings: Mapping[str, _RatingGift],
        given: _Given,
    ) -> None:
        """Write the tags again, then the ratings, oldest first. Raises when anything is not
        given back whole; ``given`` then holds what was."""

        for turn in sorted({gift.turn for gift in tags.values()}):
            self._write([gift for gift in tags.values() if gift.turn == turn], given)
        for key, gift in tags.items():
            written = cast(str, given.write_of(key))
            same = self._same_bytes(gift, written)
            if gift.carry_id is None:
                given.now[key] = written
            given.documents.append({**gift.document(), "byte_identical": same})
        self._follow([gift.plan.path for gift in tags.values()], songs)
        for carry_id, rating in sorted(ratings.items(), key=lambda item: item[1].order()):
            given.now[carry_id] = self._give_rating(carry_id, rating, tags, given)
            given.documents.append({**rating.document(), "what": "ratings"})

    def _follow(self, paths: Sequence[Path], songs: Sequence[_File]) -> None:
        """After writes of kept copies: their dates now, also where one is a song that leaves."""

        written = {_key(path): path for path in paths}
        for key, path in written.items():
            found = _stat(path)
            if key in self._kept and found is not None:
                self._kept[key] = found
        for song in songs:
            if _key(song.path) in written:
                song.identity = capture_file_identity(song.path)

    def _write(self, gifts: Sequence[_TagGift], given: _Given) -> None:
        """One write for each of these kept copies."""

        for gift in gifts:
            if gift.turn:  # it starts from what the write before it left
                self._start_here(gift)
        check_unread_moves(self._service, [gift.plan for gift in gifts if gift.carry_id is None])
        try:
            outcome = (
                self._service._duplicate_copies()
                ._writer()
                .write_isolating(
                    [gift.plan for gift in gifts],
                    self._plan.recovery_root,
                    self._service._settings(),
                    None,
                    reviewed_sources={_key(gift.plan.path): gift.source for gift in gifts},
                )
            )
        except Exception:
            given.writes.extend(
                (gift, operation)
                for gift in gifts
                if (operation := self._written_anyway(gift)) is not None
            )
            raise
        done = {
            _key(Path(str(entry.get("source") or entry.get("path")))): str(
                entry.get("operation_id") or ""
            )
            for entry in cast(list[dict[str, Any]], outcome.written["files"])
        }
        wrote = [(gift, done.get(_key(gift.plan.path))) for gift in gifts]
        given.writes.extend((gift, operation) for gift, operation in wrote if operation)
        if any(not operation for _gift, operation in wrote):
            left = [*outcome.not_written, *outcome.failed_files]
            message = str(left[0].get("message") or "") if left else ""
            raise ValueError(message or "Its tags could not be written.")

    @staticmethod
    def _start_here(gift: _TagGift) -> None:
        """Bind a later write to the file as the write before it left it, byte for byte."""

        found = capture_file_identity(gift.plan.path)
        if (found.size_bytes, found.sha256_hex) != (
            gift.source.size_bytes,
            gift.source.sha256_hex,
        ):
            raise ValueError("Its tags could not be written again exactly.")
        gift.source = SourceIdentity(
            gift.plan.path, found.size_bytes, found.modified_time_ns, found.sha256_hex
        )
        gift.plan = replace(gift.plan, modified_time_ns=found.modified_time_ns)

    def _written_anyway(self, gift: _TagGift) -> str | None:
        """The committed write of ``gift`` when its writer failed after it."""

        found = capture_file_identity(gift.plan.path)
        now = found.size_bytes, found.sha256_hex
        if now == (gift.source.size_bytes, gift.source.sha256_hex):
            return None
        store = FileTransactionEventStore(self._service.session_factory)
        for event in reversed(
            store.committed_writes_from(gift.source.size_bytes, gift.source.sha256_hex)
        ):
            if (
                event.operation_id != gift.operation_id
                and (event.after.size_bytes, event.after.sha256) == now
                and _key(Path(event.after.path)) == _key(gift.plan.path)
            ):
                return event.operation_id
        return None

    def _same_bytes(self, gift: _TagGift, operation_id: str) -> bool:
        events = FileTransactionEventStore(self._service.session_factory).load_transaction(
            operation_id
        )
        written = next((event for event in reversed(events) if event.event_type in _WRITTEN), None)
        if written is None:
            return False
        after = receipt_from_event(written, verify_current_files=False).after
        return (after.size_bytes, after.sha256_hex) == (
            gift.receipt.after.size_bytes,
            gift.receipt.after.sha256_hex,
        )

    def _give_rating(
        self,
        carry_id: str,
        gift: _RatingGift,
        tags: Mapping[str, _TagGift],
        given: _Given,
    ) -> str:
        from beatneat.automation.duplicate_user_data_operations import (
            DuplicateUserDataOperations,
            TargetCarry,
            frames_backup_retained,
        )

        song = gift.song
        started: Mapping[str, Any] = (
            gift.entry.started
            if gift.entry is not None
            else {
                "group_id": "" if song is None else song.link("duplicate_group_id"),
                "target_reason": "restore_undo",
                "removed": [] if song is None else [{"path": str(song.path)}],
            }
        )
        removed = [
            dict(item)
            for item in started.get("removed") or []
            if isinstance(item, Mapping) and item.get("path")
        ]
        self._hold_now(removed)
        merged = bool(started.get("merged_with_metadata_carry"))
        frames = next(
            (
                cast(str, given.write_of(key))
                for key, item in tags.items()
                if item.carry_id == carry_id
            ),
            gift.frames_written,
        )
        tag_write = _text(started.get(_MERGED_WRITE))
        carry = TargetCarry(
            group_id=str(started.get("group_id") or ""),
            target_path=gift.scope,
            target_reason=str(started.get("target_reason") or ""),
            removed=[str(item["path"]) for item in removed],
            plex_plan=gift.plan,
            merged_with_metadata_carry=merged,
            metadata_carry_operation_id=(
                None if tag_write is None else given.write_of(tag_write) or gift.tag_write
            ),
            write_operation_id=frames,
            write_backup_retained=(
                None if frames is None else frames_backup_retained(self._service._settings())
            ),
        )
        try:
            result = DuplicateUserDataOperations(self._service).apply(
                carry,
                run_id=give_back_run_id(self._plan.run_id),
                origin="restore_undo",
                frames_written=True if frames is not None or merged else None,
                context={
                    "given_back_from": carry_id,
                    RUN_KEY: self._plan.run_id,
                    # What the removed copies hold, and the frames written with them.
                    "removed": removed,
                    "frames": started.get("frames"),
                    "file_target": started.get("file_target"),
                    **({"plex_target": gift.current.document()} if gift.current else {}),
                },
            )
        except Exception:
            self.problems.append(
                f"{Path(gift.scope).name}: BeatNeat can't tell whether Plex took its rating and "
                "plays. Check them in Plex."
            )
            raise
        new_id = str(result["carry_id"])
        given.carries.append((new_id, frames))
        if result["state"] != "CARRIED":
            raise ValueError(
                "Plex did not take every rating, play or tag. "
                + ", ".join(str(item) for item in result["failures"])
            )
        return new_id

    def _hold_now(self, removed: list[dict[str, Any]]) -> None:
        """The carry's record names what each song's Plex item holds as it leaves."""

        now = {_key(song.path): song.holds() for song in self._plan.songs}
        for item in removed:
            data = now.get(_key(Path(str(item["path"]))))
            if data is not None:
                item["plex"] = data.document()

    def _take_again(self, songs: Sequence[_File], given: _Given) -> None:
        """The songs stay: the kept copies return to what they were before this Undo, the newest
        step first. Nothing is taken while a song of the unit is not at its path."""

        if not given.writes and not given.carries:
            return
        if not all(self._at_its_path(song) for song in songs):
            self.problems.append(
                f"{songs[0].path.name}: a song that shares its ratings or tags is no longer at "
                f"its path. {_KEPT_ALL}"
            )
            return
        writes = [operation for _gift, operation in given.writes]
        try:
            for carry_id, frames in reversed(given.carries):
                while frames in writes and writes[-1] != frames:
                    self._take_write(writes.pop())
                self._take_carry(carry_id)
                if frames in writes:
                    writes.remove(frames)
            while writes:
                self._take_write(writes.pop())
            self._follow([gift.plan.path for gift, _operation in given.writes], songs)
        except Exception as exc:
            self.problems.append(
                "What was given back to a kept copy could not all be taken away again. "
                f"{_message(exc)}"
            )

    def _take_carry(self, carry_id: str) -> None:
        from beatneat.automation.duplicate_user_data_operations import DuplicateUserDataOperations

        for result in DuplicateUserDataOperations(self._service).undo_entries([carry_id]):
            if result.get("result") == "undo_failed":
                self.problems.append(
                    f"{Path(str(result.get('target_path'))).name}: some ratings that were given "
                    "back could not be taken away again."
                )

    def _take_write(self, operation_id: str) -> None:
        outcome = self._service._duplicate_copies()._undo_carry(operation_id)
        if outcome.get("status") != "undone":
            self.problems.append(
                "Tags that were given back to a kept copy could not be taken away again. "
                f"{outcome.get('message')}"
            )

    # The songs.

    def _event_details(self, song: _File, now: Mapping[str, str]) -> dict[str, object]:
        """The removal's own duplicate context again, so the song can be restored again."""

        details: dict[str, object] = {
            key: value
            for key, value in song.details.items()
            if key.startswith("duplicate_")
            and value is not None
            and key not in {UNDO_KEY, *_CARRY_KEYS}
        }
        for name in _CARRY_KEYS:
            value = song.carries.get(name) or now.get(song.link(name) or "")
            if value is not None:
                details[name] = value
        if song.since_carry in now:
            details[_CARRY_KEYS[1]] = now[cast(str, song.since_carry)]
        if (holds := song.holds()) is not None:
            details["duplicate_user_data"] = {
                "file_frames": None,
                **_part(song.details, "duplicate_user_data"),
                "plex": holds.document(),
            }
        details[UNDO_KEY] = song.restore_id
        details["undone_restore_run_id"] = self._plan.run_id
        return details

    def _not_ready(self, song: _File) -> str | None:
        """Why the song can't leave now: it or its kept copy is not what the preview proved."""

        identity = cast(PathIdentity, song.identity)
        if _stat(song.path) != (identity.size_bytes, identity.modified_time_ns):
            return REFUSALS["changed"]
        if song.kept is not None:
            now = _stat(song.kept)
            if now is None or same_physical_file(song.kept, song.path):
                return REFUSALS["kept_copy_missing"]
            if now != self._kept.get(_key(song.kept)):
                return REFUSALS["kept_copy_not_current"]
        return None

    def _move(
        self,
        songs: Sequence[_File],
        now: Mapping[str, str],
        is_cancelled: Callable[[], bool] | None,
    ) -> None:
        """Move songs that share nothing: each one that can't leave stays alone."""

        ready: list[_File] = []
        for song in songs:
            if (reason := self._not_ready(song)) is not None:
                self._fail(song, reason)
            else:
                ready.append(song)
        outcomes = self._leave(ready, now, is_cancelled) if ready else {}
        for song in ready:
            became, message = outcomes.get(song.restore_id, ("", ""))
            if became == _STAYS:
                self._fail(song, message)

    def _leave(
        self,
        songs: Sequence[_File],
        now: Mapping[str, str],
        is_cancelled: Callable[[], bool] | None,
    ) -> dict[str, tuple[str, str]]:
        """Move the songs through the ordinary Library removal; what became of each it reached.

        A song that left or vanished is recorded here; one that stays is the caller's to tell."""

        paths = [song.path for song in songs]
        by_path = {_key(song.path): song for song in songs}
        offset = len(self.moved) + len(self.unfinished) + len(self.failed)

        def progress(done: int, _total: int) -> None:
            if self._progress is not None:
                self._progress(
                    min(offset + done, self._total),
                    self._total,
                    paths[min(done, len(paths)) - 1].name,
                )

        messages: dict[str, str] = {}
        result: Mapping[str, Any] = {}
        try:
            preview = self._service.preview_library_delete(
                paths,
                include_companions=False,
                include_playlist_files=False,
                _approved_playlists=self._batch,
            )
            result = self._service.execute_library_delete(
                paths,
                confirmation_id=str(preview["confirmation_id"]),
                successor_paths={song.path: song.kept for song in songs if song.kept is not None},
                event_details={song.path: self._event_details(song, now) for song in songs},
                rescan_plex=False,
                is_cancelled=is_cancelled,
                progress=progress,
                include_companions=False,
                expected_destinations={_key(path): "managed_recovery" for path in paths},
                expected_recovery_root=self._plan.recovery_root,
                include_playlist_files=False,
                _approved_playlists=self._batch,
            )
        except Exception as exc:
            messages = {song.restore_id: _message(exc) for song in songs}
        found: dict[str, tuple[str, str]] = {}
        for done in cast(list[dict[str, Any]], result.get("completed") or []):
            receipt = cast(dict[str, Any], done.get("receipt") or {})
            song = by_path[_key(Path(str(receipt["path"])))]
            self._moved(song, str(done.get("operation_id")), receipt.get("recovery_path"))
            found[song.restore_id] = _MOVED, ""
        for item in cast(list[dict[str, Any]], result.get("failed") or []):
            song = by_path[_key(Path(str(item["path"])))]
            messages[song.restore_id] = str(item.get("message"))
        unsettled = [song for song in songs if song.restore_id in messages]
        moves = self._journaled(unsettled)
        for song in unsettled:
            found[song.restore_id] = self._settle(song, moves, messages[song.restore_id])
        if any(became == _PENDING for became, _message_ in found.values()):
            self.halted = True
        elif result.get("stopped"):
            self.stopped = True
        return found

    def _moved(self, song: _File, operation_id: str, recovery_path: object) -> None:
        self.moved.append(
            {
                **song.document(),
                "operation_id": operation_id,
                "recovery_path": recovery_path,
            }
        )

    def _journaled(self, songs: Sequence[_File]) -> dict[str, UndoMove] | None:
        """The newest move the journal has for each song; None when it can't be read now."""

        if not songs:
            return {}
        try:
            with self._service.session_factory() as session:
                moves = undo_moves(session, {song.restore_id: song.path for song in songs})
        except Exception:
            return None
        return {move.restore_id: move for move in moves}

    def _settle(
        self, song: _File, moves: Mapping[str, UndoMove] | None, message: str
    ) -> tuple[str, str]:
        """What became of a song whose removal reported a failure: the file, then the journal."""

        try:
            if path_present(song.path):
                return _STAYS, message
        except OSError:
            pass  # it can't be seen now, so it can have left
        move = None if moves is None else moves.get(song.restore_id)
        if move is not None and move.state == "COMPLETED":
            self._moved(song, move.operation_id, move.recovery_path)
            return _MOVED, ""
        if moves is None or (move is not None and move.state == "STARTED"):
            where = None if move is None else move.recovery_path
            self.unfinished.append(
                {
                    **song.document(),
                    "operation_id": None if move is None else move.operation_id,
                    "recovery_path": where,
                    "message": " ".join(
                        [
                            unfinished_text(UNFINISHED, where),
                            *([_KEPT_ALL] if song.links() else []),
                            message,
                        ]
                    ).strip(),
                }
            )
            return _PENDING, message
        self._fail(song, REFUSALS["missing"])
        if song.links():
            self.problems.append(f"{song.path.name}: {REFUSALS['missing']} {_KEPT_ALL}")
        return _GONE, message

    # After the songs.

    def _remove_companions(self) -> None:
        """The restored companion files whose songs all left."""

        left = {_key(Path(str(item["path"]))) for item in self.moved}
        unfinished = {_key(Path(str(item["path"]))) for item in self.unfinished}
        journal = DuplicateRecoveryEventStore(self._service.session_factory)
        for item, removal in self._plan.companions:
            owners = {_key(owner) for owner in removal.owners}
            if owners & unfinished:
                self.problems.append(
                    f"{item.path.name}: it stays in the Library, because its song's record is not "
                    "finished."
                )
                continue
            if owners - left:
                if owners & left or not self.stopped:
                    self.problems.append(f"{item.path.name}: {REFUSALS['companion_in_use']}")
                continue
            try:
                result = recycle_orphan(
                    removal,
                    backup_root=self._plan.recovery_root,
                    journal=journal,
                    run_id=self._undo_run_id,
                    duplicate_run_id=_text(item.details.get("duplicate_run_id")),
                    duplicate_batch_run_id=_text(item.details.get("duplicate_batch_run_id")),
                )
            except Exception as exc:
                self.problems.append(f"{item.path.name}: {_message(exc)}")
                continue
            if "message" in result:
                self.problems.append(f"{item.path.name}: {result['message']}")
            else:
                self.companions_moved.append(
                    {**item.document(), "operation_id": result.get("operation_id")}
                )

    def _synchronize(self, is_cancelled: Callable[[], bool] | None) -> None:
        """Plex rescans the folders the songs left and reads the rewritten kept copies."""

        self._service._restored_songs().finish(
            self._undo_run_id,
            self._came_back,
            origin=EXECUTE_OPERATION,
            told=None if self._plan.synchronize_plex else True,
            patient=False,
        )
        settings = self._service._settings()
        left = [Path(str(item["path"])) for item in (*self.moved, *self.unfinished)]
        if not (self._plan.synchronize_plex and settings.plex_enabled and left):
            return
        self._plex["plex_rescan"] = self._service._plex_folder_rescan().run(
            left, kind="removed", origin=EXECUTE_OPERATION, is_cancelled=is_cancelled
        )
        kept = [path for path in dict.fromkeys(self._retagged) if _stat(Path(path)) is not None]
        if kept:
            try:
                self._plex["plex_sync"] = self._service._plex_check().resync_paths(
                    kept,
                    fields=None,
                    batch_size=settings.plex_check_resync_batch_size,
                    pause_seconds=settings.plex_check_resync_pause_seconds,
                    verify=False,
                    is_cancelled=is_cancelled,
                )
            except Exception as exc:  # the Undo stands; only its Plex sync did not run
                self._plex["plex_sync"] = {
                    "status": "failed",
                    "message": _message(exc),
                    "retry": {
                        "operation": "plex.check.resync.preview",
                        "arguments": {"paths": kept[:1_000]},
                    },
                }

    def _record_activity(self) -> None:
        """One plain Activity row for the whole Undo (each move has its own row as well)."""

        if not self.moved and not self.failed and not self.unfinished:
            return
        stay = _count(len(self.failed), "file")
        parts = [f"{_count(len(self.moved), 'file')} back in the recovery folder"]
        if self.unfinished:
            parts.append(
                f"{_count(len(self.unfinished), 'file')} moved, finished at the next start"
            )
        if self.failed:
            parts.append(f"{stay} left in the Library")
        left = len(self.moved) + len(self.unfinished)
        self._activity_id = record_summary(
            self._service.session_factory,
            tool=ACTIVITY_TOOL,
            title=(
                f"Undid the restore of {_count(left, 'file')}"
                if left
                else f"Could not undo the restore of {stay}"
            ),
            summary=", ".join(parts),
            entries=[
                *((str(item["path"]), "Back in the recovery folder") for item in self.moved),
                *((str(item["path"]), str(item["message"])) for item in self.unfinished),
                *((str(item["path"]), str(item["message"])) for item in self.failed),
            ],
        )


__all__ = ["UNFINISHED", "UndoRun", "undo_result"]
