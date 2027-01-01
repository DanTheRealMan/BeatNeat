"""The copies of playlists in other programs, and which of them are renewed every night (0.9.12).

BeatNeat finds its copies in the journals of the copies themselves (``application/playlist_copies``
and ``playlist_jriver_copies``). The person ticks the ones that follow their playlist: none is
ticked at first.

A renewal is an ordinary copy: a preview, then the write, with its own place in Activity and its
own Undo. It only ever replaces what BeatNeat wrote there itself. Otherwise the copy stays as it is
and the reason is kept for the page:

* ``left``: somebody changed the copy, or took it away.
* ``kept``: the playlist is empty, gone or can't be read, a drive is off, the other program doesn't
  answer or is switched off, or songs aren't found. BeatNeat tries again later the same night.
* ``failed``: a write stopped halfway. The person decides about it.
* ``current``: there was nothing to do.

**A night takes a song out of a copy only when it left the playlist.** After a Rename the two
programs learn of the new file name at different times. So while the copy would lose a song and
another one isn't found, the whole copy stays (:class:`_Look`). Only a song that already stayed
behind when the copy was made holds nothing up. And while BeatNeat itself still has to put a song
back into the playlist in Plex, the playlist isn't followed at all
(``application/plex_playlist_waits``).
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path, PureWindowsPath
from threading import Lock
from time import monotonic
from typing import Any, Final

from beatneat.application.companion_files import CompanionFileError
from beatneat.application.overnight_measure import OvernightSettings
from beatneat.application.playlist_contract import (
    FILES_MISSING_HELP,
    SONG_WAITS_HELP,
    ArrangeChange,
    Document,
    PlaylistControls,
    PlaylistEntry,
    PlaylistNotice,
    PlaylistRef,
    blocked,
    error_words,
)
from beatneat.application.playlist_copies import (
    JRIVER,
    NAVIDROME,
    CopyProgram,
    CopyTarget,
    MadeCopy,
    PlaylistCopies,
    Renewal,
    file_copy_id,
    kodi_block,
)
from beatneat.application.playlist_copy_memory import Remembered, song_key
from beatneat.application.playlist_copy_state import (
    COPY_ENDS,
    SONGS_NAMED,
    CopiesState,
    CopiesStore,
    CopyEnd,
    CopyResult,
    Night,
    Tick,
)
from beatneat.application.playlist_file_writer import playlist_file_change, playlist_file_owner
from beatneat.application.playlist_jriver_copies import JRiverCopy
from beatneat.application.playlist_recipe_files import PlaylistFilePlan
from beatneat.application.plex_playlist_waits import needs_the_person, songs_to_put_back
from beatneat.application.tool_run_activity import record_summary
from beatneat.application.volume_reachability import (
    volume_answers,
    volume_answers_cached,
    volume_root_finder,
    volume_roots,
)
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.plex_nfo_repository import playlist_file_heads, written_playlist_copies

ACTIVITY_TOOL: Final = "Playlist copies"
ACTIVITY_TITLE: Final = "Nightly playlist copies"
CURRENT: Final = "The copy already has these songs in this order."
STOPPED: Final = "Stopped. The copy was not changed."
CHOICES_LOST: Final = (
    "BeatNeat could not read for every copy whether you want it renewed every night. Those copies "
    "stay as they are. Look at the list and choose them again."
)
# How often BeatNeat tries a copy in one night, and how long it waits in between.
MOST_TRIES: Final = 3
TRY_AGAIN: Final = timedelta(minutes=30)
# How often, in seconds, a renewal looks whether it is still wanted.
_LOOK_AGAIN: Final = 1.0

# One renewal at a time in this program: a second one waits, and then finds the copies as they are.
_RENEWING: Final = Lock()
_LOG: Final = logging.getLogger(__name__)
# The block of a preview that means that somebody else had a hand in the copy.
_CHANGED: Final = frozenset({"not_ours", "copy_not_ours"})
_LEFT: Final = frozenset({"copy_changed", "copy_gone", "copy_smart", "copy_several"})


@dataclass(frozen=True, slots=True)
class SavedCopy:
    """A copy that BeatNeat made and that is there, as far as its journal says. ``copy_id`` stays
    the same as long as it is the same playlist in the same place."""

    copy_id: str
    program: CopyProgram
    playlist: PlaylistRef
    playlist_name: str
    # Of the file, without its ending, or of the playlist in JRiver.
    name: str
    written_at: str
    change_id: str
    path: str | None = None
    device: str | None = None
    folder: str | None = None
    keep_missing: bool = False
    # Which JRiver it is in, as the journal calls it.
    scope: str | None = None

    def kept(self) -> dict[str, Any]:
        """What the choice remembers of the copy, for a day when the journal can't show it."""

        return {**asdict(self), "playlist": str(self.playlist)}

    @classmethod
    def from_kept(cls, copy_id: str, value: Mapping[str, Any]) -> SavedCopy | None:
        try:
            found = cls(**{**value, "playlist": PlaylistRef.parse(value["playlist"])})
        except (KeyError, TypeError, ValueError):
            return None
        return found if found.copy_id == copy_id else None

    @property
    def place(self) -> str:
        """The program, for a person."""

        named = {"kodi": f"Kodi ({self.device})", "navidrome": NAVIDROME}
        return named.get(self.program, "JRiver")

    @property
    def target(self) -> CopyTarget:
        return CopyTarget(
            self.program,
            name=self.name,
            device=self.device,
            folder=self.folder if self.program == "navidrome" else None,
            keep_missing=self.keep_missing,
        )

    def document(self) -> Document:
        return {
            "copy_id": self.copy_id,
            "program": self.program,
            "device": self.device,
            "folder": self.folder,
            "name": self.name,
            "path": self.path,
            "playlist": str(self.playlist),
            "playlist_name": self.playlist_name,
            "written_at": self.written_at,
            "change_id": self.change_id,
        }


class _Look:
    """Sees a copy as it would be written tonight, and says why the old one stays."""

    def __init__(self, copy: SavedCopy, old: Remembered | None) -> None:
        self.copy, self.old = copy, old
        # Another copy stands there since that look (a person's Undo, or a copy that was continued).
        self.known = old if old is not None and old.change_id == copy.change_id else None
        self.made: MadeCopy | None = None
        self.missed: list[PlaylistEntry] = []

    def __call__(self, made: MadeCopy, same: bool) -> PlaylistNotice | None:
        self.made, path = made, None if isinstance(made, JRiverCopy) else made.path
        if path is not None and normalize_path(path) != normalize_path(self.copy.path or path):
            return blocked("copy_moved", program=self.copy.place)
        # A copy that has these songs already is right for the new one too. Copying it again would
        # write nothing, so the person could not free it.
        if not same and self._other_playlist(made):
            return blocked("other_playlist")
        if not made.reading.songs:
            return None  # the block about an empty playlist says it
        before = Counter[str]() if self.known is None else self.known.left_out
        self.missed = []
        for entry in made.missed():
            if before[song_key(entry)] > 0:
                before[song_key(entry)] -= 1  # that place stayed behind before
            else:
                self.missed.append(entry)
        if not self.missed:
            return None
        count = f"{len(_songs(self.missed)):,}"
        if self.copy.program == JRIVER:
            return blocked("songs_not_listed", count=count)
        missing = blocked("songs_missing", count=count)
        if made.reading.ref.program != "plex":
            missing = replace(missing, help=FILES_MISSING_HELP)
        return self._away() or missing

    def _other_playlist(self, made: MadeCopy) -> bool:
        """Whether Plex has another playlist under this number: another server, or a new library.
        A playlist that only got another name is the same one."""

        reading = made.reading
        if reading.ref.program != "plex":
            return False
        if self.old is not None and self.old.origin and reading.origin:
            return self.old.origin != reading.origin
        return reading.name != self.copy.playlist_name

    def _away(self) -> PlaylistNotice | None:
        """A drive that is off explains more than the songs do. It is asked now: an answer from a
        moment ago says nothing about a drive that just went off."""

        # A song on a share that the playlist itself names is always left out, as in a preview.
        paths = [entry.path for entry in _songs(self.missed) if entry.path]
        local = [path for path in paths if not Path(path).drive.startswith("\\\\")]
        for root in volume_roots(local):
            if not volume_answers(root):
                root_of = volume_root_finder()
                count = sum(root_of(path) == root for path in local)
                return blocked("songs_away", count=f"{count:,}", folder=root)
        return None


@dataclass(frozen=True, slots=True)
class _Row:
    """A copy as the page shows it. ``block``: why Settings keep BeatNeat from renewing it."""

    copy: SavedCopy
    tick: Tick | None = None
    last: CopyResult | None = None
    block: PlaylistNotice | None = None
    # The change that stopped while it was writing this copy.
    stopped: ArrangeChange | None = None

    def document(self) -> Document:
        return {
            **self.copy.document(),
            "every_night": self.tick is not None,
            "by_app": self.tick is not None and self.tick.by_app,
            "blocked": None if self.block is None else self.block.document(),
            "open": None if self.stopped is None else self.stopped.document(),
            "last": None if self.last is None else self.last.document(),
        }


class NightlyCopies:
    """Lists the copies, keeps which are renewed every night, and renews those."""

    def __init__(
        self,
        copies: PlaylistCopies,
        clock: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    ) -> None:
        self.copies, self.clock = copies, clock
        self.sessions = copies.files.factory
        self.store = CopiesStore(self.sessions)

    # ---- which copies there are ------------------------------------------------------------------
    def saved(self) -> dict[str, SavedCopy]:
        return {name: row.copy for name, row in self._rows(CopiesState()).items()}

    def _rows(self, state: CopiesState) -> dict[str, _Row]:
        """Every copy that is there, and the ticked ones in a JRiver that Settings don't have now.
        A tick whose copy is in neither has no row: the Undo took the only copy away."""

        settings = self.copies.files.use.settings()
        found = [*self._files(), *self._in_jriver()]
        there = {copy.copy_id for copy, _stopped in found}
        scope = None if self.copies.jriver is None else self.copies.jriver.scope
        for name, tick in state.ticked.items():
            copy = None if name in there else SavedCopy.from_kept(name, tick.copy)
            if copy is not None and copy.program == JRIVER and copy.scope != scope:
                found.append((copy, None))
        found.sort(key=lambda one: (one[0].playlist_name.casefold(), one[0].place, one[0].name))
        return {
            copy.copy_id: _Row(
                copy,
                state.ticked.get(copy.copy_id),
                state.last.get(copy.copy_id),
                _blocked_by_settings(copy, settings, scope),
                stopped,
            )
            for copy, stopped in found
        }

    def _files(self) -> list[tuple[SavedCopy, ArrangeChange | None]]:
        found = []
        stopped = {
            event.target_key: playlist_file_change(event)
            for event in playlist_file_heads(self.sessions, rules=False)
        }
        for event in written_playlist_copies(self.sessions):
            try:
                plan = PlaylistFilePlan.deserialize(event.plan_document)
            except CompanionFileError:
                continue
            if event.phase == "UNDONE" and plan.existing is None:
                continue  # the Undo took the only copy away
            program = _program_of(plan)
            if program is not None:
                copy = SavedCopy(
                    file_copy_id(plan),
                    program,
                    PlaylistRef.parse(plan.playlist),
                    plan.name,
                    plan.copy_name or plan.target.stem,
                    _moment(event.occurred_at),
                    event.operation_id,
                    str(plan.target),
                    plan.place if program == "kodi" else None,
                    str(plan.target.parent),
                    plan.keep_missing,
                )
                change = stopped.get(event.target_key)
                found.append((copy, change if change and change.state == "open" else None))
        return found

    def _in_jriver(self) -> list[tuple[SavedCopy, ArrangeChange | None]]:
        jriver = self.copies.jriver
        return [
            (
                SavedCopy(
                    copy.copy_id,
                    JRIVER,
                    copy.playlist,
                    copy.playlist_name,
                    copy.name,
                    copy.written_at,
                    copy.change_id,
                    scope=copy.scope,
                ),
                copy.stopped,
            )
            for copy in (() if jriver is None else jriver.written())
        ]

    # ---- the page --------------------------------------------------------------------------------
    def listing(self) -> Document:
        """Every copy with its tick and its last renewal, and the schedule."""

        state, now, settings = self.store.load(), self.clock(), self.copies.files.use.settings()
        found = self._rows(state)
        rows, root_of = [], volume_root_finder()
        for row in found.values():
            last = row.last
            if last is not None and _when(last.at) < _when(row.copy.written_at):
                last = None  # the person copied it again since, or undid the renewal
            if row.tick or row.stopped or not _is_gone(row.copy, last, root_of):
                rows.append(replace(row, last=last).document())
        window, active = overnight_window(settings), _active(state, found)
        return {
            "copies": rows,
            "unreadable": state.lost != "",
            "schedule": {"start": window.start, "end": window.end},
            "next_at": _iso(next_renewal(active, window, now)),
            "last_run": _last_run(replace(state, ticked=_standing(state, found))),
        }

    def active(self) -> CopiesState:
        """The state with the ticks that a night can do something about. A tick whose copy is gone
        for good is dropped first."""

        state = self.store.load()
        if not state.ticked:
            return state
        found = self._rows(state)
        return _active(self._tidy(state, found), found)

    def tidy(self) -> None:
        """Drop the ticks whose only copy was undone. Before a person copies a playlist: a copy
        that begins anew begins without a tick."""

        state = self.store.load()
        if state.ticked:
            self._tidy(state, self._rows(state))

    def tell_lost(self) -> None:
        """Say once in Activity that choices could not be read. The page says it until the person
        chooses again."""

        if self.store.load().lost != "new":
            return
        with self.copies.writing():
            self.store.change(lambda state: replace(state, lost="told"), self.clock())
            record_summary(
                self.sessions,
                tool=ACTIVITY_TOOL,
                title=ACTIVITY_TITLE,
                summary="Some copies are no longer renewed",
                entries=[(ACTIVITY_TITLE, CHOICES_LOST)],
            )

    def _tidy(self, state: CopiesState, found: Mapping[str, _Row]) -> CopiesState:
        gone = state.ticked.keys() - found.keys()
        if not gone:
            return state

        def step(state: CopiesState) -> CopiesState:
            ticked = {name: tick for name, tick in state.ticked.items() if name not in gone}
            last = {name: end for name, end in state.last.items() if name not in gone}
            return replace(state, ticked=ticked, last=last)

        with self.copies.writing():
            return self.store.change(step, self.clock())

    def tick(self, copy_id: str, every_night: bool, *, by_app: bool = False) -> Document:
        """Renew this copy every night from now on, or no longer. ``by_app``: an AI app asks."""

        state = self.store.load()
        found = self._rows(state)
        row, now = found.get(copy_id), self.clock()
        self._tidy(state, found)
        if row is None:
            raise ValueError("BeatNeat has no such copy. Read the list of copies again.")

        def step(state: CopiesState) -> CopiesState:
            ticked = {name: tick for name, tick in state.ticked.items() if name != copy_id}
            if every_night:
                old = state.ticked.get(copy_id)
                since = now.isoformat() if old is None else old.since
                # What the person chose stays the person's.
                app = by_app and (old is None or old.by_app)
                ticked[copy_id] = Tick(since, row.copy.kept(), app)
            # The person looked at the list. An AI app doesn't speak for them.
            return replace(state, ticked=ticked, lost=state.lost if by_app else "")

        with self.copies.writing():
            state = self.store.change(step, now)
        return replace(row, tick=state.ticked.get(copy_id), last=state.last.get(copy_id)).document()

    # ---- the renewal -----------------------------------------------------------------------------
    def renew(self, wanted: Collection[str] | None, controls: PlaylistControls) -> Document:
        """Renew the ticked copies, one after the other (``wanted``: only these of them)."""

        while not _RENEWING.acquire(timeout=0.2):
            controls.progress("BeatNeat renews copies already. This starts when that is done.")
            if controls.is_cancelled():
                return _ended([], Counter(), 0, stopped=True)
        try:
            return self._renew(wanted, controls)
        finally:
            _RENEWING.release()

    def _renew(self, wanted: Collection[str] | None, controls: PlaylistControls) -> Document:
        state = self.store.load()
        found = self._rows(state)
        state = self._tidy(state, found)
        if wanted is not None and not state.ticked.keys() >= set(wanted):
            raise ValueError('Only a copy with "every_night" is renewed. Tick it first.')
        chosen = [
            row
            for name, row in found.items()
            if row.tick is not None and (wanted is None or name in wanted)
        ]
        began, rows = self.clock().isoformat(), []
        ends: Counter[CopyEnd] = Counter()
        news: list[tuple[str, str]] = []
        for number, row in enumerate(chosen, 1):
            copy = row.copy
            if controls.is_cancelled():
                break
            controls.position(number - 1, len(chosen), f"Renewing {copy.name} in {copy.place}.")
            tick, before = self._now(copy.copy_id)
            if tick is None:
                continue  # the person took the tick away since
            told = _named(controls, copy, number, len(chosen))
            result = self._renewed(row, before, _Wanted(self, copy.copy_id).controls(told))
            if result.status == "stopped":
                if controls.is_cancelled():
                    break
                continue  # the same, while BeatNeat looked for the songs
            self._keep(copy, result, found)
            rows.append(replace(row, last=result).document())
            ends[result.status] += 1
            known = None if before is None else (before.status, before.message, before.songs)
            if result.status in {"left", "kept", "failed"} and known != (
                result.status,
                result.message,
                result.songs,
            ):
                news.append((f"{copy.name} in {copy.place}", _with_names(result)))
        now = self.clock()

        def step(state: CopiesState) -> CopiesState:
            since = began if wanted is None or state.ran_since is None else state.ran_since
            return replace(state, ran_at=now.isoformat(), ran_since=since)

        with self.copies.writing():
            self.store.change(step, now)
            self._tell(news)
        stopped = len(rows) < len(chosen) and controls.is_cancelled()
        return _ended(rows, ends, len(chosen), stopped=stopped)

    def _now(self, copy_id: str) -> tuple[Tick | None, CopyResult | None]:
        state = self.store.load()
        return state.ticked.get(copy_id), state.last.get(copy_id)

    def _keep(self, copy: SavedCopy, result: CopyResult, found: Collection[str]) -> None:
        def step(state: CopiesState) -> CopiesState:
            last = {name: end for name, end in state.last.items() if name in found}
            ticked, tick = dict(state.ticked), state.ticked.get(copy.copy_id)
            if tick is not None:
                ticked[copy.copy_id] = replace(tick, copy=copy.kept())
            return replace(state, ticked=ticked, last={**last, copy.copy_id: result})

        with self.copies.writing():
            self.store.change(step, self.clock())

    def _tell(self, news: Sequence[tuple[str, str]]) -> None:
        """Say in Activity which copies stayed as they were. A reason that stays the same is said
        once, and the page has it every day."""

        if news:
            count = f"{len(news):,} cop{'y was' if len(news) == 1 else 'ies were'} not renewed"
            record_summary(
                self.sessions,
                tool=ACTIVITY_TOOL,
                title=ACTIVITY_TITLE,
                summary=count,
                entries=news,
            )

    def _renewed(
        self, row: _Row, before: CopyResult | None, controls: PlaylistControls
    ) -> CopyResult:
        """Renew one copy, or say why it stays. It never raises for this copy alone."""

        kept = CopyResult(
            "kept",
            "",
            wrote=None if before is None else before.wrote,
            digest=None if before is None else before.digest,
        )
        try:
            if row.block is not None:
                result = _because(kept, row.block)
            else:
                result = self._write(row.copy, kept, controls)
        except (OSError, ValueError) as error:
            _LOG.info("A playlist copy was not renewed: %s", type(error).__name__)
            result = _because(kept, blocked("refused", detail=error_words(error)))
        return replace(result, at=self.clock().isoformat())

    def _write(self, copy: SavedCopy, kept: CopyResult, controls: PlaylistControls) -> CopyResult:
        if (waits := self._song_waits(copy)) is not None:
            return _because(kept, waits)
        look = _Look(copy, self.copies.memory.get(copy.copy_id))
        row = self.copies.preview(
            copy.playlist, copy.target, controls=controls, renewal=Renewal(look.known, look)
        )
        if row["status"] == "cancelled":
            return replace(kept, status="stopped", message=STOPPED)
        if look.missed:
            if copy.program == JRIVER and look.made is not None:
                # The next try only asks for the songs that weren't found.
                late = frozenset(map(song_key, look.missed))
                self.copies.remember(look.made, copy.change_id, late)
            kept = replace(kept, left_out=len(_songs(look.missed)), songs=_names(look.missed))
        notice = self._in_the_way(copy, kept, row)
        if notice is None and row["status"] == "ready":
            notice = self._song_waits(copy)  # a file moved while the playlist was read
        if notice is not None:
            return _because(kept, notice)
        entries = [] if look.made is None else look.made.entries
        behind = [entries[song["place"] - 1] for song in row["left_out"]]
        kept = replace(kept, left_out=len(_songs(behind)), songs=_names(behind))
        if row["status"] == "unchanged":
            self.copies.remember(look.made, copy.change_id, copy_id=copy.copy_id)
            return replace(kept, status="current", message=CURRENT, written=row["written"])
        # Execute reads the source again. Check under the same lock as Plex capture and repair.
        done = self.copies.execute(
            row["confirmation_id"],
            replace_file=True,
            controls=controls,
            before_write=lambda: self._song_waits(copy),
        )
        ends: dict[str, CopyEnd] = {
            "applied": "renewed",
            "stopped": "stopped",
            "interrupted": "failed",
        }
        end = ends.get(done["status"], "kept")
        result = replace(
            kept, status=end, code=done.get("code", ""), message=done["message"], help=done["help"]
        )
        if done["change_id"] is None:
            return result
        return replace(
            result,
            change_id=done["change_id"],
            written=done["written"],
            message=(
                _renewed_words(done["written"], kept.left_out)
                if end == "renewed"
                else done["message"]
            ),
            help="" if end == "renewed" else done["help"],
            wrote=done["change_id"],
            digest=row["digest"],
        )

    def _song_waits(self, copy: SavedCopy) -> PlaylistNotice | None:
        """Whether BeatNeat's own work on this Plex playlist is still open: the list may lack a song
        that comes back. The words stay the same from night to night, so Activity has them once."""

        if copy.playlist.program != "plex":
            return None
        waiting = songs_to_put_back(self.sessions, copy.playlist.key)
        if not waiting:
            return None
        if needs_the_person(waiting, self.clock()):
            return blocked("song_overdue")
        return replace(blocked("waiting_song"), help=SONG_WAITS_HELP)

    def _in_the_way(
        self, copy: SavedCopy, kept: CopyResult, row: Mapping[str, Any]
    ) -> PlaylistNotice | None:
        """Why this copy is not written now, after a look at the playlist and at the copy."""

        block = row["blocked"]
        if block is not None and row["status"] == "blocked":
            if block["code"] in _CHANGED:
                return blocked("copy_changed", name=copy.name, program=copy.place)
            if block["code"] == "copy_missing":
                return blocked("copy_gone", name=copy.name, program=copy.place)
            if block["code"] in {"nothing_to_write", "none_listed"} and not row["songs"]:
                return blocked("source_empty")
            return PlaylistNotice(**block)
        if row["status"] == "ready" and row["replaces"] is None:
            # Nothing is there. In JRiver the playlist is, but somebody emptied it.
            code = "copy_changed" if copy.program == JRIVER else "copy_gone"
            return blocked(code, name=copy.name, program=copy.place)
        undone = kept.wrote is not None and self._was_undone(copy, kept.wrote)
        if undone and row["status"] == "ready" and row["digest"] == kept.digest:
            return blocked("copy_undone")
        return None

    def _was_undone(self, copy: SavedCopy, change_id: str) -> bool:
        if copy.program == JRIVER:
            change = None if self.copies.jriver is None else self.copies.jriver.change(change_id)
        else:
            events = self.copies.files.transactions.store.transaction(change_id)
            change = playlist_file_change(events[-1]) if events else None
        return change is not None and change.state == "undone"


class _Wanted:
    """Stops the renewal of a copy when its tick goes while BeatNeat looks for the songs."""

    def __init__(self, copies: NightlyCopies, copy_id: str) -> None:
        self.copies, self.copy_id = copies, copy_id
        self.off, self.looked = False, monotonic()

    def _is_off(self) -> bool:
        if not self.off:
            self.off = self.copies.store.load().ticked.get(self.copy_id) is None
            self.looked = monotonic()
        return self.off

    def controls(self, controls: PlaylistControls) -> PlaylistControls:
        def stopped() -> bool:
            late = monotonic() - self.looked >= _LOOK_AGAIN
            return controls.is_cancelled() or self.off or (late and self._is_off())

        return replace(
            controls,
            is_cancelled=stopped,
            begin_write=lambda message: not self._is_off() and controls.begin_write(message),
        )


def _standing(state: CopiesState, found: Mapping[str, _Row]) -> dict[str, Tick]:
    return {name: tick for name, tick in state.ticked.items() if name in found}


def _active(state: CopiesState, found: Mapping[str, _Row]) -> CopiesState:
    standing = _standing(state, found)
    return replace(
        state, ticked={name: tick for name, tick in standing.items() if found[name].block is None}
    )


def _blocked_by_settings(
    copy: SavedCopy, settings: Any, scope: str | None
) -> PlaylistNotice | None:
    """What Settings say about the program of a copy (no request)."""

    off, moved = blocked("copy_off", program=copy.place), blocked("copy_moved", program=copy.place)
    if copy.program == JRIVER:
        elsewhere = blocked("copy_elsewhere", program=copy.place)
        return off if scope is None else None if copy.scope == scope else elsewhere
    if copy.program == "kodi":
        devices = [one for one in settings.media_server_kodi if one.label == copy.device]
        if not devices or not devices[0].enabled:
            return off
        if (block := kodi_block(devices[0])) is not None:
            return block
        folders = [devices[0].playlist_folder]
    else:
        if not settings.media_server_navidrome.enabled:
            return off
        folders = [one.local_root for one in settings.media_server_navidrome.mappings]
    here = normalize_path(Path(copy.folder or ""))
    return None if any(normalize_path(Path(one)) == here for one in folders) else moved


# ---- the schedule --------------------------------------------------------------------------------
def overnight_window(settings: Any) -> OvernightSettings:
    """The hours that the other overnight work has too (Settings, "Overnight")."""

    return OvernightSettings(
        start=settings.overnight_measure_start, end=settings.overnight_measure_end
    )


def waits_for_another_try(state: CopiesState, night: Night) -> tuple[str, ...]:
    """The ticked copies that had no turn this night, or that stayed for a reason that can pass."""

    return tuple(
        name
        for name in state.ticked
        if (last := state.last.get(name)) is None
        or _when(last.at) < _when(night.window)
        or last.status == "kept"
    )


def next_renewal(state: CopiesState, window: OvernightSettings, now: datetime) -> datetime | None:
    """When BeatNeat renews copies next, if it runs then. None: nothing is ticked, or there is no
    window."""

    if not state.ticked:
        return None
    began, night = window.window_containing(now), state.night
    if began is not None:
        if night is None or night.window != began.isoformat():
            return now
        if not night.done and night.tries < MOST_TRIES and waits_for_another_try(state, night):
            return max(now, _when(night.next_at)) if night.next_at else now
    return window.next_start(now)


# ---- words and small things ----------------------------------------------------------------------
def _because(kept: CopyResult, notice: PlaylistNotice) -> CopyResult:
    end: CopyEnd = "kept"
    if notice.code in _LEFT:
        end = "left"
    elif notice.code == "copy_undone":
        end = "current"
    return replace(
        kept,
        status=end,
        code=notice.code,
        message=notice.reason,
        help=notice.help,
        change_id=notice.change_id,
    )


def _renewed_words(written: int, left_out: int) -> str:
    words = f"Renewed with {written:,} song{'' if written == 1 else 's'}."
    if left_out:
        words += f" {left_out:,} song{'' if left_out == 1 else 's'} could not go along."
    return words


def _with_names(result: CopyResult) -> str:
    """The reason in one text with the songs it is about, for Activity."""

    if not result.songs or result.code not in {"songs_missing", "songs_not_listed", "songs_away"}:
        return result.message
    more = " …" if len(result.songs) == SONGS_NAMED < result.left_out else ""
    return f"{result.message} {', '.join(result.songs)}{more}"


def _songs(entries: Sequence[PlaylistEntry]) -> list[PlaylistEntry]:
    """Each song once, however many places it has in the playlist."""

    songs: dict[str, PlaylistEntry] = {}
    for entry in entries:
        songs.setdefault(song_key(entry), entry)
    return list(songs.values())


def _names(entries: Sequence[PlaylistEntry]) -> tuple[str, ...]:
    """The first few songs by name."""

    names = []
    for entry in _songs(entries)[:SONGS_NAMED]:
        title = entry.title or PureWindowsPath(entry.path or entry.key).stem
        names.append(f"{entry.artist} - {title}" if entry.artist else title)
    return tuple(names)


def _ended(rows: list[Document], ends: Counter[CopyEnd], total: int, *, stopped: bool) -> Document:
    return {
        "copies": rows,
        "counts": {end: ends[end] for end in COPY_ENDS if end != "stopped"},
        "total": total,
        "stopped": stopped,
    }


def _last_run(state: CopiesState) -> Document | None:
    """When BeatNeat last renewed copies, and how the ticked ones ended then."""

    if state.ran_at is None or state.ran_since is None:
        return None
    since = _when(state.ran_since)
    ends = Counter(
        last.status
        for name, last in state.last.items()
        if name in state.ticked and _when(last.at) >= since
    )
    return {"at": state.ran_at, **{end: ends[end] for end in COPY_ENDS if end != "stopped"}}


def _is_gone(
    copy: SavedCopy, last: CopyResult | None, root_of: Callable[[Path | str], Path]
) -> bool:
    """Whether a person took the copy away, as far as BeatNeat can see without a long wait."""

    if last is not None and last.code == "copy_gone":
        return True
    if copy.path is None:
        return False
    path = Path(copy.path)
    return volume_answers_cached(root_of(path)) and not path.is_file()


def _named(
    controls: PlaylistControls, copy: SavedCopy, number: int, count: int
) -> PlaylistControls:
    """Every message names the copy it is about, and the bar counts copies."""

    front = f"{copy.name} ({number} of {count}): "

    def step(message: str) -> None:
        controls.position(number - 1, count, front + message)

    return replace(
        controls,
        progress=step,
        begin_write=lambda message: controls.begin_write(front + message),
        position=lambda _done, _total, message: step(message),
    )


def _program_of(plan: PlaylistFilePlan) -> CopyProgram | None:
    programs: tuple[CopyProgram, ...] = ("kodi", "navidrome")
    return next(
        (
            program
            for program in programs
            if plan.recipe_id == playlist_file_owner("copy", program, plan.place, plan.playlist)
        ),
        None,
    )


def _moment(seconds: int) -> str:
    return datetime.fromtimestamp(seconds).astimezone().isoformat()


def _when(moment: str) -> datetime:
    return datetime.fromisoformat(moment)


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.isoformat()


__all__ = [
    "ACTIVITY_TITLE",
    "ACTIVITY_TOOL",
    "CHOICES_LOST",
    "COPY_ENDS",
    "CURRENT",
    "MOST_TRIES",
    "TRY_AGAIN",
    "CopiesState",
    "CopiesStore",
    "CopyEnd",
    "CopyResult",
    "Night",
    "NightlyCopies",
    "SavedCopy",
    "Tick",
    "next_renewal",
    "overnight_window",
    "waits_for_another_try",
]
