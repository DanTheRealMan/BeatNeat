"""One transaction, one recovery and one Undo for every repair that replaces a song's file (0.9.1).

The trim and the other lossless repairs (``audio_repair_operations``), the MPEG Layer II conversion
(``mp2_in_mp3_operations``) and the RIFF-wrapped MP3 remux (``riff_wrapped_mp3_operations``) each
have a journal and their own way to make and to register the new file. Everything else is here.
``recovery_transaction`` has the file steps and the table of what the files say.

**The repair.** ``STARTED`` -> the new file is made and proven beside the song, ``STAGED`` -> the
original is copied to the backup folder and leaves its place, ``ORIGINAL_RECOVERED`` -> the new file
takes the place and the Library follows, ``REPAIRED`` (``CONVERTED``). Right before the song leaves
its place the program looks once more: it still holds the writing role, the journal entry is still
its own, and the backup copy is there. After a sleep one of these can be wrong, and then the song
stays.

**After a stop, or a step that failed** (:meth:`MediaRepairs.recover` at each start, the failed
repair itself, and Undo of an open entry) the files decide, never the journal alone:

* The original is at its place: ``FAILED``, and nothing is lost.
* The new file is at its place: the repair is finished.
* The place is empty and BeatNeat emptied it: the original goes back, from its hidden file or from
  the backup copy.
* BeatNeat moved the song since: the same, where it is now.
* What left its place was not the original but a song that had just changed: it goes back as it is,
  and the entry is ``FAILED``.
* Anything else (a person moved or deleted the song, another file has its place, a drive does not
  answer): nothing is written or removed, and the entry stays open with the reason and the place of
  the backup copy. Each start looks again.

Recovery never renames or removes a backup copy. A copy that is not needed does no harm. A look
never takes knowledge away: every event of an entry counts, not only the last one.

**Undo** is the same replacement, the other way round, with the same rules. It journals first what
it is about to do (``UNDO_FAILED`` with ``undo_began``, which ``UNDONE`` or the reason then
follows), so the next start can finish it. One entry is undone once, also when several ask at the
same time.

**The Library** gets back an approval or a fingerprint link only for the very bytes they were given
for (:meth:`MediaRepairs._follow_back`). When it could not be updated, such as while another program
kept it locked, the files stay as they are and the entry stays open with ``library_behind``. The
next start updates it. A scan that came first has read the file as a new one, so the record first
becomes again what it was right before the file changed (``db.trimmed_audio.as_it_was``).
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Final
from weakref import WeakValueDictionary

from beatneat.application import recovery_availability as availability
from beatneat.application.companion_files import path_present
from beatneat.application.external_edits import external_edit
from beatneat.application.filename_playlist_recovery import guard_rename_paths
from beatneat.application.filesystem_safety import visibility_at
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.application.mutation_plan import SourceIdentity
from beatneat.application.song_turns import HELD, SONG_IN_USE
from beatneat.application.song_turns import LOCK as _LOCK
from beatneat.application.song_turns import song_key as _song
from beatneat.automation.recovery_transaction import (
    SongChanged,
    Standing,
    Swap,
    copy_to_backup,
    discard,
    discard_new,
    discard_old,
    give_back,
    hidden_name,
    is_write_protected,
    looked,
    not_registered,
    on_disk,
    ours,
    put_in_place,
    remembering,
    require_publication_without_replace,
    seen,
    stage_copy,
    standing,
    take_off,
    words,
)
from beatneat.automation.repair_owners import (
    at_work,
    looked_at_again,
    still_writing,
    this_program,
)
from beatneat.db.inventory_path_history import places_since
from beatneat.db.newer_song_changes import newer_song_change
from beatneat.db.plex_repair_journal import (
    JournalEntry,
    JournalSpec,
    NewJournalEvent,
    RepairJournal,
    validate_hex_id,
)
from beatneat.db.trimmed_audio import as_it_was
from beatneat.domain.not_in_library import NO_RECORD
from beatneat.platform_paths import managed_path

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

type Snapshot = tuple[int, int]  # a file's size and modification time
type Progress = Callable[[int, int, str], None]

_UNFINISHED: Final = ("STARTED", "STAGED", "ORIGINAL_RECOVERED")
_IN_BACKUP: Final = "The original is in the backup folder."
_CHANGED: Final = f"{SongChanged()} Nothing was repaired."
_PROTECTED: Final = "This song is write-protected. Remove the protection, then {} it."
_BACK: Final = "The original file is back."
_BUSY: Final = SONG_IN_USE
_TO_SCAN: Final = "The Library could not be updated for 1 song: scan its folder."
# What an older BeatNeat journaled when neither file got the place.
_UNPLACED: Final = frozenset({"kept_in_recovery", "name_taken"})
# How long an Undo waits for another one of the same entry. A limit, because the other one may wait
# for a write that this one belongs to.
_TURN_SECONDS: Final = 120.0
_STILL_WORKING: Final = (
    "A BeatNeat program is still working on this song. Wait until it has finished, or close that "
    "program, and then undo it."
)


class _Turn:
    """The lock of one entry; it goes with its last user."""

    def __init__(self) -> None:
        self.lock = threading.Lock()


_TURNS: Final[WeakValueDictionary[str, _Turn]] = WeakValueDictionary()
_RUNNING: Final = HELD  # the confirmations being carried out now, and their songs


class MediaRepairs:
    """What the repairs share (see the module). Each journal's kind of repair is a subclass."""

    SPEC: ClassVar[JournalSpec]
    NAMESPACE: ClassVar[str]  # its folder in the backup folder
    OPERATION: ClassVar[str]  # what its automation operations' names begin with
    WHAT: ClassVar[str]  # its name in messages
    ID: ClassVar[str] = "repair_id"
    DONE: ClassVar[str] = "REPAIRED"
    STAGE: ClassVar[str] = "stage"  # the new file's mark in its hidden name
    BOUND: ClassVar[tuple[str, ...]] = ("action",)  # what a confirmation binds of each item
    # The details that name the repaired file's own backup copy after an Undo.
    PARKED: ClassVar[tuple[str, str]] = ("mp3_recovery_path", "mp3_sha256")

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    # -- what each kind of repair does its own way -----------------------------------------------

    def _noun(self, started: Mapping[str, Any]) -> str:
        return "repair"

    def _done(
        self, started: Mapping[str, Any], staged: Mapping[str, Any]
    ) -> tuple[str, dict[str, Any]]:
        """The finished entry's message, and what its details say besides the common ones."""

        raise NotImplementedError

    def _follow(
        self, started: Mapping[str, Any], staged: Mapping[str, Any], place: Path
    ) -> dict[str, Any]:
        """The Library follows the new file at ``place``."""

        return self._rescan(place)

    def _follow_original(
        self, started: Mapping[str, Any], place: Path, previous: Snapshot
    ) -> dict[str, Any]:
        """The Library, which has the repaired file's record (``previous``), follows the original
        back."""

        return self._rescan(place)

    def _outdated_original(self, started: Mapping[str, Any], place: Path) -> dict[str, Any]:
        """The same for a song that had changed since its scan: what the record had was given for
        other bytes."""

        return self._rescan(place)

    def _remembered(self, started: Mapping[str, Any], place: Path) -> dict[str, Any] | None:
        """What to journal of the song's record before its file changes, for a kind of repair that
        keeps the record's decisions."""

        return None

    # -- the journal -------------------------------------------------------------------------------

    def _journal(self) -> RepairJournal:
        return RepairJournal(self._service.session_factory, self.SPEC)

    def _append(
        self,
        entry: str,
        event: str,
        run: str,
        path: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        from beatneat.application.inbox_rules import check_running_permission

        self._journal().append(
            NewJournalEvent(entry, event, run, path, message, details),
            project=(lambda session: check_running_permission(session, (Path(path),)))
            if event in {"STARTED", "STAGED"}
            else None,
        )

    def _step(
        self, entry: JournalEntry, event: str, message: str, details: dict[str, Any] | None = None
    ) -> JournalEntry:
        """Journal the next step; returns the entry as it is then."""

        try:
            self._append(entry.entry_id, event, entry.run_id, entry.scope, message, details)
        except ValueError as error:  # the journal does not take this step any more
            raise OSError("Another BeatNeat program went on with this song.") from error
        return replace(entry, state=event, message=message, outcome=details or {})

    @contextmanager
    def _working(
        self,
        item: Mapping[str, Any],
        *,
        run: str,
        backup: Path | None,
        message: str,
        **details: Any,
    ) -> Iterator[JournalEntry]:
        """A new entry at ``STARTED``. Nobody else touches it before this block ends. ``backup``:
        None for a repair that makes no copy."""

        identifier, path, now = uuid.uuid4().hex, str(item["path"]), datetime.now(UTC)
        started = {
            "path": path,
            "size_bytes": item["size_bytes"],
            "modified_time_ns": item["modified_time_ns"],
            "sha256": item["sha256"],
            "recovery_root": None if backup is None else str(backup / self.NAMESPACE),
            "program": this_program(self._service.session_factory),
            # What the Library knew of the file: its decisions are bound to it.
            "recorded_snapshot": self.library_snapshot(Path(path)),
            **details,
        }
        with availability.running(identifier):
            self._append(identifier, "STARTED", run, path, message, started)
            yield JournalEntry(identifier, run, path, "STARTED", message, now, now, started, {}, 1)

    def journal(
        self, *, run_id: str | None = None, limit: int = 200, before: int | None = None
    ) -> dict[str, Any]:
        entries = self._journal().recent_page(limit=limit, run_id=run_id, before=before)
        return {
            "entries": [entry.document() for entry in entries],
            "count": len(entries),
            "runs": self._journal().runs(limit=20) if before is None else [],
            **({"next_before": entries[-1].last_sequence} if len(entries) == limit else {}),
            "interrupted": [entry.entry_id for entry in entries if entry.state in _UNFINISHED],
        }

    # -- a preview and its confirmed batch ---------------------------------------------------------

    def _ffmpeg(self) -> str | None:
        from beatneat.audio.quality_analysis import resolve_ffmpeg

        return resolve_ffmpeg(self._service._settings().ffmpeg_executable)

    def _backup(self) -> Path | None:
        directory = self._service._settings().backup_directory
        return Path(str(directory)).expanduser().resolve(strict=False) if directory else None

    def _confirm(self, ready: Sequence[Mapping[str, Any]], bound: object) -> str:
        """What one preview binds: the files, what is done with them, the settings, and each file's
        newest journal event. Every execution journals its files, so a confirmation is good for
        one, also after an Undo gave a file its old bytes and time back."""

        names = ("path", "sha256", "size_bytes", "modified_time_ns", *self.BOUND)
        newest = self._journal().newest_sequences([str(item["path"]) for item in ready])
        payload = json.dumps(
            {
                "bound": bound,
                "items": [{name: item.get(name) for name in names} for item in ready],
                "journal": [newest.get(str(item["path"]), 0) for item in ready],
            },
            sort_keys=True,
            default=str,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]

    def _envelope(
        self, items: list[dict[str, Any]], settings: dict[str, Any], backup: Path | None
    ) -> dict[str, Any]:
        """A preview's answer: its items, the room they need, and the confirmation that binds
        them."""

        for item in items:
            if item["status"] == "ready" and is_write_protected(Path(str(item["path"]))):
                item.update(
                    status="refused", reason="write_protected", error=_PROTECTED.format("repair")
                )
        ready = [item for item in items if item["status"] == "ready"]
        capacity = None
        if ready and backup is not None:
            from beatneat.automation.serialization import jsonable

            capacity = jsonable(
                self._service._recovery_capacity(
                    backup,
                    planned_file_count=len(ready),
                    planned_bytes=sum(int(item["size_bytes"]) for item in ready),
                    reserve=False,
                )
            )
        return {
            "items": items,
            "count": len(items),
            "ready_count": len(ready),
            "settings": settings,
            "recovery_folder": None if backup is None else str(backup / self.NAMESPACE),
            "recovery_capacity": capacity,
            "confirmation_id": self._confirm(ready, settings) if ready else None,
            "executable": bool(ready),
            "media_changed": False,
        }

    def _execute_confirmed(
        self,
        current: Mapping[str, Any],
        confirmation_id: str,
        carry_out: Callable[[dict[str, Any], str, Path], dict[str, Any]],
        is_cancelled: Callable[[], bool] | None,
        progress: Progress | None,
    ) -> dict[str, Any]:
        """Carry out each ready item of an unchanged preview, one complete file at a time."""

        with _one_at_a_time(confirmation_id) as free:
            if not free:
                raise ValueError("This confirmation is already being carried out.")
            ready = [item for item in current["items"] if item["status"] == "ready"]
            # The journal may have gone on since ``current`` was made.
            if not ready or self._confirm(ready, current["settings"]) != confirmation_id:
                raise ValueError(
                    f"The confirmation does not match the current {self.WHAT} preview."
                )
            backup = self._backup()
            if backup is None:  # narrowed: a ready item needs one
                raise ValueError("Choose a backup folder in Settings first.")
            self._service._require_recovery_capacity(
                self._service._recovery_capacity(
                    backup,
                    planned_file_count=len(ready),
                    planned_bytes=sum(int(item["size_bytes"]) for item in ready),
                )
            )
            run = uuid.uuid4().hex
            results: list[dict[str, Any]] = []
            for number, item in enumerate(ready, start=1):
                if is_cancelled is not None and is_cancelled():
                    results.append(self._not_started(item["path"]))
                    continue
                if progress is not None:
                    progress(number - 1, len(ready), Path(item["path"]).name)
                if is_cancelled is not None and is_cancelled():
                    results.extend(
                        self._not_started(other["path"]) for other in ready[number - 1 :]
                    )
                    break
                started = time.monotonic()
                result = carry_out(item, run, backup)
                result["elapsed_seconds"] = round(time.monotonic() - started, 3)
                results.append(result)
            if progress is not None and not any(item.get("cancelled") for item in results):
                progress(len(ready), len(ready), "done")
        left_out = [item for item in current["items"] if item["status"] != "ready"]
        return self._outcome(run, results, left_out)

    @staticmethod
    def _not_started(path: object) -> dict[str, Any]:
        """A file the batch was cancelled before."""

        return {"path": str(path), "state": "not_started", "cancelled": True}

    def _outcome(
        self, run: str | None, results: list[dict[str, Any]], left_out: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """What a batch did; ``run`` is None when it was cancelled before it began."""

        def of_run(operation: str) -> dict[str, Any] | None:
            if run is None:
                return None
            return {"operation": f"{self.OPERATION}.{operation}", "arguments": {"run_id": run}}

        counts: dict[str, int] = {}
        for result in results:
            counts[str(result["state"])] = counts.get(str(result["state"]), 0) + 1
        repaired = [str(result["path"]) for result in results if result["state"] == self.DONE]
        return {
            "run_id": run,
            "results": results,
            "counts": counts,
            **({"cancelled": True} if counts.get("not_started") else {}),
            "repaired_count": len(repaired),
            "failed_count": counts.get("FAILED", 0),
            # Not settled: each start, and Undo, looks at them again.
            "kept_in_recovery_count": sum(counts.get(state, 0) for state in _UNFINISHED),
            "not_ready": left_out,
            "journal": of_run("journal"),
            "undo": of_run("undo"),
            "next_step": (
                {
                    "operation": "plex.check.resync",
                    "arguments": {"paths": repaired},
                    "note": "Plex reads the repaired files when it rescans them.",
                }
                if repaired
                else None
            ),
            "media_changed": bool(repaired),
        }

    # -- the repair of one file --------------------------------------------------------------------

    @staticmethod
    def _alone(item: Mapping[str, Any], repair: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        """Carry out ``repair`` of a song that nobody protected and that no other repair works on.
        Any other song is refused before anything starts."""

        path = Path(str(item["path"]))
        with _one_at_a_time(_song(path)) as free:
            if free and not is_write_protected(path):
                return repair()
        code, problem = "busy", _BUSY
        if free:
            code, problem = "write_protected", _PROTECTED.format("repair")
        return {"path": str(path), "state": "FAILED", "code": code, "error": problem}

    def _swap_in(
        self,
        entry: JournalEntry,
        *,
        backup: Path,
        place: Path,
        staged: Path,
        made: SourceIdentity,
        message: str,
        details: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Put the verified new file ``staged`` (``made``) in the song's place (see the module).
        ``details``: what else ``STAGED`` keeps. Never raises."""

        started, original = entry.started, str(entry.started["sha256"])
        aside = hidden_name(place, entry.entry_id, "original")
        sizes = (int(started["size_bytes"]), made.size_bytes)
        swap = Swap(place, original, made.sha256_hex, staged, aside, sizes)
        copy = backup / self.NAMESPACE / entry.entry_id / place.name
        files = {
            "place": str(place),
            "staged_path": str(staged),
            "staged_sha256": made.sha256_hex,
            "recovery_path": str(copy),
            "recovery_sha256": original,
            "aside_path": str(aside),
        }
        known = {**files, "staged_size_bytes": made.size_bytes, **details}
        leaves = taken_off = False
        try:
            entry = self._step(entry, "STAGED", message, known)
            require_publication_without_replace(staged)
            size, modified = int(started["size_bytes"]), int(started["modified_time_ns"])
            copy_to_backup(place, copy, size=size, modified=modified, sha256=original)
            self._require_own(entry, swap, copy, size)
            swap = replace(swap, visibility=visibility_at(place))
            leaves = True
            take_off(swap)
            taken_off = True
            entry = self._step(entry, "ORIGINAL_RECOVERED", _IN_BACKUP, files)
            put_in_place(swap)
            result = self._finish(entry, known, swap, place)
        except SongChanged:
            result = self._closed(entry, swap, place, copy, _CHANGED)
        except Exception as error:
            if leaves:
                # A new file that is not there when its turn comes never took the place.
                knows = {
                    "taken_off": taken_off,
                    "never_placed": taken_off and isinstance(error, FileNotFoundError),
                }
                result = self._settle(entry, known, problem=words(error), **knows)
            else:
                left: list[dict[str, Any]] = []
                discard(staged, made.sha256_hex, left)
                result = self._refused(entry, words(error), "recovery_failed", left_behind=left)
        return {"path": entry.scope, self.ID: entry.entry_id, **result}

    def _refused(
        self, entry: JournalEntry, problem: str, code: str, **details: Any
    ) -> dict[str, Any]:
        """The song was never touched: the entry ends with the reason."""

        message = f"The {self._noun(entry.started)} was refused; nothing changed: {problem}"
        with suppress(Exception):  # then the next start finds the original and closes the entry
            self._step(entry, "FAILED", message, {"code": code, **_given(details)})
        refused: dict[str, Any] = {"state": "FAILED", "code": code, "error": problem}
        if code == "source_changed":
            refused.update(
                external_edit(
                    self._service._settings(),
                    self._service.session_factory,
                    Path(entry.scope),
                    entry.started["size_bytes"],
                    entry.started["modified_time_ns"],
                    entry.started["sha256"],
                )
            )
        return refused

    def _require_own(self, entry: JournalEntry, swap: Swap, copy: Path, size: int) -> None:
        """The last look before a song leaves its place: the computer may have slept since the last
        step, and another program may have settled this entry or taken the writing role."""

        newest = self._journal().entry(entry.entry_id)
        if (
            newest is None
            or newest.state != entry.state
            or newest.outcome.get("aside_path") != str(swap.aside)
            or not still_writing(self._service.session_factory)
        ):
            raise OSError("Another BeatNeat program took over while this one waited.")
        if copy.stat().st_size != size:
            raise OSError(f"The copy in the backup folder is not complete: {copy}")

    def _finish(
        self, entry: JournalEntry, staged: Mapping[str, Any], swap: Swap, place: Path
    ) -> dict[str, Any]:
        """The new file is at ``place``: the Library follows, and the entry closes."""

        started, copy = entry.started, str(staged.get("recovery_path"))
        if entry.state == "STAGED":
            entry = self._step(entry, "ORIGINAL_RECOVERED", _IN_BACKUP, _files(staged))
        registration = self._registered(lambda: self._followed(started, staged, place))
        left: list[dict[str, Any]] = []
        discard_new(swap, left)
        discard_old(swap, left, Path(copy))
        there = place.stat()
        message, more = self._done(started, staged)
        facts = {"recovery_path": copy, "registration": registration}
        details = {
            **facts,
            "sha256": swap.new,
            "size_bytes": there.st_size,
            "modified_time_ns": there.st_mtime_ns,
            "original_sha256": swap.old,
            **_given({"left_behind": left}),
            **more,
        }
        if place != Path(entry.scope):
            details["place"] = str(place)
        try:
            if not _behind(registration):
                self._step(entry, self.DONE, message, details)
            elif not entry.outcome.get("library_behind"):
                waiting = {"library_behind": True, "problem": _TO_SCAN}
                self._step(
                    entry, "ORIGINAL_RECOVERED", f"{message} {_TO_SCAN}", {**details, **waiting}
                )
        except Exception as error:
            return {
                **facts,
                "state": entry.state,
                "code": "not_journaled",
                "error": f"The {self._noun(started)} is done, but that could not be recorded: "
                f"{words(error)}",
            }
        return {
            **facts,
            "state": self.DONE,
            "before_sha256": swap.old,
            "before_size_bytes": int(started["size_bytes"]),
            "after_sha256": swap.new,
            "after_size_bytes": there.st_size,
        }

    # -- the recovery ------------------------------------------------------------------------------

    def recover(self) -> int:
        """Look at everything this journal has open, as each start does before any other write;
        returns how many entries were looked at. One that cannot be settled stops no other."""

        journal, backup, examined = self._journal(), self._backup(), 0
        with availability.recovery_run(), remembering() as looks:
            for entry in journal.head_entries((*_UNFINISHED, "UNDO_FAILED")):
                if not looked_at_again(entry.state, entry.outcome):
                    continue
                with suppress(Exception), self._turn(entry.entry_id):
                    entry = journal.entry(entry.entry_id) or entry
                    with _one_at_a_time(*self._songs(entry)) as free:
                        if not free or at_work(self._service.session_factory, entry):
                            continue
                        examined += 1
                        looks.begin(entry.outcome.get("looked"))
                        if entry.state != "UNDO_FAILED":
                            self._settle_from_journal(entry)
                        elif backup is not None:
                            self._undo_done(entry, backup)
            for entry, staged in journal.failed_after("STAGED"):
                with suppress(Exception):
                    self._look_for_original(entry, self._swap(entry, staged))
            for item in journal.left_behind():
                digest, copy = item.get("sha256"), _path(item.get("copy"))
                discard(_path(item.get("path")), None if digest is None else str(digest), [], copy)
        return examined

    @staticmethod
    def _look_for_original(entry: JournalEntry, swap: Swap) -> None:
        """A closed entry whose song is still under its hidden name goes back: another program
        closed it in the very moment in which this one took the song off its place. Not a hidden
        file that the closing itself could not remove: the song was seen at its place then."""

        aside = swap.aside
        if aside is None or not availability.drives_answer(aside) or not path_present(aside):
            return
        if any(item.get("path") == str(aside) for item in entry.outcome.get("left_behind") or ()):
            return
        if seen(swap.place, swap.old) is None:
            give_back(swap)
        if seen(swap.place, swap.old) == swap.old:
            discard_old(swap, [])
            discard_new(swap, [])

    def _settle_from_journal(self, entry: JournalEntry, *, asked: bool = False) -> dict[str, Any]:
        """:meth:`_settle` with all that the journal knows of the entry, from its first event on."""

        staged: dict[str, Any] = {}
        taken_off = never_placed = False
        for event in self._journal().events(entry.entry_id):
            if event.event_type == "STAGED":
                staged = dict(event.details)
            elif event.event_type == "ORIGINAL_RECOVERED":
                # One with a problem was written by a look, a resumed one by an Undo of 0.9.0.
                # Neither says that the song had left its place.
                taken_off |= not {"problem", "resumed"} & set(event.details)
                never_placed |= bool(_UNPLACED & set(event.details))
        return self._settle(
            entry, staged, asked=asked, taken_off=taken_off, never_placed=never_placed
        )

    def _swap(self, entry: JournalEntry, staged: Mapping[str, Any]) -> Swap:
        """The replacement an entry is about, as it journaled it at ``STAGED``."""

        place, original = Path(entry.scope), str(entry.started.get("sha256") or "")
        size = entry.started.get("size_bytes")
        if not staged:  # the new file can be there, unfinished
            hidden = hidden_name(place, entry.entry_id, self.STAGE)
            return Swap(place, original, "", hidden, None, _sizes(size))
        place = _path(staged.get("place")) or place
        return Swap(
            place,
            original,
            str(staged.get("staged_sha256") or ""),
            _path(staged.get("staged_path")),
            # An older BeatNeat had none; the way back needs one.
            _path(staged.get("aside_path")) or hidden_name(place, entry.entry_id, "original"),
            _sizes(size, staged.get("staged_size_bytes")),
        )

    def _elsewhere(self, entry: JournalEntry) -> Callable[[str], Path | None]:
        """Where BeatNeat moved a file with these bytes to since, from the entry's place."""

        def find(digest: str) -> Path | None:
            places = self._places(entry)
            return next((place for place in places if seen(place, digest) == digest), None)

        return find

    def _places(self, entry: JournalEntry) -> list[Path]:
        with self._service.session_factory() as session:
            return places_since(session, Path(entry.scope), entry.started_at)

    def _songs(self, entry: JournalEntry) -> set[str]:
        """The places of an entry's song, as keys of :func:`_one_at_a_time`."""

        return {_song(place) for place in (Path(entry.scope), *self._places(entry))}

    def _moved_by_somebody(
        self, entry: JournalEntry, place: Path, digest: str, size: int
    ) -> Path | None:
        """The same bytes as a file of the same folder, or where the Library found them since:
        somebody renamed or moved the song. One that the Library knew before is another copy."""

        from beatneat.db.inventory_path_history import same_size_since

        with self._service.session_factory() as session:
            known = same_size_since(session, size, entry.started_at)
        with suppress(OSError):
            for path in sorted(place.parent.iterdir()):
                if path.name[0] != "." and path not in known and path.lstat().st_size == size:
                    known[path] = True
        for path, since in known.items():
            with suppress(OSError):  # a file that cannot be read proves nothing
                if since and path != place and seen(path, digest) == digest:
                    return path
        return None

    def _newer(self, entry: JournalEntry, place: Path) -> str:
        """0.9.10: which newer change of BeatNeat took the song away and is undone first, if any."""

        return newer_song_change(
            self._service.session_factory, (Path(entry.scope), place), entry.started_at
        )

    def _nowhere(self, entry: JournalEntry, place: Path, digest: str, size: Any) -> bool:
        """Whether nobody can say where the song of an empty place is: BeatNeat didn't move it,
        and neither its folder nor the Library has these bytes. Then a person who presses Undo
        gets the original back, as before 0.9.1. A start never acts on this. 0.9.10: after a
        conversion or a removal of BeatNeat it is known: that change is undone first."""

        if self._places(entry) or self._newer(entry, place):
            return False
        return size is None or self._moved_by_somebody(entry, place, digest, int(size)) is None

    def _settle(
        self,
        entry: JournalEntry,
        staged: Mapping[str, Any],
        *,
        problem: str = "",
        asked: bool = False,
        taken_off: bool = False,
        never_placed: bool = False,
    ) -> dict[str, Any]:
        """Close an unfinished entry on what the files say, or leave it open (see the module).
        ``problem``: the step that just failed. ``asked``: a person's Undo, so that an original
        that goes back ends the entry ``UNDONE``. ``taken_off``, ``never_placed``: what else is
        known (``recovery_transaction.standing``)."""

        swap, elsewhere = self._swap(entry, staged), self._elsewhere(entry)
        knows = {"taken_off": taken_off, "never_placed": never_placed}
        copy, put_back, promised = _path(staged.get("recovery_path")), False, False
        size, noun = int(entry.started.get("size_bytes") or 0), self._noun(entry.started)
        # A stop between these two steps leaves open who took the song: BeatNeat or a person. An
        # older BeatNeat kept no hidden original either, so there the person has to say it.
        unclear = bool(staged) and not taken_off and not never_placed
        older = bool(staged) and not staged.get("aside_path")
        try:
            where, place = standing(swap, elsewhere, **knows)
            if entry.outcome.get("library_behind") and where != "new":
                return self._done_before(entry)
            search = where == "gone" and (asked or not (taken_off or never_placed))
            if older and where == "halfway" and swap.aside is not None:
                # Its Undo journaled nothing before the original was back.
                search = seen(swap.aside, swap.old) is None
            if search:
                found = self._moved_by_somebody(entry, swap.place, swap.old, size)
                if found is not None:
                    where, place = "old", found
                elif asked and self._nowhere(
                    entry, swap.place, swap.new, staged.get("staged_size_bytes")
                ):
                    where = "halfway"
            if where == "halfway":
                held = None if swap.aside is None else seen(swap.aside, swap.old)
                give_back(swap, copy)
                put_back = True
                if held not in {None, swap.old} and seen(swap.place) == held:
                    return self._closed(entry, swap, swap.place, copy, _CHANGED)
                where, place = standing(swap, elsewhere)
            if where == "new":
                return self._finish(entry, staged, swap, place)
            promised = where == "taken" and ours(swap, **knows, now=False)
        except Exception as error:
            reason = words(error)
            return self._stays_open(
                entry, staged, swap, problem if reason in problem else f"{problem} {reason}".strip()
            )
        if where == "old":
            return self._closed(entry, swap, place, copy, problem, put_back=put_back, asked=asked)
        if where == "gone":
            by = "BeatNeat did not move it."
            if unclear:
                by = f"it is not known who moved it: BeatNeat stopped during its {noun}."
            if unclear and older:
                by += " If it was not you, Undo puts the original back."
            reason = self._newer(entry, swap.place) or self._moved(entry, swap.place)
            reason = reason or (f"The song is no longer at {swap.place}, and {by}")
        elif promised:
            reason = (
                f"Another file is at {swap.place} now, so the original could not go back. Move or "
                "rename that file. Then Undo, or the next start, puts the original back."
            )
        else:
            reason = f"The file at {swap.place} has changed since."
        code = "name_taken" if where == "taken" else "unsettled"
        return self._stays_open(entry, staged, swap, f"{problem} {reason}".strip(), code)

    def _done_before(self, entry: JournalEntry) -> dict[str, Any]:
        """The new file was in its place, and only the Library had to follow. By now the song has
        changed again or is gone, so there is nothing left to do for it."""

        message = entry.message.removesuffix(f" {_TO_SCAN}")
        self._step(entry, self.DONE, message, _settled(entry.outcome))
        return {"state": self.DONE, "message": message}

    def _closed(
        self,
        entry: JournalEntry,
        swap: Swap,
        place: Path,
        copy: Path | None,
        problem: str,
        *,
        put_back: bool = True,
        asked: bool = False,
    ) -> dict[str, Any]:
        """The original was seen at ``place``, or (``problem`` is ``_CHANGED``) the song that had
        changed is back there: the entry is over, and nothing is lost."""

        left: list[dict[str, Any]] = []
        discard_old(swap, left)
        discard_new(swap, left)
        with suppress(Exception):
            for path in self._older_restores(entry, swap.place, swap.old):
                discard(path, swap.old, left)
        changed = problem == _CHANGED
        why = problem or f"The {self._noun(entry.started)} stopped before it was finished."
        back = "The original is back at its place." if put_back else "The original is at its place."
        if place != Path(entry.scope):
            back = f"The original is at {place}."
        message = why if changed else f"{why} {back}"
        code = "promotion_failed" if problem else "interrupted"
        details = {
            "code": "source_changed" if changed else code,
            "restored": put_back,
            "registration": self._registered(lambda: self._follow_back(entry.started, place, None)),
            **_given({"recovery_path": None if copy is None else str(copy), "left_behind": left}),
        }
        state = "FAILED"
        with suppress(Exception):  # then the next start finds the same, and closes it
            if asked and put_back and entry.state == "STAGED":
                entry = self._step(entry, "ORIGINAL_RECOVERED", _IN_BACKUP, {"resumed": True})
            if asked and entry.state == "ORIGINAL_RECOVERED":
                state = "UNDONE"
                details["already_original"] = not put_back
                details.update(restored_path=str(place), restored_sha256=swap.old)
            if not _behind(details["registration"]):
                self._step(entry, state, message, details)
        told = {"error": message} if problem else {}
        return {**details, "state": state, "message": message, **told}

    def _stays_open(
        self,
        entry: JournalEntry,
        staged: Mapping[str, Any],
        swap: Swap,
        reason: str,
        code: str = "unsettled",
    ) -> dict[str, Any]:
        """Too little is known to close the entry: it says why, and each start looks again. All that
        it said before stays in it, and a look that found nothing new is not journaled."""

        copy = _path(staged.get("recovery_path"))
        held = _held(swap, copy, swap.old)
        message = f"{reason}{held}"
        details = {**_files(staged), "problem": reason, **_given({"looked": looked()})}
        known = bool(held)
        if entry.state == "ORIGINAL_RECOVERED":
            details = {**entry.outcome, **details}
            # A repair without a copy has only the song's own place to ask.
            known = known or availability.drives_answer(copy or Path(entry.scope))
        if entry.outcome.get("library_behind"):
            known = False  # only the Library is missing, and the entry says so
        if known and (message != entry.message or details != entry.outcome):
            with suppress(Exception):
                entry = self._step(entry, "ORIGINAL_RECOVERED", message, details)
        return {
            "state": entry.state,
            "code": code,
            "error": message,
            "restored": False,
            **_given({"recovery_path": None if copy is None else str(copy)}),
        }

    # -- undo --------------------------------------------------------------------------------------

    def _undo(
        self,
        identifiers: Sequence[str] | None,
        run_id: str | None,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
    ) -> dict[str, Any]:
        """Put songs back to their original bytes: the named entries, or all of one run. One that
        fails stops no other. 0.9.9: it counts the songs and stops between two of them; the ones
        left are not in the results, and the same call goes on with them."""

        journal = self._journal()
        if (not identifiers) == (run_id is None):
            raise ValueError(f"Name {self.ID}s or a run_id.")
        if run_id is not None:
            validate_hex_id(run_id, "A run id")
            entries = list(journal.run_entries(run_id))
        else:
            for value in identifiers or ():
                validate_hex_id(value, f"A {self.ID.replace('_', ' ')}")
            found = [journal.entry(value) for value in identifiers or ()]
            entries = [entry for entry in found if entry is not None]
        if not entries:
            raise ValueError(NO_RECORD)
        backup = self._backup()  # an unset folder is never the current folder
        if backup is None and any(map(self._undo_copies, entries)):
            raise ValueError("Choose a backup folder in Settings first.")
        results: list[dict[str, Any]] = []
        stopped = False
        for number, entry in enumerate(entries):
            if progress is not None:
                progress(number, len(entries), Path(entry.scope).name)
            if stopped := is_cancelled is not None and is_cancelled():
                break
            results.append(self._undo_in_turn(entry, backup))
        if progress is not None and not stopped:
            progress(len(entries), len(entries), "done")
        undone = sum(
            result["state"] == "UNDONE" and not result.get("already_undone") for result in results
        )
        return {
            "results": results,
            "count": len(results),
            "undone_count": undone,
            # 0.8.64: an original put back changed media, its Undo recorded or not.
            "media_changed": undone > 0 or any(result.get("restored") for result in results),
            **({"cancelled": True} if stopped else {}),
        }

    def _undo_copies(self, entry: JournalEntry) -> bool:
        """Whether its Undo copies the repaired file to the backup folder first."""

        return True

    def _undo_in_turn(self, entry: JournalEntry, backup: Path | None) -> dict[str, Any]:
        result: dict[str, Any] = {
            "state": entry.state,
            "error": _STILL_WORKING,
            "journaled": False,
        }
        with suppress(TimeoutError), self._turn(entry.entry_id):
            entry = self._journal().entry(entry.entry_id) or entry
            already = entry.state == "UNDONE"
            if not already and not at_work(self._service.session_factory, entry):
                with (
                    _one_at_a_time(*self._songs(entry)) as free,
                    availability.running(entry.entry_id),
                ):
                    if free:
                        result = self._undo_entry(entry, backup)
                if result.get("journaled") is False:  # another program can have undone it meanwhile
                    entry = self._journal().entry(entry.entry_id) or entry
                    already = entry.state == "UNDONE"
            if already:
                result = {
                    "state": "UNDONE",
                    "already_undone": True,
                    "message": f"This {self._noun(entry.started)} is already undone; nothing was "
                    "changed.",
                }
        return {self.ID: entry.entry_id, **result}

    @contextmanager
    def _turn(self, identifier: str) -> Iterator[None]:
        """One at a time for each entry."""

        with _LOCK:
            turn = _TURNS.get(identifier) or _Turn()
            _TURNS[identifier] = turn
        if not turn.lock.acquire(timeout=_TURN_SECONDS):
            raise TimeoutError
        try:
            yield
        finally:
            turn.lock.release()

    def _undo_entry(self, entry: JournalEntry, backup: Path | None) -> dict[str, Any]:
        resumed = {}
        if entry.state in _UNFINISHED:
            resumed = {"resumed": True}
            settled = self._settle_from_journal(entry, asked=True)
            if settled["state"] != self.DONE:
                return {**settled, **resumed}
            entry = self._journal().entry(entry.entry_id) or entry
            if entry.outcome.get("library_behind"):  # still: the Undo settles that, too
                self._done_before(entry)
                entry = self._journal().entry(entry.entry_id) or entry
        if entry.state not in {self.DONE, "RENAMED", "UNDO_FAILED"}:
            return {"state": entry.state, "message": entry.message}
        return {**self._undo_done(entry, backup), **resumed}

    def _undo_done(self, entry: JournalEntry, backup: Path | None) -> dict[str, Any]:
        """Undo a finished repair, or go on with an Undo that stopped."""

        forward, outcome, original = forward_of(entry), entry.outcome, str(entry.started["sha256"])
        done = forward["details"]
        copy = Path(str(done.get("recovery_path")))
        begun = dict(outcome) if outcome.get("undo_began") else {}
        swap = Swap(
            _path(begun.get("place")) or _path(done.get("place")) or Path(entry.scope),
            str(done.get("sha256") or done.get("staged_sha256") or ""),
            original,
            _path(begun.get("restore_path")),
            _path(begun.get("aside_path")),
            _sizes(done.get("size_bytes"), entry.started.get("size_bytes")),
        )
        # An Undo of an older BeatNeat that could put neither file back, and said so.
        older = _given({name: outcome.get(name) for name in ("rollback_path", "rollback_sha256")})
        elsewhere, problem = self._elsewhere(entry), ""
        left: list[dict[str, Any]] = []
        knows: dict[str, bool] = {}
        where: Standing = "unknown"
        place = swap.place
        try:
            guard_rename_paths(self._service.session_factory, (swap.place,))
            knows = {
                "taken_off": bool(begun.get("taken_off")),
                "never_placed": not begun and (bool(older) or self._never_placed(forward)),
            }
            where, place = standing(swap, elsewhere, **knows)
            if begun.get("library_behind") and where != "new":
                # It was done. By now the song has changed again or is gone.
                return self._record_undone(entry, _BACK, _settled(begun))
            if (
                where == "gone"
                and not begun
                and (
                    self._older_undo_took_it(entry, swap, copy)
                    or self._nowhere(entry, swap.place, swap.old, done.get("size_bytes"))
                )
            ):
                where = "halfway"
            if where == "old":
                if is_write_protected(place):
                    raise OSError(_PROTECTED.format("undo"))
                if backup is None:  # narrowed: ``_undo`` asked for one
                    raise OSError("Choose a backup folder in Settings first.")
                # Of an Undo that stopped before its swap: its copy can be half written.
                discard(swap.incoming, None, left)
                discard_new(swap, left)
                discard_old(swap, left)
                entry, swap, begun = self._undo_begins(entry, forward, swap, on_disk(place), backup)
                parked, (size, modified) = Path(begun["parked_path"]), begun["repaired_snapshot"]
                staged = stage_copy(swap.place, copy, original, staging=swap.incoming)
                # Undo can be months later or on a different drive after a rename.
                require_publication_without_replace(staged)
                copy_to_backup(swap.place, parked, size=size, modified=modified, sha256=swap.old)
                self._require_own(entry, swap, parked, size)
                swap = replace(swap, visibility=visibility_at(swap.place))
                take_off(swap)
                knows["taken_off"] = begun["taken_off"] = True
                details = {**begun, "forward": forward}
                entry = self._step(entry, "UNDO_FAILED", entry.message, details)
                where = "halfway"
            if where == "halfway":
                held = None if swap.aside is None else seen(swap.aside, swap.old)
                if held not in {None, swap.old}:
                    give_back(swap)
                    raise SongChanged
                swap = self._ready_to_undo(entry, swap, copy)
                put_in_place(swap)
                where, place = "new", swap.place
        except Exception as error:
            problem = words(error)
            where = "unknown"
            with suppress(Exception):
                where, place = standing(swap, elsewhere, **knows)
                if where == "halfway":
                    give_back(swap, _path(begun.get("parked_path")))
                    where, place = standing(swap, elsewhere)
            if isinstance(error, SongChanged):
                where = "old"  # the person's song, back at its place
        if where == "new":
            return self._undone(entry, forward, swap, place, begun, left)
        parked_copy = self._parked(swap, begun)
        if where == "old":
            discard_new(swap, left)
            discard_old(swap, left)
            begun = {}  # the files are as they were before this Undo
            problem += " Nothing was changed."
        else:
            problem = (problem or self._why_not(entry, swap, where)) + _held(swap, copy, original)
        message = f"The Undo stopped. {problem}"
        seen_now = looked() or outcome.get("looked")
        journaled = entry.message == message and outcome.get("looked") == seen_now
        journaled = journaled or bool(begun.get("library_behind"))
        details = {**older, **begun, "forward": forward, "problem": problem}
        details.update(_given({"left_behind": left, "looked": seen_now}))
        with suppress(Exception):
            if not journaled:
                self._step(entry, "UNDO_FAILED", message, details)
                journaled = True
        return {
            "state": "UNDO_FAILED" if journaled else entry.state,
            "error": problem,
            "journaled": journaled,
            **older,
            **parked_copy,
        }

    def _never_placed(self, forward: Mapping[str, Any]) -> bool:
        """Whether an older BeatNeat journaled that its repair left the place empty: it said that
        neither file got it, or the new file is still hidden beside it."""

        details = forward["details"]
        if forward["state"] != "ORIGINAL_RECOVERED":
            return False
        waiting, digest = _path(details.get("staged_path")), str(details.get("staged_sha256"))
        return bool(_UNPLACED & set(details)) or (
            waiting is not None and seen(waiting, digest) == digest
        )

    def _ready_to_undo(self, entry: JournalEntry, swap: Swap, copy: Path) -> Swap:
        """``swap`` with the original beside the place: as the Undo left it, or made again."""

        incoming = swap.incoming or next(
            iter(self._older_restores(entry, swap.place, swap.new)), None
        )
        if incoming is None or seen(incoming, swap.new) != swap.new:
            incoming = incoming or hidden_name(swap.place, entry.entry_id, "restore")
            discard(incoming, None, [])  # an unfinished one, after a stop right here
            stage_copy(swap.place, copy, swap.new, staging=incoming)
        return replace(swap, incoming=incoming)

    @staticmethod
    def _older_restores(entry: JournalEntry, place: Path, original: str) -> list[Path]:
        """Copies of the original that an Undo of 0.9.0 left beside the place. Its journal does not
        name them, so their names and their bytes do."""

        if entry.started.get("program"):
            return []  # every newer Undo journals its files
        token = uuid.uuid4().hex
        before, after = hidden_name(place, token, "restore").name.split(token)
        found = [
            path
            for path in place.parent.iterdir()
            if path.name.startswith(before)
            and path.name.endswith(after)
            and len(path.name) == len(before) + len(token) + len(after)
        ]
        return [path for path in found if seen(path, original) == original]

    def _older_undo_took_it(self, entry: JournalEntry, swap: Swap, copy: Path) -> bool:
        """Whether an Undo of 0.9.0 emptied the place: the original is ready beside it, and the
        repaired file is in the backup folder (beside ``copy``) and nowhere else."""

        if not self._older_restores(entry, swap.place, swap.new):
            return False
        for folder in managed_path(copy).parent.parent.iterdir():
            parked = folder / swap.place.name
            if folder.name == copy.parent.name or not parked.is_file():
                continue
            if seen(parked, swap.old) == swap.old:
                size = parked.stat().st_size
                return self._moved_by_somebody(entry, swap.place, swap.old, size) is None
        return False

    def _undo_begins(
        self,
        entry: JournalEntry,
        forward: Mapping[str, Any],
        swap: Swap,
        place: Path,
        backup: Path,
    ) -> tuple[JournalEntry, Swap, dict[str, Any]]:
        """Journal what the Undo is about to do, before it makes or moves a file."""

        token, now = uuid.uuid4().hex, capture_source_identity(place)
        swap = replace(
            swap,
            place=place,
            incoming=hidden_name(place, token, "restore"),
            aside=hidden_name(place, token, "repaired"),
        )
        begun = {
            "undo_began": True,
            "place": str(place),
            "restore_path": str(swap.incoming),
            "aside_path": str(swap.aside),
            "parked_path": str(backup / self.NAMESPACE / token / place.name),
            "repaired_snapshot": [now.size_bytes, now.modified_time_ns],
            "program": this_program(self._service.session_factory),
            **_given({"library_before": self._remembered(entry.started, place)}),
        }
        message = "The Undo began and has not finished yet. The next start goes on with it."
        entry = self._step(entry, "UNDO_FAILED", message, {**begun, "forward": dict(forward)})
        return entry, swap, begun

    def _undone(
        self,
        entry: JournalEntry,
        forward: Mapping[str, Any],
        swap: Swap,
        place: Path,
        begun: Mapping[str, Any],
        left: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """The original is at ``place``: the Library follows, and the entry is undone. ``left``: the
        hidden files that could not go."""

        discard_new(swap, left)
        discard_old(swap, left, _path(begun.get("parked_path")))
        with suppress(Exception):
            for path in self._older_restores(entry, swap.place, swap.new):
                discard(path, swap.new, left)
        done = forward["details"]
        size, modified = begun.get("repaired_snapshot") or (
            done.get("size_bytes"),
            done.get("modified_time_ns"),
        )
        known = None if size is None or modified is None else (int(size), int(modified))
        details: dict[str, Any] = {
            **self._parked(swap, begun),
            "restored_path": str(place),
            "restored_sha256": swap.new,
            "already_original": swap.incoming is None,
            "registration": self._registered(
                lambda: self._follow_back(
                    entry.started, place, known, before=begun.get("library_before")
                )
            ),
            **_given({"left_behind": left}),
        }
        message = _BACK
        if place != Path(entry.scope):
            message = f"The original file is back, at the song's new place: {place}"
        if not _behind(details["registration"]):
            return self._record_undone(entry, message, details)
        if not begun.get("library_behind"):
            waiting = {"undo_began": True, "library_behind": True, "problem": _TO_SCAN}
            kept = {"place": str(place), **begun, **details, **waiting, "forward": dict(forward)}
            with suppress(Exception):  # then the next start finds the same
                self._step(entry, "UNDO_FAILED", f"{message} {_TO_SCAN}", kept)
        return {**details, "state": "UNDONE", "message": message}

    def _record_undone(
        self, entry: JournalEntry, message: str, details: dict[str, Any]
    ) -> dict[str, Any]:
        try:
            self._step(entry, "UNDONE", message, details)
        except Exception as error:
            # 0.8.64: the original is back: the result says so, and that it was not recorded. The
            # next Undo finds it in place and records it.
            return {
                **details,
                "state": entry.state,
                "message": "The original file is back, but its Undo could not be recorded.",
                "error": words(error),
                "journaled": False,
                "restored": True,
            }
        return {**details, "state": "UNDONE", "message": message}

    def _parked(self, swap: Swap, begun: Mapping[str, Any]) -> dict[str, Any]:
        """The repaired file's own copy in the backup folder, when the Undo got that far."""

        parked, (path, digest) = _path(begun.get("parked_path")), self.PARKED
        there = False
        with suppress(OSError):
            there = parked is not None and path_present(parked)
        return {path: str(parked), digest: swap.old} if there else {}

    def _why_not(self, entry: JournalEntry, swap: Swap, where: str) -> str:
        """Why an Undo does not go on although every file could be read."""

        noun = self._noun(entry.started)
        if where == "gone" and (newer := self._newer(entry, swap.place)):
            return newer
        if moved := self._moved(entry, swap.place):
            return (
                f"{moved} If it is this song, undo its later change first, then undo the {noun}. "
                "Nothing was changed."
            )
        if where == "taken":
            return (
                f"The file at {swap.place} changed after the {noun}. Undo the later change first, "
                f"then undo the {noun}. Nothing was changed."
            )
        return (
            f"The song is no longer at {swap.place}, and BeatNeat did not move it, so it does not "
            "know where the song is. Put it back there, then undo again. Nothing was changed."
        )

    def _moved(self, entry: JournalEntry, place: Path) -> str:
        """Which file BeatNeat moved away from ``place`` since, if any. Its bytes were looked at
        before, and prove nothing: it can also be another song that was there for a while."""

        for moved in self._places(entry):
            return (
                f"BeatNeat moved a file from {place} to {moved}, but that is not this song as the "
                f"{self._noun(entry.started)} left it."
            )
        return ""

    # -- the Library -------------------------------------------------------------------------------

    def library_snapshot(self, path: Path) -> Snapshot | None:
        """The size and time the Library records for ``path`` (None: no record). Its research, its
        decisions and its fingerprint are bound to them."""

        record = self._record(path)
        return None if record is None else (int(record.size_bytes), int(record.modified_time_ns))

    def _record(self, path: Path) -> Any:
        from beatneat.db.repositories import InventoryRepository

        with self._service.session_factory() as session:
            return InventoryRepository(session).get_by_path(path)

    def _followed(
        self, started: Mapping[str, Any], staged: Mapping[str, Any], place: Path
    ) -> dict[str, Any]:
        """The new file is at ``place``, and the Library follows."""

        if not up_to_date(started):
            return self._rescan(place)
        if before := started.get("library_before"):
            as_it_was(self._service.session_factory, place, before)
        return self._follow(started, staged, place)

    def _follow_back(
        self,
        started: Mapping[str, Any],
        place: Path,
        repaired: Snapshot | None,
        *,
        before: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """The original is at ``place``. A record that never followed the new file stays as it is.
        One that did (``repaired``: the new file's size and time) gets back what it had. Any other
        one stands for other bytes: the file is read as a new one, and no decision comes back.
        ``before``: the record right before this Undo."""

        if before is not None and up_to_date(started):
            as_it_was(self._service.session_factory, place, before)
        record = self._record(place)
        if record is None:
            return {"inventory": "not_in_inventory"}
        known, there = (int(record.size_bytes), int(record.modified_time_ns)), place.stat()
        own = {(there.st_size, there.st_mtime_ns), _recorded(started)}
        if known in own and record.status != "unavailable":
            return {"inventory": "kept"}
        if known != repaired:
            return self._rescan(place)
        if up_to_date(started):
            return self._follow_original(started, place, known)
        return self._outdated_original(started, place)

    @staticmethod
    def _registered(register: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        """The files are right: a Library that cannot follow now never makes that look failed."""

        try:
            return register()
        except Exception as error:
            return not_registered(error)

    def _rescan(self, path: Path) -> dict[str, Any]:
        """Read the file at ``path`` as a new one: scan, audit and fingerprint it."""

        service = self._service
        outcome: dict[str, Any] = {"inventory": "scanned"}
        steps: tuple[tuple[str, Callable[[], object]], ...] = (
            ("scan", lambda: service.scan(selected_files=[path], after_write=True)),
            ("integrity_audit", lambda: service.integrity_audit([path])),
            ("fingerprint", lambda: service.fingerprint([path])),
        )
        for name, step in steps:
            try:
                step()
                outcome[name] = "done"
            except Exception as error:
                outcome[name] = words(error)
                if name == "scan" and "retry_at_start" in not_registered(error):
                    outcome["retry_at_start"] = True
        return outcome


def forward_of(entry: JournalEntry) -> dict[str, Any]:
    """The forward state an Undo starts from (an ``UNDO_FAILED`` keeps it), with its details."""

    if entry.state == "UNDO_FAILED" and isinstance(entry.outcome.get("forward"), Mapping):
        return dict(entry.outcome["forward"])
    return {"state": entry.state, "details": dict(entry.outcome)}


def up_to_date(started: Mapping[str, Any]) -> bool:
    """Whether the Library knew the very file this repair began with. If not, the file had changed
    since its scan, and what the Library has was given for other bytes."""

    from beatneat.domain.pipeline import RECORDING_CHECK_REASONS

    # A verified cover can have made size and time current without verifying
    # that the recording is still the one the approval was given for.
    before = started.get("library_before")
    values = before.get("values") if isinstance(before, Mapping) else None
    if isinstance(values, Mapping) and values.get("unresolved_reason") in RECORDING_CHECK_REASONS:
        return False
    recorded = _recorded(started)
    return recorded is None or recorded == (
        int(started["size_bytes"]),
        int(started["modified_time_ns"]),
    )


def unchanged(path: Path, item: Mapping[str, Any]) -> bool:
    """Whether ``path`` still holds the bytes the preview bound."""

    try:
        current = capture_source_identity(path)
    except (OSError, ValueError):
        return False
    return current.size_bytes == int(item["size_bytes"]) and current.sha256_hex == item["sha256"]


def _behind(registration: Mapping[str, Any]) -> bool:
    """Whether the Library still has the record of the file that was there before, because it could
    not be written. Another failure would be the same at each start, so it keeps no entry open."""

    return bool(registration.get("retry_at_start"))


def _settled(outcome: Mapping[str, Any]) -> dict[str, Any]:
    """The details of an entry that waited only for the Library, without that."""

    waited = {"library_behind", "problem", "undo_began", "forward", "looked", "program"}
    return {name: value for name, value in outcome.items() if name not in waited}


def bounded(details: Mapping[str, Any]) -> dict[str, Any]:
    """Details small enough for one journal event (64 KB): long lists are cut."""

    text = json.dumps(details, default=str)
    if len(text) <= 48_000:
        return dict(details)
    return {"summary": text[:4_000], "truncated": True}


def spelled(path: Path) -> Path:
    """``path`` in the upper and lower case it has on the disk; as it is when that cannot be read
    (the step that follows says why)."""

    try:
        return on_disk(path)
    except OSError:
        return path


def _held(swap: Swap, copy: Path | None, original: str) -> str:
    """The sentence that says where the song is: the person's own changed file, which still has its
    hidden name, before the older backup copy, when that was seen with the original's bytes. A
    hidden file that can't be read now (its drive is away) is named together with the copy."""

    hidden = ""
    if (aside := swap.aside) is not None and path_present(aside):
        there = None
        with suppress(Exception):
            there = seen(aside)
        if there != swap.old:
            hidden = (
                f" Your song has this hidden name for now: {aside} Do not delete it. Undo, or the "
                "next start of BeatNeat, gives it its own name back."
            )
        if there is not None and hidden:
            return hidden
    with suppress(Exception):
        if copy is not None and seen(managed_path(copy)) == original:
            return f"{hidden} The original is in the backup folder: {copy}"
    return hidden


def _given(details: Mapping[str, Any]) -> dict[str, Any]:
    """Only the details that say something."""

    return {name: value for name, value in details.items() if value not in (None, [], {})}


def _recorded(started: Mapping[str, Any]) -> Snapshot | None:
    recorded = started.get("recorded_snapshot")
    if not isinstance(recorded, (list, tuple)) or len(recorded) != 2:
        return None
    return int(recorded[0]), int(recorded[1])


def _files(staged: Mapping[str, Any]) -> dict[str, Any]:
    """What ``STAGED`` says about the files, for the events after it."""

    names = ("place", "staged_path", "staged_sha256", "recovery_path", "recovery_sha256")
    return _given({name: staged.get(name) for name in (*names, "aside_path")})


def _path(value: object) -> Path | None:
    return Path(value) if isinstance(value, str) and value else None


def _sizes(*sizes: Any) -> tuple[int, ...]:
    """The sizes, when each is known."""

    return () if None in sizes else tuple(int(size) for size in sizes)


@contextmanager
def _one_at_a_time(*keys: str) -> Iterator[bool]:
    """Whether nobody else in this program works on ``keys`` now."""

    with _LOCK:
        free = _RUNNING.isdisjoint(keys)
        if free:
            _RUNNING.update(keys)
    try:
        yield free
    finally:
        if free:
            with _LOCK:
                _RUNNING.difference_update(keys)


__all__ = ["MediaRepairs", "Snapshot", "bounded", "spelled", "unchanged", "up_to_date"]
