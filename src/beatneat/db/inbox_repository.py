"""Inbox folders with their own choices, and the songs that arrive in them (migration 0210)."""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import batched
from pathlib import Path
from typing import Any, Final

import sqlalchemy as sa
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import AppSettingModel
from beatneat.db.standing_permission_repository import StandingPermissionRepository
from beatneat.domain.inbox import (
    ARRIVAL_STATES,
    STEPS,
    ArrivalState,
    ArrivedSong,
    Step,
    inbox_key,
)

_folders: Final = sa.table(
    "inbox_folders",
    sa.column("id", sa.Integer),
    sa.column("path_key", sa.Text),
    sa.column("path", sa.Text),
    sa.column("own", sa.Text),
    sa.column("asked", sa.Text),
)
_arrivals: Final = sa.table(
    "inbox_arrivals",
    sa.column("id", sa.Integer),
    sa.column("folder", sa.Integer),
    sa.column("path_key", sa.Text),
    sa.column("path", sa.Text),
    sa.column("size_bytes", sa.Integer),
    sa.column("modified_time_ns", sa.Integer),
    sa.column("step", sa.Text),
    sa.column("state", sa.Text),
    sa.column("reason", sa.Text),
    sa.column("run_id", sa.Text),
    sa.column("library_path", sa.Text),
    sa.column("landed", sa.Integer),
    sa.column("changed", sa.Integer),
)
# Rows looked up or written with one statement.
_PART: Final = 500
# A song with one of these can have given its place to another one.
_GONE: Final = ("filed", "removed_as_copy")
MOST_ROWS: Final = 1_000
# Where the saved steps of a song name their journal operations.
_OPERATIONS: Final = ("operation_id", "removal", "header", "frame")
_NAMED: Final = tuple(
    f"$.done.{step}.{key}" for step in ("write", "file", "repair") for key in _OPERATIONS
)


@dataclass(frozen=True, slots=True)
class FolderRow:
    """What is saved for one folder: JSON values by the name of the choice.

    ``asked``: chosen in the window and waiting for the person's answer. None there means "as for
    all folders". ``readable`` is False when the saved text is damaged.
    """

    id: int
    path: Path
    own: Mapping[str, Any]
    asked: Mapping[str, Any]
    readable: bool = True


class InboxFolderRepository:
    """What each folder does differently. Works inside the caller's transaction."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def row(self, folder: Path) -> FolderRow | None:
        found = self._session.execute(
            sa.select(_folders).where(_folders.c.path_key == normalize_path(folder))
        ).first()
        if found is None:
            return None
        own, asked = _document(found.own), _document(found.asked)
        return FolderRow(
            int(found.id),
            Path(found.path),
            own or {},
            asked or {},
            readable=own is not None and asked is not None,
        )

    def ensure(self, folder: Path) -> FolderRow:
        """The row of this folder, new and empty if there was none."""

        self._session.execute(
            insert(_folders)
            .values(path_key=normalize_path(folder), path=str(folder), own="{}", asked="{}")
            .on_conflict_do_nothing(index_elements=[_folders.c.path_key])
        )
        found = self.row(folder)
        if found is None:
            raise ValueError("The Inbox folder can't be saved.")
        return found

    def save(self, number: int, own: Mapping[str, Any], asked: Mapping[str, Any]) -> None:
        self._session.execute(
            sa.update(_folders)
            .where(_folders.c.id == number)
            .values(own=_text(own), asked=_text(asked))
        )


def end_removed_folders(session: Session, before: object, after: Sequence[str]) -> None:
    """End the permission of every folder that a save of the settings takes off the list.

    A folder that comes to the list has none either. Only one that was on it (``before``, as it
    was saved) and stays keeps its permission. A damaged list names no folder.
    """

    if list(after) == ([] if before is None else before):
        return
    was = before if isinstance(before, list) else []
    kept = {normalize_path(folder) for folder in after} & {
        normalize_path(folder) for folder in was if isinstance(folder, str)
    }
    gone = [
        row.id
        for row in session.execute(sa.select(_folders.c.id, _folders.c.path_key))
        if row.path_key not in kept
    ]
    for number in gone:
        StandingPermissionRepository(session, "inbox folder", str(number)).close(
            "ended", "folder_removed"
        )


def _document(text: str) -> dict[str, Any] | None:
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def written_operations(receipt: Mapping[str, Any]) -> list[str]:
    """The journal operations that the receipt of one step names."""

    found = (receipt.get(key) for key in _OPERATIONS)
    return [operation for operation in found if isinstance(operation, str) and operation]


def step_operations(data: Mapping[str, Any]) -> list[str]:
    """The journal operations that a song's saved receipt names."""
    done = data.get("done", {})
    if not isinstance(done, dict):
        return []
    ids: list[Any] = [
        operation
        for step in ("write", "file", "repair")
        if isinstance(receipt := done.get(step), dict)
        for operation in written_operations(receipt)
    ]
    if isinstance(playlist := done.get("playlist"), dict):
        ids.extend(playlist.get("additions", ()))
    if isinstance(programmes := data.get("programmes"), dict):
        ids.extend(programmes.values())
    return [operation for operation in ids if isinstance(operation, str) and operation]


def _text(value: Mapping[str, Any]) -> str:
    return json.dumps(dict(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class InboxRepository:
    """The songs of all Inbox folders. Works inside the caller's transaction and never commits."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, songs: Sequence[ArrivedSong], *, now: datetime | None = None) -> int:
        """Remember songs that landed, and say how many are new.

        A song that is known keeps its step. One that was undone, filed without moving or left
        where it is stays that way as long as the file is the same, so no check picks it up again.
        When another program changed the file, the song starts again. A song that BeatNeat works on
        keeps its step in any case: BeatNeat itself may have changed the file.

        A song that left the folder isn't there any more, so a file in its place is a new song,
        also when it is the same file once more. Give only what lies in the folder now.
        """

        moment = _seconds(now)
        numbers = {
            folder: InboxFolderRepository(self._session).ensure(folder).id
            for folder in dict.fromkeys(song.folder for song in songs)
        }
        new = 0
        for part in batched(songs, _PART):
            here = {normalize_path(song.path): song for song in part}
            known = self._newest(here)
            fresh: list[dict[str, Any]] = []
            for key, song in here.items():
                row = known.get(key)
                same = row is not None and (row.size_bytes, row.modified_time_ns) == (
                    song.size_bytes,
                    song.modified_time_ns,
                )
                if row is None or _left(row, key) or (not same and row.state == "filed"):
                    fresh.append(
                        {
                            "folder": numbers[song.folder],
                            "path_key": key,
                            "path": str(song.path),
                            "size_bytes": song.size_bytes,
                            "modified_time_ns": song.modified_time_ns,
                            "step": song.step,
                            "state": song.state,
                            "reason": song.reason,
                            "run_id": song.run_id,
                            "library_path": "",
                            "landed": moment,
                            "changed": moment,
                        }
                    )
                elif not same and row.state != "working":
                    self._session.execute(
                        sa.update(_arrivals)
                        .where(_arrivals.c.id == row.id)
                        .values(
                            size_bytes=song.size_bytes,
                            modified_time_ns=song.modified_time_ns,
                            step=song.step,
                            state=song.state,
                            reason=song.reason,
                            run_id=song.run_id,
                            library_path="",
                            landed=moment,
                            changed=moment,
                        )
                    )
                    new += row.state != "arriving"  # one that still grows was counted already
            if fresh:
                self._session.execute(sa.insert(_arrivals), fresh)
                new += len(fresh)
        return new

    def move_on(
        self,
        song: Path | ArrivedSong,
        step: Step,
        state: ArrivalState,
        reason: str = "",
        run_id: str = "",
        *,
        library_path: Path | None = None,
        now: datetime | None = None,
    ) -> None:
        """Save that a step of this song is done, or why it waits.

        Give the song itself, with its present size and time, when BeatNeat changed the file.
        Otherwise the next check takes it for a song that another program changed. ``library_path``
        is where a filed song is now; it stays until another one is given.
        """

        if step not in STEPS or state not in ARRIVAL_STATES:
            raise ValueError("This isn't a step or a state of an Inbox song.")
        values: dict[str, Any] = {
            "step": step,
            "state": state,
            "reason": reason,
            "run_id": run_id,
            "changed": _seconds(now),
        }
        if library_path is not None:
            values["library_path"] = str(library_path)
        if isinstance(song, ArrivedSong):
            values |= {"size_bytes": song.size_bytes, "modified_time_ns": song.modified_time_ns}
        self._session.execute(
            sa.update(_arrivals).where(_arrivals.c.id == self._number(song)).values(**values)
        )

    def page(
        self,
        folder: Path | None = None,
        state: ArrivalState | None = None,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[tuple[ArrivedSong, ...], int]:
        """Songs with the newest first, and how many there are. None: all folders, all states."""

        if not 1 <= limit <= MOST_ROWS or offset < 0:
            raise ValueError("Inbox pagination is outside the supported bounds.")
        where = self._where(folder, state)
        total = self._session.scalar(sa.select(sa.func.count()).select_from(_arrivals).where(where))
        # The page is found in the index alone; only its own rows are read.
        chosen = (
            sa.select(_arrivals.c.id)
            .where(where)
            .order_by(_arrivals.c.id.desc())
            .limit(limit)
            .offset(offset)
            .subquery()
        )
        rows = self._session.execute(
            sa.select(_arrivals, _folders.c.path.label("folder_path"))
            .select_from(
                chosen.join(_arrivals, _arrivals.c.id == chosen.c.id).join(
                    _folders, _folders.c.id == _arrivals.c.folder
                )
            )
            .order_by(_arrivals.c.id.desc())
        )
        return tuple(_song(row) for row in rows), int(total or 0)

    def copy_question(self, song: Path | int) -> ArrivedSong | None:
        """Resolve a preview only through the current waiting arrival, never a supplied file."""
        rows = _arrivals.c
        key = rows.id == song if isinstance(song, int) else rows.path_key == normalize_path(song)
        row = self._session.execute(
            sa.select(_arrivals, _folders.c.path.label("folder_path"))
            .select_from(_arrivals.join(_folders, _folders.c.id == rows.folder))
            .where(key, rows.state == "waits", rows.reason == "copy")
            .order_by(rows.id.desc())
            .limit(1)
        ).first()
        return _song(row) if row else None

    def copy_count(self, folder: Path) -> int:
        return int(
            self._session.scalar(
                sa.select(sa.func.count())
                .select_from(_arrivals)
                .where(self._where(folder, "waits"), _arrivals.c.reason == "copy")
            )
            or 0
        )

    def counts(self, folder: Path | None = None) -> dict[tuple[Step, ArrivalState], int]:
        """How many songs are at each step, in each state."""

        rows = self._session.execute(
            sa.select(_arrivals.c.step, _arrivals.c.state, sa.func.count().label("songs"))
            .where(self._where(folder, None))
            .group_by(_arrivals.c.step, _arrivals.c.state)
        )
        return {(row.step, row.state): int(row.songs) for row in rows}

    def waiting_in(self, folders: Sequence[str]) -> int:
        """Only decisions in the configured folders, including ones outside the Library."""
        keys = sorted({normalize_path(path) for path in folders})
        return sum(
            int(
                self._session.scalar(
                    sa.select(sa.func.count())
                    .select_from(_arrivals)
                    .where(
                        _arrivals.c.state == "waits",
                        _arrivals.c.folder.in_(
                            sa.select(_folders.c.id).where(_folders.c.path_key.in_(part))
                        ),
                    )
                )
                or 0
            )
            for part in batched(keys, _PART)
        )

    def filed_today(self, folder: Path, *, now: datetime | None = None) -> int:
        """Count the whole folder by local filing date, independently of the page or arrival."""
        day = (now or datetime.now(UTC)).astimezone().date()
        start = datetime.combine(day, datetime.min.time())
        return int(
            self._session.scalar(
                sa.select(sa.func.count())
                .select_from(_arrivals)
                .where(
                    self._where(folder, "filed"),
                    _arrivals.c.changed >= int(start.timestamp()),
                    _arrivals.c.changed < int((start + timedelta(days=1)).timestamp()),
                )
            )
            or 0
        )

    def today(
        self, folder: Path, *, now: datetime | None = None, since: datetime | None = None
    ) -> int:
        """How many songs landed in this folder today, by this computer's clock.

        ``since``: only those that landed later than this."""

        local = (now or datetime.now(UTC)).astimezone()
        midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
        begins = int(midnight.timestamp())
        if since is not None:
            begins = max(begins, int(since.timestamp()) + 1)
        return int(
            self._session.scalar(
                sa.select(sa.func.count())
                .select_from(_arrivals)
                .where(
                    self._where(folder, None),
                    _arrivals.c.landed >= begins,
                    # What stays in the folder (archives, videos) isn't a song.
                    _arrivals.c.state != "left",
                )
            )
            or 0
        )

    def runs(self, folder: Path | None, *, limit: int, offset: int) -> tuple[list[str], int]:
        """Page run identifiers before expanding their songs. Empty checks have no arrival."""
        c = _arrivals.c
        where = sa.and_(self._where(folder, None), c.run_id != "")
        total = self._session.scalar(sa.select(sa.func.count(sa.distinct(c.run_id))).where(where))
        page = self._session.scalars(
            sa.select(c.run_id)
            .where(where)
            .group_by(c.run_id)
            .order_by(sa.func.max(c.id).desc())
            .limit(limit)
            .offset(offset)
        )
        return list(page), int(total or 0)

    def of_run(self, run_id: str) -> tuple[ArrivedSong, ...]:
        """Every song of one run, also when its folder isn't an Inbox folder any more."""

        rows = self._session.execute(
            sa.select(_arrivals, _folders.c.path.label("folder_path"))
            .select_from(_arrivals.join(_folders, _folders.c.id == _arrivals.c.folder))
            .where(_arrivals.c.run_id == run_id)
            .order_by(_arrivals.c.id)
        )
        return tuple(_song(row) for row in rows) if run_id else ()

    def receipts(self, songs: Sequence[ArrivedSong]) -> dict[int, dict[str, Any]]:
        """Read the saved steps by arrival and run, never by a song name alone."""
        keys = {inbox_key("song", song.path, song.run_id): song for song in songs}
        found = {}
        for part in batched(keys, _PART):
            rows = self._session.execute(
                sa.select(AppSettingModel.key, AppSettingModel.value).where(
                    AppSettingModel.key.in_(part)
                )
            )
            for key, value in rows:
                song = keys[key]
                data = _document(value)
                if (
                    data
                    and data.get("run_id") == song.run_id
                    and data.get("original") == str(song.path)
                    and data.get("line") == song.id
                ):
                    found[song.id] = data
        return found

    def operations(self, limit: int) -> Iterator[tuple[str, list[str], list[str]]]:
        """Of the newest songs: the run, the journal operations that stand, and those that Undo
        took back. Home and Activity ask each time, so only these numbers leave the database."""

        c, setting = _arrivals.c, AppSettingModel.__table__.c
        newest = sa.select(c.id, c.path, c.run_id).order_by(c.id.desc()).limit(limit)
        songs = {
            inbox_key("song", path, run_id): (run_id, path, line)
            for line, path, run_id in self._session.execute(newest)
            if run_id
        }
        named = sa.func.json_extract(
            setting.value,
            "$.run_id",
            "$.original",
            "$.line",
            "$.taken_back",
            "$.programmes",
            "$.done.playlist.additions",
            *_NAMED,
        )
        for part in batched(songs, _PART):
            rows = self._session.execute(
                sa.select(setting.key, named).where(
                    setting.key.in_(part), sa.func.json_valid(setting.value) == 1
                )
            )
            for key, document in rows:
                run_id, path, line, back, programmes, additions, *steps = json.loads(document)
                if (run_id, path, line) != songs[key]:
                    continue
                if isinstance(programmes, dict):
                    steps.extend(programmes.values())
                if isinstance(additions, list):
                    steps.extend(additions)
                yield (
                    run_id,
                    [step for step in steps if step and isinstance(step, str)],
                    [step for step in back if isinstance(step, str)]
                    if isinstance(back, list)
                    else [],
                )

    def playlist_receipts(self, addition: str, paths: Sequence[str]) -> dict[str, str]:
        """The last verified bytes of songs actually sent in this Inbox addition."""
        c = _arrivals.c
        found: dict[str, str] = {}
        for part in batched(paths, _PART):
            rows = self._session.execute(
                sa.select(_arrivals, _folders.c.path.label("folder_path"))
                .select_from(_arrivals.join(_folders, _folders.c.id == c.folder))
                .where(sa.or_(c.library_path.in_(part), c.path.in_(part)), c.run_id != "")
            )
            songs = tuple(_song(row) for row in rows)
            taken = self.taken(songs)
            saved = self.receipts(songs)
            for song in songs:
                receipt = saved.get(song.id, {})
                if addition in receipt.get("programmes", {}).values() or addition in (
                    receipt.get("done", {}).get("playlist", {}).get("additions", ())
                ):
                    current = receipt["current"]
                    if current in part:
                        found[current] = (
                            receipt["digest"]
                            if song.path not in taken
                            and song.state != "undone"
                            and receipt.get("pending") in ("", "undo")
                            else ""
                        )
        return found

    def forget(self, songs: Sequence[ArrivedSong]) -> None:
        """Take out songs that the person removed before BeatNeat changed anything in them."""

        for part in batched(songs, _PART):
            self._session.execute(
                sa.delete(_arrivals).where(_arrivals.c.id.in_([song.id for song in part]))
            )

    def taken(self, songs: Sequence[ArrivedSong]) -> set[Path]:
        """The places of these songs where another one lies by now."""

        found: set[Path] = set()
        for part in batched(songs, _PART):
            here = {normalize_path(song.path): song for song in part}
            for key, row in self._newest(here).items():
                if row.id != here[key].id and not _left(row, key):
                    found.add(here[key].path)
        return found

    def undone(self, songs: Sequence[ArrivedSong], *, now: datetime | None = None) -> None:
        """Mark songs that the person took back, as the files lie there now."""

        for part in batched(songs, _PART):
            known = self._newest({normalize_path(song.path): song for song in part})
            for song in part:
                row = known.get(normalize_path(song.path))
                if row is None:
                    raise ValueError("This song isn't in the list of the Inbox.")
                self._session.execute(
                    sa.update(_arrivals)
                    # Its own line when it is given: another song can have come to its place since.
                    .where(_arrivals.c.id == (song.id or row.id))
                    .values(
                        size_bytes=song.size_bytes,
                        modified_time_ns=song.modified_time_ns,
                        state="undone",
                        reason="",
                        library_path="",
                        changed=_seconds(now),
                    )
                )

    def _newest(self, keys: Mapping[str, ArrivedSong]) -> dict[str, Any]:
        """The line of the song that lies at each place now, or lay there last."""

        here = _arrivals.c.state.not_in(_GONE)
        newest = (
            sa.select(
                sa.func.coalesce(
                    sa.func.max(sa.case((here, _arrivals.c.id))), sa.func.max(_arrivals.c.id)
                ).label("id")
            )
            .where(_arrivals.c.path_key.in_(tuple(keys)))
            .group_by(_arrivals.c.path_key)
            .subquery()
        )
        rows = self._session.execute(
            sa.select(
                _arrivals.c.id,
                _arrivals.c.path_key,
                _arrivals.c.state,
                _arrivals.c.size_bytes,
                _arrivals.c.modified_time_ns,
                _arrivals.c.library_path,
            ).join(newest, newest.c.id == _arrivals.c.id)
        )
        return {row.path_key: row for row in rows}

    def _number(self, song: Path | ArrivedSong) -> int:
        """The row of a song: its own number, else the newest one of its place."""

        if isinstance(song, ArrivedSong) and song.id:
            return song.id
        path = song.path if isinstance(song, ArrivedSong) else song
        number = self._session.scalar(
            sa.select(sa.func.max(_arrivals.c.id)).where(
                _arrivals.c.path_key == normalize_path(path)
            )
        )
        if number is None:
            raise ValueError("This song isn't in the list of the Inbox.")
        return int(number)

    def _where(self, folder: Path | None, state: ArrivalState | None) -> sa.ColumnElement[bool]:
        parts: list[sa.ColumnElement[bool]] = [sa.true()]
        if folder is not None:
            row = InboxFolderRepository(self._session).row(folder)
            parts.append(_arrivals.c.folder == (0 if row is None else row.id))
        if state is not None:
            parts.append(_arrivals.c.state == state)
        return sa.and_(*parts)


def _left(row: Any, key: str) -> bool:
    """Whether the file of this row went from the folder: to the library or to recovery."""

    if row.state == "filed":
        return bool(row.library_path) and normalize_path(row.library_path) != key
    return bool(row.state == "removed_as_copy")


def _seconds(moment: datetime | None) -> int:
    return int((moment or datetime.now(UTC)).timestamp())


def _song(row: Any) -> ArrivedSong:
    return ArrivedSong(
        path=Path(row.path),
        folder=Path(row.folder_path),
        size_bytes=int(row.size_bytes),
        modified_time_ns=int(row.modified_time_ns),
        step=row.step,
        state=row.state,
        reason=row.reason,
        run_id=row.run_id,
        library_path=Path(row.library_path) if row.library_path else None,
        id=int(row.id),
        landed_at=datetime.fromtimestamp(int(row.landed), UTC),
        changed_at=datetime.fromtimestamp(int(row.changed), UTC),
    )


__all__ = [
    "MOST_ROWS",
    "FolderRow",
    "InboxFolderRepository",
    "InboxRepository",
    "end_removed_folders",
    "step_operations",
    "written_operations",
]
