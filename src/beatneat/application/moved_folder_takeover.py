"""Take over a music folder that moved: the songs keep everything BeatNeat knows of them.

One preview with one confirmation, a verified copy of the library database, and then one
transaction in the library database. No music file is opened for writing, moved or renamed. A
program that is stopped at any moment leaves either the old state or the finished takeover.

Only songs that ``moved_folder_compare`` showed to be the same are taken over. Each file is looked
at once more right before: one that changed since then is left out and named. The Undo is the same
work the other way round, as long as BeatNeat changed none of these songs at the new place.

The copy lies beside the library database like the ones before an update and before a restore
(``application/database_copies``). There is one for each takeover. The Undo is one transaction
too, so it makes no second one while the first is there.

The transaction can take a minute. It says what it does all the time (``moved_folder_steps``), and
every other write hears at once why it has to wait (``WriterLease.long_write``).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import socket
import stat
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass
from itertools import batched
from pathlib import Path
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from beatneat.application.check_steps import CheckStopped
from beatneat.application.database_copies import (
    before_move,
    before_move_undo,
    clear_unfinished_copy,
)
from beatneat.application.database_maintenance import (
    BackupDestination,
    DatabaseBackupCancelled,
    DatabaseMaintenanceService,
)
from beatneat.application.gui_yield import giving_way, release_pausing
from beatneat.application.moved_folder_compare import Progress
from beatneat.application.moved_folder_listing import look_at_old_place
from beatneat.application.moved_folder_steps import (
    CHECKING_COPY,
    COPYING,
    LOOKING,
    RETURNING,
    TAKING,
    Steps,
    expected_seconds,
)
from beatneat.application.moved_folder_values import (
    Rewriter,
    RootChange,
    SettingChange,
    carry_unsupported,
    give_roots_back,
    rewrite_rows,
    root_changes,
    save_roots,
    save_settings,
    setting_changes,
)
from beatneat.application.run_names import run_kind
from beatneat.application.volume_reachability import volume_answers, volume_root
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import ABSENT_AT_SCAN_REASONS
from beatneat.db.moved_folder_rows import (
    Moving,
    Occupant,
    carry_songs,
    clear_up,
    forget_absence,
    free_places,
    mark_absent,
    occupants,
    put_back_occupants,
    restate_approvals,
    small_when_done,
)
from beatneat.db.moved_folders import (
    FolderMove,
    MoveSong,
    choices_of,
    find_move,
    inside,
    mark_taken,
    now_text,
    old_keys,
    save_songs,
    save_state,
    songs_of,
    taken_songs,
    writing,
)
from beatneat.db.moved_undos import undos_lost_by
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.db.writer_lease import LongWrite, started_lease
from beatneat.process_alive import program_still_runs

# Why every other write is refused while the songs get their place.
_WAIT: Final = "BeatNeat is changing where the songs of a moved music folder are."
_BEATS: Final = 50_000  # steps of SQLite between two signs of life
_LOOKING_LANES: Final = 16
_LOOKED_AT_ONCE: Final = 100  # songs
_NAMED: Final = 1_000
_CHANGED_SINCE: Final = "The file changed after the comparison."

# Songs of the Library at the old place that the comparison did not see as they are now, and songs
# that got choices of their own at the new place since.
_STALE: Final = text(f"""
    SELECT EXISTS(
        SELECT 1 FROM inventory_records AS song LEFT JOIN music_folder_move_songs AS seen
        ON seen.move=:move AND seen.inventory_record_id=song.id
        WHERE song.normalized_path>=:start AND song.normalized_path<:end AND (
            seen.move IS NULL OR seen.old_key<>song.normalized_path
            OR seen.old_size<>song.size_bytes OR seen.old_time<>song.modified_time_ns)
    ) OR EXISTS(
        SELECT 1 FROM music_folder_move_songs AS seen LEFT JOIN inventory_records AS song
        ON song.id=seen.inventory_record_id
        WHERE seen.move=:move AND (song.id IS NULL OR song.normalized_path<>seen.old_key)
    ) OR EXISTS(
        SELECT 1 FROM music_folder_move_songs AS seen JOIN inventory_records AS other
        ON other.normalized_path=seen.new_key
        WHERE seen.move=:move AND seen.outcome='same' AND {choices_of("other")}
    )
""")  # nosec B608 - fixed names
# Whether a song that was taken over is not at the new place any more as it was then.
_USED: Final = """
    FROM music_folder_move_songs AS was LEFT JOIN inventory_records AS song
    ON song.id=was.inventory_record_id
    WHERE was.move=:move AND was.taken=1 AND (
        song.id IS NULL OR song.normalized_path<>was.new_key
        OR song.size_bytes<>coalesce(was.new_size,was.old_size)
        OR song.modified_time_ns<>coalesce(was.new_time,was.old_time)
        OR (was.outcome='record' AND song.status<>'unavailable')
        OR (was.outcome='same' AND song.status='unavailable'
            AND coalesce(song.error_message,'') NOT IN (SELECT value FROM json_each(:absent))))
"""
_CHOSEN_AT_OLD: Final = text(f"""
    SELECT count(*) FROM music_folder_move_songs AS was JOIN inventory_records AS other
    ON other.normalized_path=was.old_key
    WHERE was.move=:move AND was.taken=1 AND {choices_of("other")}
""")  # nosec B608 - fixed names


# What goes on around the statements of a session (``_signs_of_life``).
Around = Callable[[Session], AbstractContextManager[None]]
# The long lists of a takeover, emptied a piece at a time at its end (``release_pausing``).
Large = list[list[Any] | dict[Any, Any]]


def _quietly(_session: Session) -> AbstractContextManager[None]:
    return nullcontext()


@contextmanager
def _signs_of_life(session: Session, stop: Callable[[], bool], steps: Steps) -> Iterator[None]:
    """Large statements take seconds. SQLite says meanwhile that it goes on, and Cancel ends one
    in the middle."""

    driver = session.connection().connection.dbapi_connection
    if driver is None:
        raise RuntimeError("The library database is not open.")

    def still_at_work() -> int:
        steps.beat()
        return int(stop())

    driver.set_progress_handler(still_at_work, _BEATS)
    try:
        yield
    except OperationalError:
        _check(stop)  # it was interrupted
        raise
    finally:
        driver.set_progress_handler(None, 0)


class MoveNotFound(ValueError):
    """No comparison or takeover has this ID."""


@dataclass(frozen=True, slots=True)
class _Plan:
    """What a takeover changes besides the songs."""

    move: FolderMove
    roots: tuple[RootChange, ...]
    settings: tuple[SettingChange, ...]
    document: dict[str, Any]


class FolderTakeover:
    """Preview, take over and undo (see the module)."""

    def __init__(
        self,
        sessions: SessionFactory,
        settings: UserSettings,
        *,
        database_path: Path,
        data_dir: Path,
        may_write: Callable[[Session], bool] = lambda _session: True,
        answers: Callable[[Path], bool] = volume_answers,
        own_run: str | None = None,
    ) -> None:
        self._sessions = sessions
        self._settings = settings
        self._maintenance = DatabaseMaintenanceService(database_path, data_dir)
        self._data_dir = data_dir
        self._may_write = may_write
        self._answers = answers
        self._own_run = own_run

    # ---- take over ------------------------------------------------------------------------------
    def preview(self, move_id: str, *, old_folder_is_gone: bool = False) -> dict[str, Any]:
        """What would change, why it can't be done yet, and the confirmation for exactly this."""

        return self._plan(move_id, old_folder_is_gone).document

    def _plan(self, move_id: str, old_folder_is_gone: bool, around: Around = _quietly) -> _Plan:
        move = self._move(move_id)
        if move.state in ("taken", "undone"):
            raise ValueError("This folder was taken over already. Compare the folders again.")
        found = move.document
        counts: Mapping[str, int] = found.get("counts", {})
        old_place = str(found.get("old_place"))
        blockers: list[str] = []
        if move.state != "compared":
            blockers.append("Not all songs were compared yet. Continue the comparison.")
        else:
            old_place, still = self._old_place(move, around)
            # "same_folder" is fine: one folder under two names, such as a drive letter and its
            # network path. The songs are at the old name because they are at the new one.
            if old_place == "still_there" and not still:
                from beatneat.ui.messages_moved_folder import MOVED_STILL_HAS_SONGS

                blockers.append(MOVED_STILL_HAS_SONGS.text)
            elif old_place == "still_there":
                blockers.append(
                    f"The old folder still has {still:,} of the songs. This is a copy, not a move. "
                    "Remove or rename the old folder, then compare again."
                )
            if old_place in ("unsure", "out_of_reach") and not old_folder_is_gone:
                blockers.append(
                    "The old folder can't be checked. Its drive may only be disconnected. Connect "
                    "it, or confirm that the old folder is gone for good."
                )
        if found.get("unreadable"):
            blockers.append(
                f"{found['unreadable']:,} folders or files in the new folder can't be read, so "
                "songs may be missing. Make them readable, then compare again."
            )
        if not counts.get("same"):
            blockers.append("No song could be shown to be the same.")
        start, end = inside(move.old_key)
        with self._sessions() as session, around(session):
            if move.state == "compared" and session.scalar(
                _STALE, {"move": move.id, "start": start, "end": end}
            ):
                blockers.append("The Library changed after the comparison. Compare again.")
            blockers.extend(self._unfinished(session, move))
            roots = tuple(root_changes(session, move))
            notes = follow_up_notes(session)
            lost = undos_lost_by(session, move)
        room = self._room(move)
        blockers.extend(_no_room(room))
        settings = setting_changes(self._settings, Rewriter(move.old_root, move.new_root))
        document = {
            "move_id": move.move_id,
            "old_folder": move.old_root,
            "new_folder": move.new_root,
            "old_place": old_place,
            "old_folder_is_gone": old_folder_is_gone,
            "songs": counts.get("same", 0),
            "removed_songs": counts.get("record", 0),
            "left_out": {
                name: counts.get(name, 0) for name in ("changed", "missing", "unproven", "claimed")
            },
            "extra": found.get("extra", 0),
            "links": found.get("links", 0),
            "saved_folders": [
                {"before": None if row.before is None else row.before["path"], "after": row.after}
                for row in roots
            ],
            "settings": [change._asdict() for change in settings],
            "elsewhere": elsewhere_notes(self._settings, move),
            "notes": notes,
            "blockers": blockers,
            "can_take_over": not blockers,
        }
        document["undos_lost"] = lost
        document["confirmation_id"] = (
            None if blockers else _digest({**document, "compared_at": move.compared_at})
        )
        # Not part of what is confirmed: the free space is another one every minute.
        document["backup"] = self._backup(move, room, made=False)
        document["seconds"] = _seconds(
            (LOOKING, COPYING, CHECKING_COPY, TAKING),
            counts.get("same", 0),
            room,
            self._records_there(move),
        )
        return _Plan(move, roots, settings, document)

    def take_over(
        self,
        move_id: str,
        confirmation_id: str,
        *,
        old_folder_is_gone: bool = False,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
    ) -> dict[str, Any]:
        """Do what the preview with this confirmation said. After an interruption call it again:
        a takeover that was finished is only reported."""

        stop = is_cancelled or (lambda: False)
        report = progress or (lambda _done, _total, _text: None)
        move = self._move(move_id)
        if move.state == "taken" and move.document.get("confirmation_id") == confirmation_id:
            return self._result(move)
        count = int(move.document.get("counts", {}).get("same", 0))
        expected = expected_seconds(
            (LOOKING, COPYING, CHECKING_COPY, TAKING),
            songs=count,
            size_bytes=self._room(move).required_bytes,
            there=self._records_there(move),
        )
        steps = Steps(report, count, expected)

        def around(session: Session) -> AbstractContextManager[None]:
            return _signs_of_life(session, stop, steps)

        steps.begin(LOOKING)
        plan = self._plan(move_id, old_folder_is_gone, around)
        if plan.document["confirmation_id"] != confirmation_id or not confirmation_id:
            raise ValueError(_first(plan.document["blockers"], "take over"))
        with self._sessions() as session, around(session):
            songs = songs_of(session, move.id)
        large: Large = [songs]
        try:
            self._take(plan, songs, stop, steps, large)
        finally:
            release_pausing(*large)
        return self._result(self._move(move_id))

    def _take(
        self,
        plan: _Plan,
        songs: Sequence[MoveSong],
        stop: Callable[[], bool],
        steps: Steps,
        large: Large,
    ) -> None:
        move = plan.move
        same = [song for song in giving_way(songs) if song.outcome == "same"]
        large.append(same)
        changed = self._changed_files(same, stop, steps)
        ready = [song for song in same if song.record_id not in changed]
        large.append(ready)
        if not ready:
            raise ValueError("Every song changed after the comparison. Compare the folders again.")
        with self._backed_up(move, stop, steps) as backup:
            self._still_away(move, stop, steps)
            steps.begin(TAKING)
            with self._changing(move, stop, steps) as session:
                self._recheck(session, plan, stop)
                document = self._carry(session, plan, songs, ready, changed, stop, large)
                document |= {
                    "backup": backup,
                    "confirmation_id": plan.document["confirmation_id"],
                }
                save_state(session, move.id, "taken", document, taken_at=now_text())

    @contextmanager
    def _changing(
        self, move: FolderMove, stop: Callable[[], bool], steps: Steps
    ) -> Iterator[Session]:
        """The one transaction. It shows that it goes on, Cancel ends it at any moment, and other
        writes are told to come back later."""

        with self._sessions() as session:
            lease = started_lease(session.get_bind().engine)
        waiting = (
            nullcontext(LongWrite(_WAIT, steps.seconds_left))
            if lease is None
            else lease.long_write(_WAIT, steps.seconds_left)
        )
        with (
            waiting as change,
            writing(self._sessions, self._may_write, small_when_done) as session,
        ):
            # Nothing is under way that has to save its own end. What comes now can wait.
            if found := self._unfinished(session, move):
                raise ValueError(found[0])
            change.begun()
            with _signs_of_life(session, stop, steps):
                yield session
                if lease is not None:
                    lease.keep_in(session.connection())
                session.flush()

    def _recheck(self, session: Session, plan: _Plan, stop: Callable[[], bool]) -> None:
        """Inside the transaction: nothing the preview was made of changed until now."""

        _check(stop)
        move = plan.move
        start, end = inside(move.old_key)
        now = find_move(session, move.move_id)
        if (
            now != move
            or session.scalar(_STALE, {"move": move.id, "start": start, "end": end})
            or tuple(root_changes(session, move)) != plan.roots
            or setting_changes(
                UserSettingsRepository(session).read(), Rewriter(move.old_root, move.new_root)
            )
            != plan.settings
        ):
            raise ValueError("Something changed after the preview. Look at the preview again.")

    def _carry(
        self,
        session: Session,
        plan: _Plan,
        songs: Sequence[MoveSong],
        ready: Sequence[MoveSong],
        changed: Mapping[int, str],
        stop: Callable[[], bool],
        large: Large,
    ) -> dict[str, Any]:
        move = plan.move
        left = [
            song._replace(outcome="changed", proof=None, reason=changed[song.record_id])
            for song in songs
            if song.record_id in changed
        ]
        save_songs(session, move.id, left)
        records = [song for song in songs if song.outcome == "record" and song.new_key]
        there = occupants(session, [str(song.new_key) for song in (*ready, *records)])
        # A removed song has no file that could show it belongs there more than another record.
        held = {row.key for row in there}
        records = [song for song in records if song.new_key not in held]
        taken = sorted((*ready, *records), key=lambda song: song.record_id)
        there = _in_the_way(there, ready)
        absent = _absent(session, [song.record_id for song in ready])
        moving = [_there(song) for song in giving_way(taken)]
        large.extend((taken, moving, there))
        free_places(session, there, moving, move_id=move.move_id)
        _check(stop)
        carry_songs(session, moving, move_id=move.move_id)
        _check(stop)
        forget_absence(session, list(absent))
        restate_approvals(session)
        clear_up(session)
        _check(stop)
        save_roots(session, plan.roots)
        kept = save_settings(session, plan.settings)
        paths: dict[str, str | None] = {song.old_key: None for song in giving_way(songs)}
        large.append(paths)
        paths.update((song.old_key, song.new_path) for song in giving_way(taken))
        rewrite_rows(session, Rewriter.of(move, paths, back=False))
        carry_unsupported(session, Rewriter.of(move, {}, back=False))
        by_key = {row.key: row for row in there}
        mark_taken(
            session,
            move.id,
            (
                (
                    song.record_id,
                    None if (row := by_key.get(str(song.new_key))) is None else row.record,
                    _before(absent.get(song.record_id), row),
                )
                for song in taken
            ),
        )
        _check(stop)
        named = [
            {"path": song.old_path, "reason": song.reason}
            for song in (*left, *(song for song in songs if song.record_id not in changed))
            if song.outcome not in ("same", "record")
        ]
        return {
            **move.document,
            "taken": len(ready),
            "removed_songs": len(records),
            "left_out": len(named),
            "left_out_songs": named[:_NAMED],
            "displaced": len(there),
            "old_folder_is_gone": plan.document["old_folder_is_gone"],
            "saved_folders": [row._asdict() for row in plan.roots],
            "settings": [row._asdict() for row in plan.settings if row.field not in kept],
            "elsewhere": plan.document["elsewhere"],
            "notes": plan.document["notes"],
        }

    # ---- Undo -----------------------------------------------------------------------------------
    def preview_undo(self, move_id: str) -> dict[str, Any]:
        """What an Undo puts back, and whether it still can."""

        return self._undo_plan(move_id)

    def _undo_plan(self, move_id: str, around: Around = _quietly) -> dict[str, Any]:

        move = self._move(move_id)
        _must_be_taken(move)
        with self._sessions() as session, around(session):
            blockers, used = self._undo_blockers(session, move)
        room, made = self._room(move), self._has_copy(move)
        blockers.extend([] if made else _no_room(room))
        document = {
            "move_id": move.move_id,
            "old_folder": move.old_root,
            "new_folder": move.new_root,
            "songs": move.document["taken"],
            "removed_songs": move.document["removed_songs"],
            "saved_folders": [
                {"before": row["after"], "after": row["before"] and row["before"]["path"]}
                for row in move.document["saved_folders"]
            ],
            "settings": [
                {"field": row["field"], "before": row["after"], "after": row["before"]}
                for row in move.document["settings"]
            ],
            "changed_songs": used,
            "blockers": blockers,
            "can_undo": not blockers,
        }
        document["confirmation_id"] = None if blockers else _digest({**document, "undo": True})
        document["backup"] = self._backup(move, room, made=made)
        document["seconds"] = _seconds(
            _undo_steps(made), document["songs"], room, move.document["displaced"]
        )
        return document

    def _undo_blockers(self, session: Session, move: FolderMove) -> tuple[list[str], list[str]]:
        used, chosen = _later_changes(session, move)
        named = session.scalars(
            text(f"SELECT was.new_path {_USED} ORDER BY was.new_path LIMIT 100"),  # nosec B608
            _used_values(move),
        ).all()
        blockers = self._unfinished(session, move)
        if used:
            blockers.append(
                f"{used:,} of these songs changed after the takeover. Undo those changes first."
            )
        if chosen:
            blockers.append(
                f"BeatNeat has newer choices for {chosen:,} of these songs at the old place."
            )
        return blockers, [str(path) for path in named]

    def undo(
        self,
        move_id: str,
        confirmation_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
    ) -> dict[str, Any]:
        """Give the songs their old place back. No music file is touched."""

        stop = is_cancelled or (lambda: False)
        report = progress or (lambda _done, _total, _text: None)
        move = self._move(move_id)
        if move.state == "undone":
            return self._result(move)
        _must_be_taken(move)
        total, made = int(move.document["taken"]), self._has_copy(move)
        expected = expected_seconds(
            _undo_steps(made),
            songs=total,
            size_bytes=self._room(move).required_bytes,
            there=move.document["displaced"],
        )
        steps = Steps(report, total, expected)
        steps.begin(_undo_steps(made)[0])
        preview = self._undo_plan(move_id, lambda session: _signs_of_life(session, stop, steps))
        if preview["confirmation_id"] != confirmation_id or not confirmation_id:
            raise ValueError(_first(preview["blockers"], "undo the takeover"))
        large: Large = []
        try:
            # The Undo is all or nothing: the copy from before the takeover is enough.
            with nullcontext() if made else self._backed_up(move, stop, steps) as backup:
                steps.begin(RETURNING)
                with self._changing(move, stop, steps) as session:
                    _check(stop)
                    if find_move(session, move_id) != move or self._undo_blockers(session, move)[0]:
                        raise ValueError(
                            "Something changed after the preview. Look at the preview again."
                        )
                    self._carry_back(session, move, stop, large)
                    save_state(session, move.id, "undone", move.document, undone_at=now_text())
        finally:
            release_pausing(*large)
        result = self._result(self._move(move_id))
        return result if backup is None else {**result, "backup": backup}

    def _carry_back(
        self, session: Session, move: FolderMove, stop: Callable[[], bool], large: Large
    ) -> None:
        songs = taken_songs(session, move.id)
        moving = [_back(song) for song, _occupant, _before in giving_way(songs)]
        now_there = occupants(session, [song.old_key for song, _occupant, _before in songs])
        large.extend((songs, moving, now_there))
        free_places(session, now_there, moving, move_id=move.move_id)
        _check(stop)
        carry_songs(session, moving, move_id=move.move_id)
        _check(stop)
        mark_absent(
            session,
            {song.record_id: before["song"] for song, _, before in songs if "song" in before},
        )
        put_back_occupants(
            session,
            [
                Occupant(int(record), str(song.new_key), before["path"], before["occupant"])
                for song, record, before in songs
                if record is not None
            ],
            (_there(song) for song, _occupant, _before in songs),
        )
        restate_approvals(session)
        clear_up(session)
        _check(stop)
        give_roots_back(
            session, [RootChange(row["before"], row["after"]) for row in _rows(move, "folders")]
        )
        save_settings(
            session,
            [
                SettingChange(row["field"], row["after"], row["before"])
                for row in _rows(move, "settings")
            ],
        )
        back: dict[str, str | None] = {
            str(song.new_key): song.old_path for song, _, _ in giving_way(songs)
        }
        large.append(back)
        rewrite_rows(session, Rewriter.of(move, back, back=True))
        carry_unsupported(session, Rewriter.of(move, {}, back=True))

    # ---- shared ---------------------------------------------------------------------------------
    def _move(self, move_id: str) -> FolderMove:
        with self._sessions() as session:
            move = find_move(session, move_id)
        if move is None:
            raise MoveNotFound("There is no comparison with this ID. Compare the folders first.")
        return move

    def _records_there(self, move: FolderMove) -> int:
        """How many records are below the new folder already, about."""

        start, end = inside(move.new_key)
        with self._sessions() as session:
            return int(
                session.scalar(
                    text(
                        "SELECT count(*) FROM inventory_records "
                        "WHERE normalized_path>=:start AND normalized_path<:end"
                    ),
                    {"start": start, "end": end},
                )
                or 0
            )

    def _old_place(self, move: FolderMove, around: Around) -> tuple[str, int]:
        state, _ = self._look(move, frozenset(), counting=False)
        if state != "still_there":
            return state, 0
        with self._sessions() as session, around(session):
            known = old_keys(session, move.id)
        return self._look(move, known)

    def _look(
        self,
        move: FolderMove,
        songs: frozenset[str],
        *,
        is_cancelled: Callable[[], bool] | None = None,
        counting: bool = True,
    ) -> tuple[str, int]:
        return look_at_old_place(
            Path(move.old_root),
            Path(move.new_root),
            songs,
            include_hidden=self._settings.scan_hidden_folders,
            is_cancelled=is_cancelled,
            answers=self._answers,
            counting=counting,
        )

    def _still_away(self, move: FolderMove, stop: Callable[[], bool], steps: Steps) -> None:
        """The copy of the database takes minutes, and the old drive can come back meanwhile.
        Asked before the change begins: a slow drive must not hold up what others write."""

        def waiting() -> bool:
            steps.beat()
            return stop()

        if self._look(move, frozenset(), is_cancelled=waiting, counting=False)[0] == "still_there":
            raise ValueError("Something changed after the preview. Look at the preview again.")

    def _unfinished(self, session: Session, move: FolderMove) -> list[str]:
        """Work that has paths in memory or in its plan. It has to end first."""

        found = []
        runs = [
            str(run.operation)
            for run in session.execute(
                text(
                    "SELECT operation, status, owner, owner_process_id FROM operation_runs "
                    "WHERE status IN ('queued','running','paused') AND run_id<>:own "
                    "AND operation<>'library.moved_folder.compare' ORDER BY operation"
                ),
                {"own": self._own_run or ""},
            )
            if run.status == "paused" or not _program_ended(run.owner, run.owner_process_id)
        ]
        if runs:
            titles = dict.fromkeys(run_kind(name).done_title for name in dict.fromkeys(runs))
            named = ", ".join(list(titles)[:3])
            found.append(
                f"Other jobs are running, waiting or paused ({named}). Let them finish or cancel "
                "them first."
            )
        if session.scalar(
            text("SELECT EXISTS(SELECT 1 FROM scan_jobs WHERE status IN ('queued','running'))")
        ):
            found.append("BeatNeat is looking for songs now. Let it finish or cancel it first.")
        if session.scalar(
            text("SELECT EXISTS(SELECT 1 FROM tranche_jobs WHERE status IN ('running','paused'))")
        ):
            found.append("A Full Auto job is running or paused. Let it finish first.")
        drives = [str(volume_root(place)) for place in (move.old_root, move.new_root)]
        if session.scalar(
            text(
                "SELECT EXISTS(SELECT 1 FROM pending_file_recovery WHERE volume='' "
                "OR lower(volume) IN (SELECT lower(value) FROM json_each(:drives)))"
            ),
            {"drives": json.dumps(drives)},
        ):
            found.append(
                "An earlier change to files did not finish. Finish it in Recovery, or mark it as "
                "resolved there."
            )
        return found

    def _changed_files(
        self, songs: Sequence[MoveSong], stop: Callable[[], bool], steps: Steps
    ) -> dict[int, str]:
        """The songs whose file isn't the one that was compared any more."""

        changed: dict[int, str] = {}
        with ThreadPoolExecutor(_LOOKING_LANES, thread_name_prefix="beatneat-folder-look") as pool:
            for found in pool.map(_changed_since, batched(songs, _LOOKED_AT_ONCE)):
                changed.update(dict.fromkeys(found, _CHANGED_SINCE))
                steps.beat()
                if stop():
                    pool.shutdown(wait=False, cancel_futures=True)
                    raise CheckStopped
        if changed and not self._answers(volume_root(Path(str(songs[0].new_path)))):
            raise ValueError("The new folder stopped answering. Connect its drive and try again.")
        return changed

    def _copy_place(self, move: FolderMove) -> Path:
        """Where the next copy goes. The one from before the takeover is never written again."""

        name = before_move_undo if move.state == "taken" else before_move
        return name(self._data_dir, move.move_id)

    def _room(self, move: FolderMove) -> BackupDestination:
        return self._maintenance.check_backup_destination(self._copy_place(move))

    def _has_copy(self, move: FolderMove) -> bool:
        """Whether the copy from before this takeover is still there."""

        made = move.document.get("backup") or {}
        try:
            found = before_move(self._data_dir, move.move_id).lstat()
        except OSError:
            return False
        return stat.S_ISREG(found.st_mode) and found.st_size == made.get("size_bytes")

    def _backup(self, move: FolderMove, room: BackupDestination, *, made: bool) -> dict[str, Any]:
        """Where the copy of the library database goes, and how big it is."""

        return {
            "path": str(
                before_move(self._data_dir, move.move_id) if made else self._copy_place(move)
            ),
            "size_bytes": move.document["backup"]["size_bytes"] if made else room.required_bytes,
            "free_bytes": room.available_bytes,
            "made_already": made,
        }

    @contextmanager
    def _backed_up(
        self, move: FolderMove, stop: Callable[[], bool], steps: Steps
    ) -> Iterator[dict[str, Any]]:
        """Remove a verified copy only after confirming the transaction did not commit."""

        _check(stop)
        place = self._copy_place(move)
        clear_unfinished_copy(place)  # an earlier try was cut off
        steps.begin(COPYING)
        checking = False

        def copied(phase: str, _done: int, _total: int | None) -> None:
            nonlocal checking
            if phase == "verifying" and not checking:
                checking = True
                steps.begin(CHECKING_COPY)
            steps.beat()

        def cancelled() -> bool:
            steps.beat()
            return stop()

        try:
            receipt = self._maintenance.create_backup(place, progress=copied, cancelled=cancelled)
        except DatabaseBackupCancelled:
            _check(stop)
            raise
        backup = {
            "path": str(receipt.path),
            "size_bytes": receipt.size_bytes,
            "sha256": receipt.sha256,
        }
        try:
            yield backup
        except BaseException as failure:
            # A connection or writer lease can fail on the way out, after SQLite committed.
            # Trust the durable outcome read through a fresh session. Keep the copy on doubt.
            try:
                current = self._move(move.move_id)
            except Exception as error:
                from beatneat.ui.messages_moved_folder import MOVED_CHECK_RESULT

                raise ValueError(MOVED_CHECK_RESULT.text) from error
            if current == move:
                receipt.path.unlink(missing_ok=True)
                raise
            committed = (
                move.state == "compared"
                and current.state == "taken"
                and current.document.get("backup") == backup
            ) or (move.state == "taken" and current.state == "undone")
            if not committed or not isinstance(failure, Exception):
                raise

    @staticmethod
    def _result(move: FolderMove) -> dict[str, Any]:
        found = move.document
        return {
            "move_id": move.move_id,
            "state": move.state,
            "old_folder": move.old_root,
            "new_folder": move.new_root,
            "taken_at": move.taken_at,
            "undone_at": move.undone_at,
            **{
                name: found.get(name)
                for name in (
                    "taken",
                    "removed_songs",
                    "left_out",
                    "left_out_songs",
                    "extra",
                    "settings",
                    "elsewhere",
                    "notes",
                    "backup",
                )
            },
        }


def _used_values(move: FolderMove) -> dict[str, Any]:
    return {"move": move.id, "absent": json.dumps(ABSENT_AT_SCAN_REASONS)}


def _later_changes(session: Session, move: FolderMove) -> tuple[int, int]:
    """How many songs changed at the new place since, and how many have newer choices at the old
    one. Either stops the Undo."""

    used = session.scalar(text(f"SELECT count(*) {_USED}"), _used_values(move))  # nosec B608
    chosen = session.scalar(_CHOSEN_AT_OLD, {"move": move.id})
    return int(used or 0), int(chosen or 0)


def _must_be_taken(move: FolderMove) -> None:
    if move.state != "taken":
        raise ValueError(
            "This takeover was undone already."
            if move.state == "undone"
            else "This folder was not taken over."
        )


def undo_is_open(session: Session, move: FolderMove) -> bool:
    """Whether nothing that came later stops the Undo of this takeover."""

    return move.state == "taken" and not any(_later_changes(session, move))


def follow_up_notes(session: Session) -> list[str]:
    """What stays behind or has to be done again after a takeover, as far as it applies here."""

    def any_row(table: str) -> bool:
        return bool(session.scalar(text(f"SELECT EXISTS(SELECT 1 FROM {table})")))  # nosec B608

    notes = [
        "Playlists may still name the old folder. Open Playlists to catch up afterwards.",
        "Open previews and plans have to be made again.",
    ]
    if any_row("file_transaction_events") or any_row("artwork_transaction_events"):
        notes.insert(
            0,
            "Changes from before the move can't be undone at the new place. The recovery folder "
            "keeps the earlier versions of the songs. Removed songs can still be restored.",
        )
    if any_row("plugins"):
        notes.append("Plugins keep their own notes. BeatNeat can't change old paths in them.")
    return notes


def _elsewhere(program: str, folder: str, local: str) -> dict[str, str]:
    return {
        "program": program,
        "folder": folder,
        "text": (
            f'{program} knows this music as "{folder}". Does {program} now find it at another '
            f'place? Then change the folder in {program}, and the one beside "{local}" in Settings.'
        ),
    }


def elsewhere_notes(settings: UserSettings, move: FolderMove) -> list[dict[str, str]]:
    """What BeatNeat can't change: other programs that name the folder themselves."""

    notes = []
    rewriter = Rewriter(move.old_root, move.new_root)

    def new_name(root: str | None) -> str | None:
        """What BeatNeat's own side of the pair says after the takeover; None: not concerned."""

        if root is None:
            return None
        moved = rewriter.path(root)
        inside_it = Rewriter(root, root).path(move.old_root) is not None
        return moved or (root if inside_it else None)

    if settings.plex_server_url and (local := new_name(settings.plex_windows_root)):
        notes.append(_elsewhere("Plex", str(settings.plex_server_root or ""), local))
    for name in ("jellyfin", "emby", "navidrome", "lidarr", "jriver", "kodi"):
        connection = getattr(settings, f"media_server_{name}")
        for mapping in getattr(connection, "mappings", ()):
            if local := new_name(mapping.local_root):
                server = getattr(mapping, "server_root", None) or getattr(
                    mapping, "server_folder", ""
                )
                notes.append(_elsewhere(_PROGRAMS[name], str(server), local))
    return notes


_PROGRAMS: Final = {
    "jellyfin": "Jellyfin",
    "emby": "Emby",
    "navidrome": "Navidrome",
    "lidarr": "Lidarr",
    "jriver": "JRiver Media Center",
    "kodi": "Kodi",
}


def _there(song: MoveSong) -> Moving:
    return Moving(
        song.record_id,
        song.old_key,
        str(song.new_key),
        song.old_path,
        str(song.new_path),
        song.old_size,
        song.old_time,
        song.old_time if song.new_time is None else song.new_time,
    )


def _back(song: MoveSong) -> Moving:
    there = _there(song)
    return there._replace(
        old_key=there.new_key,
        new_key=there.old_key,
        old_path=there.new_path,
        new_path=there.old_path,
        old_time=there.new_time,
        new_time=there.old_time,
    )


def _absent(session: Session, records: Sequence[int]) -> dict[int, dict[str, Any]]:
    """The songs that a scan had found gone, with what their record said then."""

    return {
        int(record): {"status": status, "error_message": message}
        for record, status, message in session.execute(
            text(
                "SELECT id,status,error_message FROM inventory_records "
                "WHERE status IN ('unavailable','missing') "
                "AND id IN (SELECT value FROM json_each(:ids))"
            ),
            {"ids": json.dumps(list(records))},
        )
    }


def _before(absent: dict[str, Any] | None, row: Occupant | None) -> dict[str, Any] | None:
    document: dict[str, Any] = {}
    if absent is not None:
        document["song"] = absent
    if row is not None:
        document |= {"path": row.path, "occupant": row.before}
    return document or None


def _rows(move: FolderMove, name: str) -> list[dict[str, Any]]:
    key = "saved_folders" if name == "folders" else name
    return list(move.document[key])


def _in_the_way(there: Iterable[Occupant], ready: Iterable[MoveSong]) -> list[Occupant]:
    """The records at the places that these songs get."""

    places = {song.new_key for song in ready}
    return [row for row in giving_way(there) if row.key in places]


def _program_ended(owner: str | None, process_id: int | None) -> bool:
    """Whether a run's row only says "running" because its program stopped hard. Home shows such
    a run as interrupted, and one that was cancelled since not at all. A program on another
    computer, or one the row doesn't name, counts as running."""

    return (
        owner is not None
        and process_id is not None
        and process_id > 0
        and owner.partition(":")[0].casefold() == socket.gethostname().casefold()
        and not program_still_runs(owner, process_id)
    )


def _changed_since(songs: Sequence[MoveSong]) -> list[int]:
    return [song.record_id for song in songs if not _as_compared(song)]


def _as_compared(song: MoveSong) -> bool:
    try:
        found = os.stat(str(song.new_path), follow_symlinks=False)
    except OSError:
        return False
    return (found.st_size, found.st_mtime_ns) == (song.new_size, song.new_time)


def _no_room(room: BackupDestination) -> list[str]:
    """Why the copy of the library database can't be made, before anything starts."""

    if room.available_bytes >= room.required_bytes:
        return []
    return [
        f"The copy of the library database needs {room.required_bytes / 2**30:.1f} GiB on the "
        f"drive with BeatNeat's data. {room.available_bytes / 2**30:.1f} GiB are free."
    ]


def _undo_steps(made: bool) -> tuple[str, ...]:
    return (RETURNING,) if made else (COPYING, CHECKING_COPY, RETURNING)


def _seconds(
    steps: tuple[str, ...], songs: int, room: BackupDestination, there: int
) -> dict[str, int]:
    """About how long it takes, and how long nothing else can be changed meanwhile."""

    expected = expected_seconds(steps, songs=songs, size_bytes=room.required_bytes, there=there)
    return {"all": math.ceil(sum(expected.values())), "alone": math.ceil(expected[steps[-1]])}


def _check(stop: Callable[[], bool]) -> None:
    if stop():
        raise CheckStopped


def _first(blockers: Sequence[str], what: str) -> str:
    return (
        blockers[0]
        if blockers
        else f"Something changed after the preview. Look at the preview again before you {what}."
    )


def _digest(document: Mapping[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(document, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


__all__ = [
    "FolderTakeover",
    "MoveNotFound",
    "elsewhere_notes",
    "follow_up_notes",
    "undo_is_open",
]
