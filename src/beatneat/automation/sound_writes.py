"""Confirm and write the songs of a sound check (0.9.11).

``library.sound.preview`` looks once more at the chosen songs, at the playlists that follow them
and at the room for the originals, and keeps exactly these songs for one confirmed write.
"""

from __future__ import annotations

import hashlib
import time
from collections import Counter, defaultdict
from collections.abc import Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from typing import Any, Final, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from beatneat.application.companion_files import path_present
from beatneat.application.failure_detail import without_codes
from beatneat.application.format_conversion_transactions import (
    ORIGINAL_BACK,
    UNDOABLE,
    FormatConversionTransactions,
    what_it_says,
)
from beatneat.application.intake_inbox import is_manual_lane
from beatneat.application.metadata_mutation import MetadataMutationError, checked_source_status
from beatneat.application.move_warnings import preview_moves
from beatneat.application.playlist_file_transactions import PlaylistUpdateBatch
from beatneat.application.playlist_file_updates import (
    PlaylistEdit,
    PlaylistProblem,
    playlist_exception_preview_fields,
    playlist_recovery_sizes,
    require_playlist_exception_confirmation,
    review_library_playlist_review,
)
from beatneat.application.recovery_capacity import RecoveryCapacityAssessment
from beatneat.application.sound_check import ENHANCED_STAYS_AWAY, cannot_read
from beatneat.application.sound_estimate import (
    Speed,
    free_bytes,
    no_room,
    no_room_now,
    work_seconds,
)
from beatneat.application.sound_followers import cue_sheets_of
from beatneat.application.sound_new_file import SongMaker
from beatneat.application.sound_recipes import SoundRecipes
from beatneat.application.sound_rows import WORK, WRITTEN, SoundWork, expected_bytes
from beatneat.automation import sound_operations
from beatneat.automation.format_conversion_operations import (
    _PREVIEW_TTL,
    _playlist_successors,
    _require_reviewed_playlist_scope,
    _successors,
    compare_failed_conversion,
)
from beatneat.automation.sound_copies_update import SOUND_COPIES_UPDATE
from beatneat.automation.sound_operations import (
    SOUND_CHECK,
    SOUND_EXECUTE,
    SOUND_UNDO,
    SoundRequest,
    SoundWorkshop,
)
from beatneat.automation.sound_write_run import (
    Earlier,
    Song,
    SoundWriteRun,
    as_they_are,
    is_left,
    last_entries,
    same_name,
    still_to_write,
    with_contexts,
)
from beatneat.config import UserSettings
from beatneat.db.format_conversion_repository import active_runs
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.plex_repair_journal import JournalEntry
from beatneat.db.sound_check_repository import SOUND_CHECK_PLAN
from beatneat.domain.sound_chain import SoundChain, from_document, may_replace, to_document
from beatneat.domain.sound_plan import RecipeNote
from beatneat.domain.sound_requests import SoundPreviewRequest, SoundUndoRequest

_LOOKS_AT_ONCE: Final = 16
_UNDONE_AT_ONCE: Final = 100
NOT_CHECKED: Final = "This song is not in the check. Check the songs again."
ANOTHER_PLAN: Final = "The plan of this song is another one now. Check the songs again."
CHANGED: Final = "The song changed after the check. Check the songs again."
TAKEN: Final = "Another file is at the place of the new file now. Check the songs again."
USED: Final = "This confirmation is too old, or it was used already. Choose the songs again."
TOGETHER: Final = "The songs of this album go together. Choose all of them, or none."
CHOOSE_ENHANCED: Final = (
    "The new file has added sound and would replace the original. Choose this song by itself."
)
STILL_WRITES: Final = "The write is still running. Wait for its end, or stop it first."
STILL_UNDOES: Final = "An Undo of this write is still running. Wait for its end."
ANOTHER_WRITE: Final = (
    "Another write of this check is still running. Wait for its end, or stop it first."
)
ALBUM_WAITS: Final = "The songs of this album go together, and “{file}” can't be written now."


class BoundSound(BaseModel):
    """What one confirmed write takes. The songs lie with the check; ``digest`` names exactly
    their plans, so that nothing else is ever written with this confirmation."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["sound"] = "sound"
    preview_nonce: str = Field(default_factory=lambda: uuid4().hex)
    check_run_id: str
    keys: tuple[str, ...]
    digest: str
    chain: dict[str, Any]
    recipe: tuple[str, str, int] | None
    recovery_root: Path
    cover_max_dimension: int
    loudness_reference_lufs: float
    playlist_edits: tuple[PlaylistEdit, ...] = ()
    playlist_problems: tuple[PlaylistProblem, ...] = ()
    # The songs that the person chose by name, and whose new file with added sound replaces them.
    enhanced: frozenset[str] = frozenset()


def _verified_sound(document: str, confirmation: str) -> BoundSound:
    if hashlib.sha256(document.encode()).hexdigest() != confirmation:
        raise ValueError(USED)
    return BoundSound.model_validate_json(document)


# The original is at its place. A write that had stopped in the middle ends as FAILED then.
_IS_BACK: Final = frozenset({"UNDONE", "FAILED"})
# A confirmation of this tool, and no plan of a format conversion in the same table.
_IS_SOUND: Final = "json_extract(plan_document, '$.kind') = 'sound'"


# The writes whose songs an Undo puts back now. Such an Undo can be a run or a short answer.
_BEING_UNDONE: Final[Counter[str]] = Counter()
_UNDOING: Final = Lock()


@contextmanager
def _undoes(runs: set[str]) -> Iterator[None]:
    with _UNDOING:
        _BEING_UNDONE.update(runs)
    try:
        yield
    finally:
        with _UNDOING:
            _BEING_UNDONE.subtract(runs)


def _cutoff() -> int:
    """A confirmation made before this moment is too old."""

    return int((datetime.now(UTC) - _PREVIEW_TTL).timestamp())


def digest_of(changes: Sequence[str]) -> str:
    return hashlib.sha256("\n".join(changes).encode()).hexdigest()


class _AtOnce:
    """The progress and stop of a few songs that are answered at once: none."""

    def should_stop(self) -> bool:
        return False

    def position_progress(self, _done: int, _total: int, _path: str) -> None:
        return None


class SoundWrites:
    """The write of the Sound workshop, from the confirmation to the Undo."""

    def __init__(self, service: Any) -> None:
        self.service = service
        self.workshop = SoundWorkshop(service)
        self.sessions = self.workshop.sessions
        self.store = self.workshop.store
        self.conversions = self.workshop.conversions

    def preview(self, request: SoundPreviewRequest, controls: Any = None) -> dict[str, Any]:
        """``library.sound.preview``: keep the chosen songs for one confirmed run."""

        run_id = request.check_run_id
        run = self.service.get_operation_run(run_id, items_limit=0)
        if run.get("operation") != SOUND_CHECK:
            raise ValueError("Choose a check of the Sound workshop.")
        if run.get("status") in {"queued", "running"}:
            raise ValueError("The check is still running. Wait for its end, or stop it first.")
        wanted = SoundRequest.model_validate(run["arguments"]["request"])
        settings = self.service._settings()
        ready = self.workshop._ready(wanted, settings)
        if ready.blocked is not None or ready.choice is None:
            raise ValueError(ready.blocked or "Choose at least one step.")
        root = ready.choice.recovery_root
        if root is None:
            raise ValueError("Choose a recovery folder in Settings first.")
        keys, left_out = self._chosen(run_id, request.chosen)
        works = self._works(run_id, keys)
        rows = self.store.parts(run_id, keys, "row")
        stopped = self._look_again(works, left_out, controls)
        if stopped:
            return {"stopped": True, "ready_count": 0, "confirmation_id": None}
        enhanced = {key for key, work in works.items() if _adds_in_place(work)}
        if not settings.sound_enhanced_may_replace or request.chosen is None:
            allowed = settings.sound_enhanced_may_replace
            why = CHOOSE_ENHANCED if allowed else ENHANCED_STAYS_AWAY
            for key in enhanced:
                left_out.setdefault(str(works[key].item.source), why)
        self._whole_albums(run_id, works, left_out)
        kept = {key: work for key, work in works.items() if str(work.item.source) not in left_out}
        items = tuple(work.item for work in kept.values())
        playlists, capacity = self.conversions._review(
            items, root, settings, kept=[item for item in items if item.retire_source]
        )
        if capacity is not None:
            self.service._require_recovery_capacity(capacity)
        with self.sessions() as session:
            speed = Speed.of(session)
            recipe = (
                None if wanted.recipe_id is None else SoundRecipes(session).find(wanted.recipe_id)
            )
        expected = self.workshop.estimate_of(
            [rows[key] for key in kept], wanted.chain, settings, speed
        )
        if items and items[0].target is not None:
            full = no_room(
                expected.new_bytes,
                replaced_bytes=expected.backup_bytes,
                target=items[0].target,
                recovery=root,
                free=expected.free_bytes,
            )
            if full is not None:
                raise ValueError(full)
        confirmation = None
        if kept:
            confirmation = self.conversions._retain(
                BoundSound(
                    check_run_id=run_id,
                    keys=tuple(kept),
                    digest=digest_of([work.key() for work in kept.values()]),
                    chain=to_document(wanted.chain),
                    recipe=(
                        None if recipe is None else (recipe.recipe_id, recipe.name, recipe.version)
                    ),
                    recovery_root=root,
                    cover_max_dimension=settings.conversion_cover_max_dimension,
                    loudness_reference_lufs=settings.loudness_tags_reference_lufs,
                    playlist_edits=playlists.edits,
                    playlist_problems=playlists.problems,
                    enhanced=frozenset(enhanced & kept.keys()),
                )
            )
        undo = _undo([bool(rows[key]["can_undo"]) for key in kept])
        return {
            "confirmation_id": confirmation,
            "ready_count": len(kept),
            "left_out": left_out,
            "can_undo": undo == "all",
            "undo": undo,
            "estimate": expected.document(),
            "recovery_capacity": None if capacity is None else asdict(capacity),
            "playlist_edits": [edit.document() for edit in playlists.edits],
            **playlist_exception_preview_fields(
                confirmation or "", playlists.problems, playlists.notes
            ),
            **preview_moves(
                settings,
                (
                    (item.source, item.target)
                    for item in items
                    if item.retire_source and item.target is not None
                ),
            ),
        }

    def _chosen(
        self, run_id: str, chosen: Mapping[str, str] | None
    ) -> tuple[list[str], dict[str, str]]:
        """The keys of the chosen songs in the order of the check, and why others stay out."""

        songs = self.workshop._list(run_id)
        if chosen is None:
            return [one.key for one in songs if one.status in WRITTEN], {}
        wanted = {normalize_path(path): (path, change) for path, change in chosen.items()}
        listed = [one for one in songs if one.key in wanted]
        rows = self.store.parts(run_id, [one.key for one in listed], "row")
        left_out: dict[str, str] = {}
        keys: list[str] = []
        for one in listed:
            row = rows[one.key]
            if one.status not in WRITTEN:
                left_out[one.path] = str(row.get("reason") or "It needs nothing.")
            elif row.get("change") != wanted[one.key][1]:
                left_out[one.path] = ANOTHER_PLAN
            else:
                keys.append(one.key)
        known = {one.key for one in listed}
        left_out.update(
            (path, NOT_CHECKED) for key, (path, _change) in wanted.items() if key not in known
        )
        return keys, left_out

    def _works(self, run_id: str, keys: Sequence[str]) -> dict[str, SoundWork]:
        found = self.store.parts(run_id, keys, "work")
        return {key: WORK.validate_python(found[key]) for key in keys if key in found}

    def _look_again(
        self, works: Mapping[str, SoundWork], left_out: dict[str, str], controls: Any
    ) -> bool:
        """Leave out the songs that changed since the check. True when it was stopped."""

        found = list(works.values())
        with ThreadPoolExecutor(_LOOKS_AT_ONCE, thread_name_prefix="sound-look") as pool:
            for place, (work, reason) in enumerate(
                zip(found, pool.map(_wrong_now, found), strict=True), 1
            ):
                if reason is not None:
                    left_out[str(work.item.source)] = reason
                if controls is not None and (place % 50 == 0 or place == len(found)):
                    controls.position_progress(place, len(found), str(work.item.source))
                    if controls.should_stop():
                        pool.shutdown(cancel_futures=True)
                        return True
        return False

    def _whole_albums(
        self, run_id: str, works: Mapping[str, SoundWork], left_out: dict[str, str]
    ) -> None:
        """An album that goes together is written as a whole or not at all."""

        chosen: defaultdict[str, list[Path]] = defaultdict(list)
        for work in works.values():
            if work.together and work.album is not None:
                chosen[work.album].append(work.item.source)
        if not chosen:
            return
        members: defaultdict[str, int] = defaultdict(int)
        listed = [one.key for one in self.workshop._list(run_id) if one.status in WRITTEN]
        for row in self.store.parts(run_id, listed, "row").values():
            if (group := row.get("album_group")) in chosen:
                members[group] += 1
        for album, sources in chosen.items():
            bad = next((source for source in sources if str(source) in left_out), None)
            if bad is not None:
                reason = ALBUM_WAITS.format(file=bad.name)
            elif members[album] != len(sources):
                reason = TOGETHER
            else:
                continue
            for source in sources:
                left_out.setdefault(str(source), reason)

    # -- write ----------------------------------------------------------------------------------

    def arguments_for_submit(
        self, confirmation: str, playlist_exception_confirmation_id: str | None = None
    ) -> dict[str, object]:
        """What the run is started with. A used or old confirmation is refused before it."""

        binding = self._waiting(confirmation)
        with self.sessions() as session:
            self._require_alone(session, binding)
        require_playlist_exception_confirmation(
            confirmation, binding.playlist_problems, playlist_exception_confirmation_id
        )
        return {
            "confirmation_id": confirmation,
            "check_run_id": binding.check_run_id,
            **(
                {"playlist_exception_confirmation_id": playlist_exception_confirmation_id}
                if playlist_exception_confirmation_id is not None
                else {}
            ),
        }

    def execute(
        self,
        confirmation: str,
        controls: Any,
        *,
        playlist_exception_confirmation_id: str | None = None,
    ) -> dict[str, Any]:
        """``library.sound.execute``: write exactly the confirmed songs, each with its Undo."""

        run_id = str(controls.run_id)
        binding, owner = self._claim(confirmation, run_id, controls)
        require_playlist_exception_confirmation(
            confirmation, binding.playlist_problems, playlist_exception_confirmation_id
        )
        service, settings = self.service, self.service._settings()
        transaction = FormatConversionTransactions(self.sessions)
        earlier = Earlier(transaction, owner)
        songs = self._songs_of(owner, binding)
        for song in songs:
            song.before = earlier.result(song.source)
        left = still_to_write(songs)
        if changed := self._changed_settings(binding, settings, [song.work for song in left]):
            raise ValueError(f"{changed} Check the songs again.")
        moving = _playlist_successors([song.work.item for song in left])
        self._require_playlists(binding, settings, moving, whole=len(left) == len(songs))
        if left:
            service._require_recovery_capacity(self._room(binding, [song.work for song in left]))
        playlists = PlaylistUpdateBatch(
            binding.playlist_edits, _playlist_successors([one.work.item for one in songs])
        )
        playlists.went_on(earlier.playlist_steps())
        # The program ended between these songs' new files and the Library's reading of them.
        unread = [one for one in earlier.committed() if not self.conversions._in_library(one)]
        moved = {**moving, **_successors(unread)}
        with_contexts(songs)
        engine = sound_operations.sound_engine(settings)
        started = time.monotonic()

        def written(entry: JournalEntry) -> None:
            back = entry.state != "COMMITTED"
            self.conversions._project(entry, undo=back)
            source, target = Path(entry.scope), Path(entry.started["target"])
            if source in moved:
                plex.moved(target if back else source, source if back else target)

        with service._plex_playlists().scope(
            list(moved),
            operation_kind="library.sound",
            successors={old: new for old, new in moved.items() if new is not None},
        ) as plex:
            for entry in unread:
                written(entry)
            run = SoundWriteRun(
                transaction,
                SongMaker(
                    engine,
                    binding.loudness_reference_lufs,
                    binding.cover_max_dimension or None,
                    controls.should_stop,
                    None if binding.recipe is None else RecipeNote(*binding.recipe),
                ),
                binding.recovery_root,
                earlier,
                run_id,
                playlists,
                settings.conversion_workers,
                controls.should_stop,
                lambda some: self._no_room(binding, some),
                written,
                lambda done, path: controls.position_progress(done, len(songs), str(path)),
                binding.enhanced if settings.sound_enhanced_may_replace else frozenset(),
                cue_sheets_of((song.work.item, song.work.plan) for song in songs),
            )
            results = run.write(songs)
        written_ids = [one["operation_id"] for one in results if one["operation_id"]]
        results = as_they_are(results, transaction.journal.entries(written_ids))
        for row in results:
            compare_failed_conversion(settings, self.sessions, transaction, row)
        done = sum(1 for one in results if one["state"] == "COMMITTED")
        took, workers = time.monotonic() - started, settings.conversion_workers
        self._learn(from_document(binding.chain), songs, done, took, workers)
        return {
            "items": results,
            "counts": {
                "written": done,
                "failed": len(results) - done,
                "left": len(songs) - len(results),
            },
            "completed_count": len(results),
            "total": len(songs),
            "stopped": len(results) < len(songs),
            "undo": _undo(
                [bool(one["can_undo"]) for one in results if one["state"] == "COMMITTED"]
            ),
            "playlist_carry": plex.summary(),
            "stayed_behind": run.left_behind,
        }

    def continue_problem(self, confirmation: str) -> str | None:
        """Why a write that stopped can't go on now; None when it can.

        Asked before the run that goes on is stored: a run is continued only once, so one that is
        refused at its start would take the Continue with it. Read-only."""

        row = self._plan(confirmation, "claimed_run IS NOT NULL AND :cutoff > 0")
        if row is None:
            return None  # the run says it itself
        binding, owner = _verified_sound(row[0], confirmation), str(row[1])
        transaction = FormatConversionTransactions(self.sessions)
        last = last_entries(transaction.journal.run_entries(owner))
        try:
            with self.sessions() as session:
                self._require_alone(session, binding, owner)
            songs = self._songs_of(owner, binding, keep=False)
            for song in songs:
                before = last.get(same_name(song.source))
                open_still = is_left(before) or (
                    before is not None and transaction.is_in_the_middle(before)
                )
                song.before = None if open_still else before
            left = [song.work for song in still_to_write(songs)]
            paths = (path for one in left for path in (one.item.source, one.item.target))
            folders = {path.parent for path in paths if path is not None}
            transaction.require_drives(
                last.values(), [binding.recovery_root, *folders] if left else ()
            )
        except ValueError as error:
            return str(error)
        if changed := self._changed_settings(binding, self.service._settings(), left):
            return f"{changed} Change it back, or choose Cancel and check the songs that are left."
        if not left:
            return None
        room = self._room(binding, left, reserve=False)  # the run's own check reserves
        return None if room.allowed else room.message

    @staticmethod
    def undoes_at_once(request: SoundUndoRequest) -> bool:
        """A few songs are answered at once. A whole write becomes a run that can be stopped."""

        return request.run_id is None and len(request.operation_ids) <= _UNDONE_AT_ONCE

    def undo(self, request: SoundUndoRequest, controls: Any = None) -> dict[str, Any]:
        """``library.sound.undo``: put the songs of one write back, the last one first."""

        controls = _AtOnce() if controls is None else controls
        transaction = FormatConversionTransactions(self.sessions)
        entries = self._to_undo(transaction, request)
        with _undoes({entry.run_id for entry in entries}):
            return self._undo(transaction, entries, controls)

    def _undo(
        self, transaction: FormatConversionTransactions, entries: list[JournalEntry], controls: Any
    ) -> dict[str, Any]:
        # Looked at after the Undo is noted: a write that goes on at this moment sees that note.
        if active_runs(self.sessions, {entry.run_id for entry in entries}):
            raise ValueError(STILL_WRITES)
        # Nothing starts while a drive that this Undo needs is away.
        transaction.require_drives((), sorted(_places_of(entries)))
        moves = {
            Path(entry.started["target"]): Path(entry.scope)
            for entry in entries
            if entry.started["retire_source"] is True and entry.started["target"] != entry.scope
        }
        items: list[dict[str, Any]] = []
        with self.service._plex_playlists().scope(
            list(moves), operation_kind=SOUND_UNDO, successors=moves, moving=bool(moves)
        ) as plex:
            for entry in entries:
                if controls.should_stop():
                    break
                state, message = self._put_back(transaction, entry)
                if state == "UNDONE" and (target := Path(entry.started["target"])) in moves:
                    plex.moved(target, moves[target])
                items.append(
                    {
                        "operation_id": entry.entry_id,
                        "path": entry.scope,
                        "state": state,
                        "message": message,
                    }
                )
                if state == "UNDO_FAILED":
                    compare_failed_conversion(
                        self.service._settings(), self.sessions, transaction, items[-1]
                    )
                controls.position_progress(len(items), len(entries), entry.scope)
        back = sum(one["state"] in _IS_BACK for one in items)
        return {
            "items": items,
            "undone_count": back,
            "failed_count": len(items) - back,
            "completed_count": len(items),
            "total": len(entries),
            "stopped": len(items) < len(entries),
            "playlist_carry": plex.summary(),
        }

    def _to_undo(
        self, transaction: FormatConversionTransactions, request: SoundUndoRequest
    ) -> list[JournalEntry]:
        """The journal entries that can still be undone, the last one first."""

        if request.run_id is None:
            named = [transaction.journal.entry(one) for one in dict.fromkeys(request.operation_ids)]
            found = [entry for entry in named if entry is not None]
            writes = {one.run_id for one in found if "copy_tags" not in one.started}
            if len(found) != len(named) or not self._are_sound(writes):
                raise ValueError("Unknown sound write.")
        else:
            run = self.service.get_operation_run(request.run_id, items_limit=0)
            if run.get("operation") not in {SOUND_EXECUTE, SOUND_COPIES_UPDATE}:
                raise ValueError("Choose a write of the Sound workshop.")
            if run.get("status") in {"queued", "running"}:
                raise ValueError(STILL_WRITES)
            confirmation = str((run.get("arguments") or {}).get("confirmation_id"))
            row = self._plan(confirmation, "claimed_run IS NOT NULL AND :cutoff > 0")
            owner = request.run_id if row is None else str(row[1])
            found = list(transaction.journal.run_entries(owner))
        return [
            entry
            for entry in sorted(found, key=lambda one: one.started_at, reverse=True)
            if entry.state in UNDOABLE
        ]

    def _are_sound(self, runs: set[str]) -> bool:
        """Whether these runs wrote what the workshop confirmed."""

        # Only the fixed Sound predicate is inserted. Runs are bound below.
        with self.sessions() as session:
            known = session.execute(
                text(
                    "SELECT COUNT(DISTINCT claimed_run) FROM format_conversion_plans "  # nosec B608
                    f"WHERE {_IS_SOUND} AND claimed_run IN :runs"
                ).bindparams(bindparam("runs", expanding=True)),
                {"runs": sorted(runs)},
            ).scalar_one()
        return int(known) == len(runs)

    def _put_back(
        self, transaction: FormatConversionTransactions, entry: JournalEntry
    ) -> tuple[str, str]:
        """Undo one song. What stands in the way of one doesn't stop the others."""

        try:
            now = transaction.undo(
                entry.entry_id,
                check_capacity=lambda root, count, size: self.service._require_recovery_capacity(
                    self.conversions._capacity(root, count, size)
                ),
            )
        except (MetadataMutationError, OSError, ValueError) as error:
            left = transaction.journal.entry(entry.entry_id) or entry
            return left.state, without_codes(error)
        if now.state in _IS_BACK:
            self.conversions._project(now, undo=True)
        return now.state, ORIGINAL_BACK if now.state == "FAILED" else what_it_says(now)

    def _waiting(self, confirmation: str) -> BoundSound:
        """A confirmation that no run has taken yet."""

        row = self._plan(confirmation, "claimed_run IS NULL AND created_at >= :cutoff")
        if row is None:
            raise ValueError(USED)
        return _verified_sound(row[0], confirmation)

    def _claim(self, confirmation: str, run_id: str, controls: Any) -> tuple[BoundSound, str]:
        """What was confirmed, and the run whose songs these are: the journal has them under it.

        A confirmation belongs to the run that took it first, for good. A run that was
        interrupted goes on as a new one, which names the one before it."""

        with self.sessions.begin() as session:
            # The plan kind is fixed. The claim, confirmation and cutoff are bound.
            # This writes first, so of two that come at once the later one sees the other's claim.
            taken = session.execute(
                text(
                    "UPDATE format_conversion_plans SET claimed_run = :run "  # nosec B608
                    f"WHERE confirmation_id = :id AND {_IS_SOUND} AND (claimed_run = :run OR "
                    "(claimed_run IS NULL AND created_at >= :cutoff)) RETURNING plan_document"
                ),
                {"id": confirmation, "run": run_id, "cutoff": _cutoff()},
            ).scalar_one_or_none()
            if taken is not None:
                binding = _verified_sound(taken, confirmation)
                self._require_alone(session, binding, run_id)
                return binding, run_id
        row = self._plan(confirmation, "claimed_run IS NOT NULL AND :cutoff > 0")
        if row is None or not self._goes_on(confirmation, str(row[1]), controls):
            raise ValueError(USED)
        binding, owner = _verified_sound(row[0], confirmation), str(row[1])
        with self.sessions() as session:
            self._require_alone(session, binding, owner)
        return binding, owner

    def _require_alone(self, session: Session, binding: BoundSound, owner: str = "") -> None:
        """Refuse while another write of the same check works on one of these songs, or an Undo
        puts the songs of ``owner`` back."""

        if _BEING_UNDONE[owner] > 0:
            raise ValueError(STILL_UNDOES)
        claimed: dict[str, str] = dict(
            session.execute(
                text(
                    "SELECT claimed_run, plan_document FROM format_conversion_plans "  # nosec B608
                    "WHERE claimed_run IS NOT NULL AND claimed_run != :owner "
                    f"AND {SOUND_CHECK_PLAN}"
                ),
                {"owner": owner, "check_id": binding.check_run_id},
            )
            .tuples()
            .all()
        )
        wanted = set(binding.keys)
        for run in active_runs(self.sessions, claimed):
            if not wanted.isdisjoint(BoundSound.model_validate_json(claimed[run]).keys):
                raise ValueError(ANOTHER_WRITE)

    def _plan(self, confirmation: str, where: str) -> Any:
        # Callers supply only the two fixed claim predicates. All values are bound.
        with self.sessions() as session:
            return session.execute(
                text(
                    "SELECT plan_document, claimed_run FROM format_conversion_plans "  # nosec B608
                    f"WHERE confirmation_id = :id AND {_IS_SOUND} AND {where}"
                ),
                {"id": confirmation, "cutoff": _cutoff()},
            ).first()

    def _goes_on(self, confirmation: str, owner: str, controls: Any) -> bool:
        """Whether this run continues the one that took the confirmation: every run between them
        was interrupted, so none of them works any more."""

        before, seen = getattr(controls, "resumed_from", None), set[str]()
        while isinstance(before, str) and before not in seen:
            seen.add(before)
            try:
                run = self.service.get_operation_run(before, items_limit=0)
            except ValueError:  # its record is gone
                return False
            if (
                run.get("operation") != SOUND_EXECUTE
                or run.get("status") != "interrupted"
                or (run.get("arguments") or {}).get("confirmation_id") != confirmation
            ):
                return False
            if before == owner:
                return True
            before = (run.get("progress") or {}).get("resumed_from")
        return False

    def _songs_of(self, owner: str, binding: BoundSound, *, keep: bool = True) -> list[Song]:
        """The confirmed songs. The run keeps them itself, so that it can go on when the check is
        gone, and it writes nothing else than what was confirmed. Not ``keep``: only look."""

        works = self._works(owner, binding.keys)
        if len(works) != len(binding.keys):
            if keep:
                self.store.copy(binding.check_run_id, owner, binding.keys)
            works = self._works(owner if keep else binding.check_run_id, binding.keys)
        if digest_of([work.key() for work in works.values()]) != binding.digest:
            raise ValueError("The confirmed songs are not there any more. Check the songs again.")
        return [Song(index, key, work) for index, (key, work) in enumerate(works.items())]

    def _changed_settings(
        self, binding: BoundSound, settings: UserSettings, works: Sequence[SoundWork]
    ) -> str:
        """Which setting no longer fits the confirmed plan of these songs; "" when all do."""

        if self.conversions._recovery_root(settings) != binding.recovery_root:
            return "The recovery folder changed."
        roots = self.conversions._roots(settings)
        for work in works:
            source = work.item.source
            if not any(source.is_relative_to(root) for root in roots):
                return "A folder is no longer in the Library."
            if work.album_copies and is_manual_lane(source.parent, settings.intake_folders):
                return "A song is in an intake folder now."
            if _adds_in_place(work) and not settings.sound_enhanced_may_replace:
                return ENHANCED_STAYS_AWAY
        return ""

    def _require_playlists(
        self,
        binding: BoundSound,
        settings: UserSettings,
        moving: Mapping[Path, Path | None],
        *,
        whole: bool,
    ) -> None:
        """The playlists that follow the songs are still the ones the person saw."""

        if not moving:
            return
        known = binding.playlist_problems
        if not settings.playlist_files_follow_changes:
            if binding.playlist_edits or known:
                raise ValueError("The playlist setting changed. Choose the songs again.")
            return
        now = review_library_playlist_review(self.sessions, dict(moving))
        # A run that goes on asks about the songs that are left only: nothing may be new.
        new = any(problem not in known for problem in now.problems)
        if new or (whole and now.problems != known):
            raise ValueError("The playlist problems changed. Choose the songs again.")
        _require_reviewed_playlist_scope(binding.playlist_edits, now.edits)

    def _room(
        self, binding: BoundSound, works: Sequence[SoundWork], *, reserve: bool = True
    ) -> RecoveryCapacityAssessment:
        """The room in the recovery folder for the originals of these songs and their playlists."""

        # The original of a copy stays where it is: it has no copy in recovery.
        items = [work.item for work in works if work.item.retire_source]
        lists = playlist_recovery_sizes(binding.playlist_edits, _playlist_successors(items))
        songs = [item.source_identity.size_bytes for item in items if item.source_identity]
        return self.conversions._capacity(
            binding.recovery_root,
            len(items) + len(lists),
            sum(songs) + sum(lists),
            reserve=reserve,
        )

    @staticmethod
    def _no_room(binding: BoundSound, songs: Sequence[Song]) -> str | None:
        """Look at the drives once more before the next songs: other programs fill them too."""

        needed: list[tuple[Path, int]] = []
        for song in songs:
            item, plan = song.work.item, song.work.plan
            size = item.source_identity.size_bytes if item.source_identity is not None else 0
            if item.retire_source:
                needed.append((binding.recovery_root, size))
            if item.target is None:
                continue
            if plan is not None:
                size = expected_bytes(plan, size, item.chapters)
            needed.append((item.target.parent, size))
        return no_room_now(needed, free_bytes)

    def _learn(
        self,
        chain: SoundChain,
        songs: Sequence[Song],
        written: int,
        took: float,
        workers: int,
    ) -> None:
        """The next estimate uses what this write really took."""

        new = [song for song in songs if song.plan is not None and song.before is None]
        if not new or written != len(songs):
            return
        expected = sum(
            work_seconds("write", chain, song.source.suffix, song.plan.source.seconds)
            for song in new
            if song.plan is not None
        )
        with self.sessions.begin() as session:
            speed = Speed.of(session)
            learned = speed.learned("write", took=took, expected=expected / workers)
            if learned != speed:
                learned.save(session)


def _wrong_now(work: SoundWork) -> str | None:
    """Why a song can't be written as it was planned. Nothing is read but its state."""

    item, known = work.item, work.item.source_identity
    try:
        now = checked_source_status(item.source)
    except (MetadataMutationError, OSError, ValueError) as error:
        return cannot_read(error)
    try:
        if known is None or (now.st_size, now.st_mtime_ns) != (
            known.size_bytes,
            known.modified_time_ns,
        ):
            return CHANGED
        if item.target is not None and not item.same_path_replacement and path_present(item.target):
            return TAKEN
    except (OSError, ValueError) as error:
        return f"The folder for the new file can't be read: {without_codes(error)[:200]}"
    return None


def _adds_in_place(work: SoundWork) -> bool:
    """Whether a new file with added sound would take its original's place."""

    plan = work.plan
    return (
        plan is not None
        and work.item.retire_source
        and not may_replace(plan.mark, enhanced_may_replace=False)
    )


def _places_of(entries: Sequence[JournalEntry]) -> set[Path]:
    """The folders that an Undo of these songs reads and writes."""

    return {
        place
        for entry in entries
        for place in (
            Path(entry.started["recovery_root"]),
            Path(entry.scope).parent,
            Path(entry.started["target"]).parent,
        )
    }


def _undo(each: Sequence[bool]) -> Literal["all", "some", "none"]:
    if each and all(each):
        return "all"
    return "some" if any(each) else "none"


__all__ = [
    "ALBUM_WAITS",
    "ANOTHER_PLAN",
    "CHANGED",
    "NOT_CHECKED",
    "TAKEN",
    "TOGETHER",
    "USED",
    "BoundSound",
    "SoundWrites",
    "digest_of",
]
