"""Move what is left in an album's folder after its songs, and bring it back on Undo (0.9.2).

The files follow the songs in a step of their own: one scan that another program holds open must
not put a whole album back. Their list is recorded before the songs move. From then on the files
belong where the songs are, so a start after a crash only has to look where the songs ended up.

A file isn't copied. It gets another place on the same drive and never replaces a file. It is read
only where the drive gives files no lasting number.
Only a playlist whose entries must name another way is written again; its old text is kept in the
journal, and Undo puts exactly that back."""

from __future__ import annotations

import base64
import errno
import hashlib
import json
import logging
import os
import stat
import sys
from collections.abc import Collection, Iterable, Iterator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Final, NoReturn, cast
from uuid import uuid4

from beatneat.application import exact_files
from beatneat.application import recovery_availability as availability
from beatneat.application.companion_files import CompanionFileError, path_present
from beatneat.application.filesystem_safety import (
    IN_USE_WINERRORS,
    file_in_use,
    open_for_change,
)
from beatneat.application.folder_rest_plan import (
    LINK,
    MAX_PLAYLIST_BYTES,
    MAX_READ,
    PLAYLIST,
    TAKEN,
    TOO_LARGE,
    WAITS,
    FolderRest,
    FolderRestPlan,
    Move,
    RestFile,
    album_folder,
    is_system_name,
    listed,
    path_key,
    plan_folder_rests,
)
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
)
from beatneat.application.mutation_plan import FolderRestRef, PathIdentity
from beatneat.db.engine import SessionFactory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.filename_rename_repository import FilenameRenameEventStore
from beatneat.db.folder_rest_repository import OPEN_PHASES, FolderRestEvent, FolderRestStore
from beatneat.domain.path_limits import bounded_operation_name
from beatneat.domain.playlist_files import PlaylistFormatError, relocate_playlist

_LOG = logging.getLogger(__name__)
CHANGED: Final = "It changed after the preview."
CHANGED_SINCE: Final = "It changed after it moved."
GONE: Final = "It is no longer there."
IN_USE: Final = "Another program is using it."
OTHER_DRIVE: Final = "The new folder is on another drive."
REFUSED: Final = "The drive didn't let BeatNeat move it."
UNSURE: Final = "BeatNeat couldn't confirm it after the move."
SONGS_LEFT: Final = "The songs went on to another folder before it could move."
IN_BOTH: Final = "A copy of it is in the new folder too."
NEW_LIST: Final = "Something in the folder changed after the preview."
_WRITTEN: Final = frozenset(
    {
        "COMMITTED",
        "RECOVERED_COMMITTED",
        "FILESYSTEM_COMMITTED",
        "PROJECTION_INTENT",
        "PROJECTION_UPDATED",
    }
)
_NOT_WRITTEN: Final = frozenset({"ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED"})


class _Stays(Exception):
    """One file keeps its place. The others go on."""


@dataclass(frozen=True, slots=True)
class FolderRestOutcome:
    """What became of the files of one write, for its result, Activity and Undo."""

    moved: int
    stayed: tuple[tuple[str, str], ...]
    back: bool = False
    reason: str = ""
    waiting: bool = False

    @property
    def message(self) -> str:
        """One line for a summary. Empty: there is nothing to say."""

        if self.waiting:
            return (
                "BeatNeat isn't done with the other files of the folder. It goes on with them at "
                "its next start."
            )
        stays = len(self.stayed)
        parts = []
        if self.moved:
            parts.append(
                f"{self.moved:,} other {'file' if self.moved == 1 else 'files'} "
                + ("moved back." if self.back else "moved along.")
            )
        if self.reason:
            parts.append(f"The other files stay in the old folder. {self.reason}")
        elif stays:
            name, reason = self.stayed[0]
            parts.append(
                f'"{PurePosixPath(name).name}" stays where it is. {reason}'
                if stays == 1
                else f'{stays:,} files stay where they are, such as "{PurePosixPath(name).name}". '
                f"{reason}"
            )
        return " ".join(parts)

    def document(self) -> dict[str, object]:
        return {
            "moved": self.moved,
            "stayed": [{"name": name, "reason": reason} for name, reason in self.stayed],
            "message": self.message,
        }


# In the confirmation of an Undo.
COMES_BACK: Final = "The old folder and the files that moved along come back."


def moved_along_line(factory: SessionFactory, *operations: str) -> str:
    """What became of the other files of these writes or Undos, in one line. Empty: nothing."""

    outcomes = FolderRestService(factory).outcomes(operations).values()
    return together(outcomes).message if outcomes else ""


def together(outcomes: Collection[FolderRestOutcome]) -> FolderRestOutcome:
    """One outcome for a batch, whose albums moved one after the other."""

    return FolderRestOutcome(
        moved=sum(outcome.moved for outcome in outcomes),
        stayed=tuple(stayed for outcome in outcomes for stayed in outcome.stayed),
        back=any(outcome.back for outcome in outcomes),
        reason=next((outcome.reason for outcome in outcomes if outcome.reason), ""),
        waiting=any(outcome.waiting for outcome in outcomes),
    )


class FolderRestService:
    """Let the files follow their songs, there and back."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._factory = session_factory
        self._store = FolderRestStore(session_factory)

    @contextmanager
    def along_with(
        self,
        parent: str,
        ref: FolderRestRef | None,
        songs: Sequence[Move],
        companions: Sequence[Move],
        *,
        last_song: bool = False,
        kept_pictures: Iterable[Path] = (),
    ) -> Iterator[None]:
        """Run a write of the album's last song, or a Rename, and then move the reviewed files.

        ``last_song``: the others left before, each with its own write."""

        if ref is None:
            yield
            return
        operation = uuid4().hex
        # Nothing else may close the list while the songs move: they settle older writes first.
        with availability.running(operation):
            planned = self._plan(
                operation,
                parent,
                ref,
                songs,
                companions,
                last_song=last_song,
                kept_pictures=kept_pictures,
            )
            try:
                yield
            except Exception:
                if planned:
                    self._settle_quietly(operation)
                raise
            if planned:
                self._settle_quietly(operation)

    @contextmanager
    def back_with(self, parent: str, ref: FolderRestRef | None) -> Iterator[None]:
        """Bring the files back, then run the songs' Undo. If that fails, they follow the songs.

        The files come first: the songs' Undo needs a playlist at its old place."""

        operation = None if ref is None else self._store.operation_of(parent)
        if operation is None:
            yield
            return
        with availability.running(operation):
            events = self._store.events(operation)
            if events[-1].phase in OPEN_PHASES:
                events = self._follow(operation, events)
            if events[-1].phase != "MOVED":
                yield
                return
            self._store.append(operation, parent, "UNDO_PLANNED")
            try:
                stayed = self._move_all(operation, events, back=True)
                yield
            except Exception:
                self._store.append(operation, parent, "PLANNED")
                self._settle_quietly(operation)
                raise
            try:
                self._store.append(operation, parent, "UNDONE", details=stayed)
            except Exception:
                # Everything is back. The step stays open, so its line says that it isn't done.
                _LOG.warning("The Undo of an album's other files isn't recorded.", exc_info=True)

    def recover(self) -> tuple[FolderRestOutcome, ...]:
        """Finish what a crash or a drive that went away left open. Asks nothing."""

        finished = []
        for operation in self._store.unfinished():
            events = self._store.events(operation)
            if any(map(availability.is_running, (operation, events[0].parent_operation_id))):
                continue
            places = [
                path
                for folder in _plan_of(events).folders
                for path in (folder.source, folder.target)
            ]
            if not availability.accessible(places):
                continue
            with availability.running(operation):
                if self._settle_quietly(operation):
                    finished.append(_outcome(self._store.events(operation)[-1]))
        return tuple(finished)

    def outcomes(self, parents: Iterable[str]) -> dict[str, FolderRestOutcome]:
        """What became of the files of each write that moved some along."""

        return {
            parent: _outcome(event)
            for parent, event in self._store.latest_of(tuple(parents)).items()
        }

    def lists(self, parents: Iterable[str]) -> tuple[tuple[str, str], ...]:
        """A title and a line for each album folder these writes emptied, and for each file that
        stayed."""

        found = []
        for last in self._store.latest_of(tuple(parents)).values():
            outcome = _outcome(last)
            if last.phase not in {"MOVED", "UNDONE"}:
                if outcome.message:
                    found.append(("Other files of the album", outcome.message))
                continue
            events = self._store.events(last.operation_id)
            absent = _stayed(last) | (_never_left(events) if outcome.back else frozenset())
            gone = _removed(events)
            for index, folder in enumerate(_plan_of(events).folders):
                names = [f.name for f in folder.shown if f"{index}/{f.name}" not in absent]
                place = folder.source if outcome.back else folder.target
                if names:
                    found.append(
                        (f"Other files of {folder.source.name}", f"{place}: {listed(names, 24)}.")
                    )
                if not outcome.back and [index, "."] in gone:
                    found.append((f"Old folder {folder.source.name}", "Removed: it was empty."))
            found.extend((name, f"Stayed where it is. {why}") for name, why in outcome.stayed)
        return tuple(found)

    def _plan(
        self,
        operation: str,
        parent: str,
        ref: FolderRestRef,
        songs: Sequence[Move],
        companions: Sequence[Move],
        *,
        last_song: bool,
        kept_pictures: Iterable[Path],
    ) -> bool:
        """Record the reviewed list before a song moves. False: the folder holds something else."""

        plan = plan_folder_rests(
            songs,
            companions,
            self._factory,
            reviewed=last_song,
            doubtful=ref.doubtful,
            kept_pictures=kept_pictures,
        ).plan
        if plan is None or replace(plan.ref, doubtful=ref.doubtful) != ref:
            self._store.append(operation, parent, "KEPT", details={"reason": NEW_LIST})
            return False
        self._store.append(operation, parent, "PLANNED", plan=plan.document())
        return True

    def _settle_quietly(self, operation: str) -> bool:
        """The songs are done: no trouble with the other files may look like trouble with them.
        The step stays open then, and the line for the person says so (``outcomes``)."""

        try:
            events = self._store.events(operation)
            return self._follow(operation, events)[-1].phase not in OPEN_PHASES
        except Exception:
            _LOG.warning("The other files of an album haven't moved yet.", exc_info=True)
            return False

    def _follow(
        self, operation: str, events: tuple[FolderRestEvent, ...]
    ) -> tuple[FolderRestEvent, ...]:
        """Bring the files to where the songs are. Nothing happens while that is open, and no
        file moves before the journal has taken the step."""

        parent, phase = events[0].parent_operation_id, events[-1].phase
        moved = self._songs_moved(parent)
        if moved is None or phase not in OPEN_PHASES:
            return events
        if phase == "PLANNED" and not moved and len(events) == 1:
            self._store.append(operation, parent, "ABANDONED")
            return self._store.events(operation)
        if moved and phase == "UNDO_PLANNED":
            self._store.append(operation, parent, "PLANNED")
        if moved or phase != "UNDO_PLANNED":
            self._store.append(operation, parent, "MOVING")
            left = self._songs_left(parent, _plan_of(events))
            self._store.append(
                operation,
                parent,
                "MOVED",
                details=self._move_all(operation, events, back=False, left=left),
            )
            if moved:
                return self._store.events(operation)
            self._store.append(operation, parent, "UNDO_PLANNED")
            events = self._store.events(operation)
        self._store.append(
            operation, parent, "UNDONE", details=self._move_all(operation, events, back=True)
        )
        return self._store.events(operation)

    def _songs_moved(self, parent: str) -> bool | None:
        """Whether the songs are in their new folder now. None: their write or Undo is open."""

        renames = FilenameRenameEventStore(self._factory)
        files = FileTransactionEventStore(self._factory)
        heads: list[str]
        written: str
        if events := renames.load_transaction(parent):
            heads = renames.undo_heads(parent)
            written = events[-1].event_type
        elif applied := files.load_transaction(parent):
            heads = [event.event_type for event in files.undo_heads(parent)]
            written = applied[-1].event_type
        else:
            return False
        if written in _NOT_WRITTEN:
            return False
        if written not in _WRITTEN:
            return None
        if any(head in _WRITTEN for head in heads):
            return False
        return True if all(head in _NOT_WRITTEN for head in heads) else None

    def _songs_left(self, parent: str, plan: FolderRestPlan) -> frozenset[int]:
        """The numbers of the folders whose songs are no longer where this write put them. That
        can be so when a step stayed open, and the person moved the album once more."""

        targets: list[Path]
        if events := FilenameRenameEventStore(self._factory).load_transaction(parent):
            members = json.loads(str(events[0].payload["plan_document"]))["members"]
            targets = [Path(member["target_path"]) for member in members]
        else:
            applied = FileTransactionEventStore(self._factory).load_transaction(parent)
            targets = [Path(str(applied[0].payload["target"]))]
        there = {
            path_key(folder)
            for target in targets
            if path_present(target)
            for folder in (target.parent, album_folder(target))
        }
        return frozenset(
            index
            for index, folder in enumerate(plan.folders)
            if path_key(folder.target) not in there
        )

    def _move_all(
        self,
        operation: str,
        events: tuple[FolderRestEvent, ...],
        *,
        back: bool,
        left: frozenset[int] = frozenset(),
    ) -> dict[str, object]:
        plan = _plan_of(events)
        texts = _playlist_texts(events)
        _remove_stages(operation, plan, texts)
        inbox = self._inbox(events[0].parent_operation_id)
        carrier = None if inbox is None else operation
        carried = {} if carrier is None else {"carrier": carrier}
        if carrier is not None:
            _remove_unfinished_copies(carrier, plan)
        never_left = _never_left(events) if back else frozenset()
        moved = 0
        stayed: list[list[object]] = []
        removed: list[list[object]] = []
        for index, folder in enumerate(plan.folders):
            if index in left:
                here = [f for f in folder.shown if path_present(folder.source / f.name)]
                moved += len(folder.shown) - len(here)
                stayed.extend([index, file.name, SONGS_LEFT] for file in here)
                continue
            old, new = (folder.target, folder.source) if back else (folder.source, folder.target)
            emptied: set[PurePosixPath] = set()
            for file in folder.files:
                key = f"{index}/{file.name}"
                if key in never_left:
                    continue
                try:
                    self._require_settled(old / file.name, new / file.name)
                    if back and key in texts:
                        _put_playlist_back(old / file.name, new / file.name, texts[key], operation)
                    elif not back and file.playlist and plan.rewrite_playlists:
                        self._carry_playlist(
                            operation, events[0], folder, file, key, texts, carried
                        )
                    else:
                        move_file(
                            old / file.name,
                            new / file.name,
                            None if file.playlist else (file.size_bytes, file.modified_time_ns),
                            changed=CHANGED_SINCE if back else CHANGED,
                            **carried,
                        )
                except _Stays as reason:
                    if not is_system_name(file.name):
                        stayed.append([index, file.name, str(reason)])
                    continue
                moved += not file.system
                emptied.update(PurePosixPath(file.name).parents)
            if back:
                emptied.discard(PurePosixPath())  # the songs are still there
            else:
                emptied.update(PurePosixPath(name) for name in ("", *folder.discs))
                emptied.update(
                    place for file in folder.files for place in PurePosixPath(file.name).parents
                )
                if inbox is not None and inbox.get("keep_empty"):
                    emptied.clear()
            removed.extend([index, name] for name in _remove_emptied(old, emptied))
        return {"moved": moved, "stayed": stayed, **({} if back else {"removed": removed})}

    def _inbox(self, parent: str) -> dict[str, object] | None:
        """0.9.13: what a move out of an Inbox folder recorded about it. None: any other write."""

        events = FilenameRenameEventStore(self._factory).load_transaction(parent)
        if not events:
            return None
        plan = json.loads(str(events[0].payload["plan_document"]))
        return cast("dict[str, object] | None", plan.get("inbox"))

    def _require_settled(self, *places: Path) -> None:
        """A file that another change left half done stays until that one is settled."""

        from beatneat.application.pending_file_recovery import guard_file_paths

        try:
            guard_file_paths(self._factory, places, _Stays)
        except (availability.RecoveryUnavailable, _Stays) as error:
            raise _Stays(WAITS) from error

    def _carry_playlist(
        self,
        operation: str,
        first: FolderRestEvent,
        folder: FolderRest,
        file: RestFile,
        key: str,
        texts: dict[str, _PlaylistText],
        carried: dict[str, str],
    ) -> None:
        """Move one playlist. Its entries get the way from the new folder to the same songs.
        ``carried`` is for ``move_file``, and empty outside an Inbox folder."""

        source, target = folder.source / file.name, folder.target / file.name
        before = _read_playlist(source) if path_present(source) else None
        if path_present(target):
            known = texts.get(key)
            if before is None:
                return
            after = _read_playlist(target)
            if known is None or _sha256(after) != known.after_sha256:
                raise _Stays(TAKEN)
            if before != known.before:
                raise _Stays(CHANGED)
            # The journal has this exact text, so an earlier run wrote the new one.
            _swap_playlist(source, before, operation, target, after, mine=True)
            return
        if before is None:
            raise _Stays(GONE)
        try:
            after = relocate_playlist(source, before, target, folder=folder.source)
        except PlaylistFormatError as error:
            raise _Stays(PLAYLIST) from error
        if after == before:
            move_file(source, target, None, changed=CHANGED, **carried)
            return
        _require_free(source)
        text = _PlaylistText(before, source.stat().st_mtime_ns, _sha256(after))
        if texts.get(key) != text:
            self._store.append(
                operation, first.parent_operation_id, "PLAYLISTS", details={key: text.document()}
            )
            texts[key] = text
        _write_playlist(target, after, operation)
        _swap_playlist(source, before, operation, target, after, mine=True)


def move_file(
    source: Path,
    target: Path,
    expected: tuple[int, int] | None,
    *,
    changed: str,
    carrier: str | None = None,
) -> None:
    """Give one file another place on its drive: never copied or put over another file.

    ``expected`` is its size and modification time. These are compared before and after. The
    file's lasting number proves the move. Only a drive without one needs it read.

    ``carrier`` (0.9.13): the step that brings the files of an Inbox folder. Only then a file goes
    to another drive too, the way a song does (``_carry``)."""

    try:
        if not path_present(source):
            if path_present(target):
                return  # an earlier run moved it
            raise _Stays(GONE)
        _assert_no_reparse_components(source)
        before = source.lstat()
        if not stat.S_ISREG(before.st_mode):
            raise _Stays(LINK)
        facts = before.st_size, before.st_mtime_ns
        if (
            expected is not None
            and facts != expected
            and (carrier is None or not _same_but_rounded(facts, expected))
        ):
            raise _Stays(changed)
        if path_present(target):
            if carrier is not None and _clear_old_place(source, target, carrier):
                return
            raise _Stays(TAKEN)
        target.parent.mkdir(parents=True, exist_ok=True)
        _assert_no_reparse_components(target)
        try:
            if not exact_files.move_by_number(source, target, facts):
                if before.st_size > MAX_READ:
                    raise _Stays(TOO_LARGE)
                exact_files.move(source, target, None)
        except OSError as error:
            if carrier is None or not _on_another_drive(error):
                raise
            _carry(source, target, carrier)
            return
        after = target.lstat()
    except _Stays:
        raise
    except exact_files.Changed as error:
        raise _Stays(UNSURE if path_present(target) else changed) from error
    except MetadataMutationError as error:
        raise _Stays(LINK) from error
    except OSError as error:
        _refuse(error, source)
    if (after.st_size, after.st_mtime_ns) != facts:
        raise _Stays(UNSURE)


def _carry(source: Path, target: Path, operation: str) -> None:
    """Bring one file to another drive, the way a song goes there: a copy beside the new place, a
    name that nothing else has, and only then the old one goes."""

    from beatneat.application.filename_rename import FilenameRenameError, FilenameRenameService
    from beatneat.application.metadata_mutation import capture_file_identity
    from beatneat.application.move_folders import MoveFolders
    from beatneat.application.mutation_plan import CompanionMove

    if sys.platform == "win32" and not source.lstat().st_mode & stat.S_IWRITE:
        # Its old place could not be cleared, so it would be in both.
        raise _Stays(REFUSED)
    try:
        FilenameRenameService._move_member(
            CompanionMove(capture_file_identity(source), target),
            operation_id=operation,
            folders=MoveFolders([target.parent]),
        )
    except FilenameRenameError as error:
        if isinstance(error.__cause__, OSError):
            _refuse(error.__cause__, source)
        both = path_present(source) and path_present(target)
        raise _Stays(f"{REFUSED} {IN_BOTH}" if both else CHANGED) from error


def _clear_old_place(source: Path, target: Path, operation: str) -> bool:
    """Finish what a stop left between the copy on the other drive and its old place. False: the
    file in the new place is another one."""

    from beatneat.application.metadata_mutation import capture_file_identity

    facts = source.lstat()
    old, new = capture_file_identity(source), capture_file_identity(target)
    content = new.size_bytes, new.sha256_hex
    if (old.size_bytes, old.sha256_hex) != content:
        return False
    _remove_held(old, facts, operation, keep=target, kept=content)
    return True


def _remove_unfinished_copies(operation: str, plan: FolderRestPlan) -> None:
    """Remove the copies for another drive that a stop left half done, in whichever direction the
    files went then."""

    from beatneat.application.file_recovery import _inspect_copy
    from beatneat.application.filename_rename import rename_stage

    for folder in plan.folders:
        for file in folder.files:
            old, new = folder.source / file.name, folder.target / file.name
            for place, original in ((new, old), (old, new)):
                stage = rename_stage(place, operation)
                try:
                    if (
                        path_present(stage)
                        and path_present(original)
                        and _inspect_copy(
                            stage, of=original, size=original.lstat().st_size, full=True
                        )
                    ):
                        _assert_no_reparse_components(stage)
                        stage.unlink()
                except (MetadataMutationError, OSError):
                    _LOG.warning("A copy of an album's file couldn't be removed.", exc_info=True)


def _same_but_rounded(facts: tuple[int, int], expected: tuple[int, int]) -> bool:
    """Whether only the time differs, by no more than a drive that keeps two-second steps does."""

    return facts[0] == expected[0] and abs(facts[1] - expected[1]) <= 2_000_000_000


def _on_another_drive(error: OSError) -> bool:
    return error.errno == errno.EXDEV or getattr(error, "winerror", None) == 17


def _refuse(error: OSError, source: Path) -> NoReturn:
    """Say why the file stays. A drive that went away stops the step: the next start goes on."""

    reason = REFUSED
    if _on_another_drive(error):
        reason = OTHER_DRIVE
    elif isinstance(error, FileExistsError):
        reason = TAKEN
    elif getattr(error, "winerror", None) in IN_USE_WINERRORS or file_in_use(source):
        reason = IN_USE
    elif not availability.accessible([source.parent], again=True):
        raise error
    elif isinstance(error, FileNotFoundError) and not path_present(source):
        reason = GONE
    raise _Stays(reason) from error


@dataclass(frozen=True, slots=True)
class _PlaylistText:
    """A playlist before BeatNeat wrote it again."""

    before: bytes
    modified_time_ns: int
    after_sha256: str

    def document(self) -> dict[str, object]:
        return {
            "before": base64.b64encode(self.before).decode("ascii"),
            "modified_time_ns": self.modified_time_ns,
            "after_sha256": self.after_sha256,
        }

    @classmethod
    def from_document(cls, value: object) -> _PlaylistText:
        fields = cast(dict[str, object], value)
        return cls(
            base64.b64decode(str(fields["before"]), validate=True),
            int(cast(int, fields["modified_time_ns"])),
            str(fields["after_sha256"]),
        )


def _read_playlist(path: Path) -> bytes:
    from beatneat.application.plex_nfo_planning import read_sidecar_file

    try:
        return read_sidecar_file(path, maximum_bytes=MAX_PLAYLIST_BYTES)[1]
    except OSError as error:
        _refuse(error, path)
    except (CompanionFileError, MetadataMutationError, ValueError) as error:
        raise _Stays(PLAYLIST) from error


def _stage_of(path: Path, operation: str) -> Path:
    return path.parent / bounded_operation_name(
        stem=path.stem, token=operation, marker="moves-along", suffix=".part", parent=path.parent
    )


def _remove_stages(operation: str, plan: FolderRestPlan, texts: dict[str, _PlaylistText]) -> None:
    """Remove this operation's own copies of playlists that a stop left beside their places. The
    way may have turned since then, so both places are looked at."""

    for key, text in texts.items():
        index, _, name = key.partition("/")
        folder = plan.folders[int(index)]
        source, target = folder.source / name, folder.target / name
        stages = _stage_of(source, operation), _stage_of(target, operation)
        try:
            if not any(map(path_present, stages)):
                continue
            after = relocate_playlist(source, text.before, target, folder=folder.source)
            for stage, data in zip(stages, (text.before, after), strict=True):
                if path_present(stage):
                    _assert_no_reparse_components(stage)
                    if data.startswith(stage.read_bytes()):
                        stage.unlink()
        except (MetadataMutationError, PlaylistFormatError, OSError):
            _LOG.warning("A copy of a playlist couldn't be removed.", exc_info=True)


def _write_playlist(path: Path, data: bytes, operation: str, modified: int | None = None) -> None:
    """Write a new file beside its place first. A name that is taken stays as it is."""

    stage = _stage_of(path, operation)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _assert_no_reparse_components(path)
        if path_present(stage):
            raise _Stays(TAKEN)  # not a copy of this operation (``_remove_stages``)
        stream = stage.open("xb")
        try:
            with stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            if modified is not None:
                os.utime(stage, ns=(modified, modified))
            if stage.read_bytes() != data:
                raise _Stays(UNSURE)
            exact_files.move(stage, path, (len(data), _sha256(data)))
        except (OSError, _Stays) as error:
            with suppress(OSError):
                stage.unlink(missing_ok=True)
            if isinstance(error, FileExistsError):
                raise _Stays(TAKEN) from error
            raise
    except MetadataMutationError as error:
        raise _Stays(LINK) from error
    except OSError as error:
        _refuse(error, path)
    if _read_playlist(path) != data:
        raise _Stays(UNSURE)


def _require_free(path: Path) -> None:
    """A playlist that another program has open can't go. Then no second one is written either."""

    try:
        os.close(open_for_change(path, delete=True, share_delete=False))
    except OSError as error:
        _refuse(error, path)


def _swap_playlist(
    path: Path, data: bytes, operation: str, new: Path, written: bytes, *, mine: bool
) -> None:
    """Remove the old playlist. If that is refused, the new one that BeatNeat wrote (``mine``) goes
    again, so that the file is in its old place only."""

    facts = new.lstat()
    try:
        _remove_playlist(path, data, operation, keep=new, kept=written)
    except _Stays as reason:
        if not (path_present(path) and path_present(new)):
            raise
        try:
            if not mine or not exact_files.looks_same(facts, new.lstat()):
                raise _Stays(CHANGED)
            _remove_playlist(new, written, operation, keep=path, kept=data)
        except _Stays:
            raise _Stays(f"{reason} {IN_BOTH}") from reason
        _remove_emptied(new.parent, (PurePosixPath(),))
        raise


def _remove_playlist(path: Path, data: bytes, operation: str, *, keep: Path, kept: bytes) -> None:
    """Remove exactly the text the journal keeps, while the playlist that replaces it is held."""

    facts = path.lstat()
    identity = PathIdentity(path, len(data), facts.st_mtime_ns, _sha256(data))
    _remove_held(identity, facts, operation, keep=keep, kept=(len(kept), _sha256(kept)))


def _remove_held(
    identity: PathIdentity,
    facts: os.stat_result,
    operation: str,
    *,
    keep: Path,
    kept: tuple[int, str],
) -> None:
    """Remove exactly this file while the one that replaces it is held."""

    from beatneat.application.filename_rename import FilenameRenameError, _remove_verified_source

    path = identity.path
    try:
        with exact_files.hold(keep, kept) as held:
            _remove_verified_source(path, identity, facts, operation_id=operation, keep=held)
    except FilenameRenameError as error:
        why = error.__cause__
        if isinstance(why, OSError) and not isinstance(why, exact_files.Changed):
            _refuse(why, path)
        raise _Stays(CHANGED) from error
    except exact_files.Changed as error:
        raise _Stays(UNSURE) from error
    except OSError as error:
        _refuse(error, keep)


def _put_playlist_back(moved: Path, original: Path, text: _PlaylistText, operation: str) -> None:
    if not path_present(moved):
        if path_present(original) and _read_playlist(original) == text.before:
            return  # an earlier run did it
        raise _Stays(GONE)
    written = _read_playlist(moved)
    if _sha256(written) != text.after_sha256:
        raise _Stays(CHANGED_SINCE)
    mine = not path_present(original)
    if mine:
        _require_free(moved)
        _write_playlist(original, text.before, operation, text.modified_time_ns)
    elif _read_playlist(original) != text.before:
        raise _Stays(TAKEN)
    _swap_playlist(moved, written, operation, original, text.before, mine=mine)


def _remove_emptied(folder: Path, names: Collection[PurePosixPath]) -> list[str]:
    """Remove the album's old folder and its subfolders, each only if it is empty. Return those
    that are gone; "." is the album's folder itself."""

    gone = []
    for name in sorted(names, key=lambda item: (-len(item.parts), item)):
        place = folder / name
        try:
            _assert_no_reparse_components(place)
            if path_present(place):
                place.rmdir()
        except (MetadataMutationError, OSError):
            continue  # something is in it, or a program has it open
        gone.append(str(name))
    return gone


def _plan_of(events: tuple[FolderRestEvent, ...]) -> FolderRestPlan:
    return FolderRestPlan.from_document(events[0].plan)


def _playlist_texts(events: tuple[FolderRestEvent, ...]) -> dict[str, _PlaylistText]:
    return {
        key: _PlaylistText.from_document(value)
        for event in events
        if event.phase == "PLAYLISTS"
        for key, value in event.details.items()
    }


def _never_left(events: tuple[FolderRestEvent, ...]) -> frozenset[str]:
    """The files the songs left behind: another file may have their name in the new folder."""

    last = next((event for event in reversed(events) if event.phase == "MOVED"), None)
    return frozenset() if last is None else _stayed(last)


def _stayed(event: FolderRestEvent) -> frozenset[str]:
    """The files in their old place. One that was gone may come back: a later change moved it."""

    stayed = cast(list[list[object]], event.details.get("stayed", []))
    return frozenset(
        f"{index}/{name}" for index, name, reason in stayed if reason not in {UNSURE, GONE}
    )


def _removed(events: tuple[FolderRestEvent, ...]) -> list[list[object]]:
    """The folders that went with the last move, each with its album's number."""

    last = next((event for event in reversed(events) if event.phase == "MOVED"), None)
    return [] if last is None else cast(list[list[object]], last.details.get("removed", []))


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _outcome(event: FolderRestEvent) -> FolderRestOutcome:
    stayed = cast(list[list[object]], event.details.get("stayed", []))
    return FolderRestOutcome(
        moved=int(cast(int, event.details.get("moved", 0))),
        stayed=tuple((str(name), str(reason)) for _folder, name, reason in stayed),
        back=event.phase == "UNDONE",
        reason=str(event.details.get("reason", "")),
        waiting=event.phase in OPEN_PHASES,
    )


__all__ = [
    "COMES_BACK",
    "FolderRestOutcome",
    "FolderRestService",
    "move_file",
    "moved_along_line",
    "together",
]
