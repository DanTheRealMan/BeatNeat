"""The Plex writer of the Playlists page (0.9.11). No song may be lost from a playlist, wherever
a change breaks off.

* **Up to 100 steps** are sent one by one; no song leaves the playlist (``rearrange``).
* **More:** BeatNeat makes a copy in Plex and reads it back song by song, reads the playlist once
  more, empties it and fills it in pages. The first time on a server and Plex version it tries
  this on a small playlist of its own. When Plex can't do it there or does it another way, this
  version of Plex only gets single steps. A server in trouble says nothing about that, so the next
  change tries again. A choice about a change that stopped never waits for the trial: when it
  fails, single steps do it.

At every moment one playlist in Plex that the journal names holds all songs. So a copy only goes
when the playlist was read back and holds everything that belongs in it, and a new copy is there
before an old one goes. An emptying that Plex did not finish may still arrive: until that is over
(``LATE``), nothing is changed or closed as unchanged. A single step may arrive late too. It takes
no song away, so a choice can be made at once.

In both cases every other writer waits (``plex_playlist_hold``), also after the change has ended.
Then BeatNeat looks at the playlist once more and says what became of it (``plex_arrange_look``).
What a late command did to a change that was closed can be put back: in a change of its own, because
nothing may follow the last event of the closed one.

The journal (``db/plex_arrange_journal``) holds the whole old and new order before the first
command, and every command to the playlist before it is sent. After a stop nothing goes on by
itself: a person chooses Continue, Put back or Keep. Each choice reads the playlist first, and
works out from what it reads and the journal (``plex_arrange_state``) what is left to do. Songs that
somebody added in the meantime are never taken out: Put back leaves them at the end.
"""

from __future__ import annotations

import re
from collections import Counter, deque
from collections.abc import Callable, Collection, Iterable, Sequence
from contextlib import suppress
from dataclasses import replace
from typing import Final, cast
from unicodedata import normalize
from uuid import uuid4

from beatneat.application import plex_playlist_refill as refill
from beatneat.application.batch_planning import plan_digest
from beatneat.application.playlist_contract import (
    ArrangeChange,
    ArrangeOrder,
    Choice,
    Claim,
    PlaylistControls,
    PlaylistNotice,
    Program,
    WritePlan,
    WriteResult,
    blocked,
)
from beatneat.application.plex_integration import (
    PlexAccessRefusedError,
    PlexClient,
    PlexIntegrationError,
    PlexNotFoundError,
    PlexPathMapper,
    PlexPlaylistItem,
    PlexUnavailableError,
)
from beatneat.application.plex_playlist_refill import (
    SINGLE_LIMIT,
    PartlyEmptied,
    PlaylistChanged,
    PlaylistDiffers,
    PlaylistWrites,
    Rows,
    SongsRefused,
    Wanted,
    beyond,
    rows_of,
    says_no,
    single_steps,
    song_pages,
    songs_of,
    unanswered,
)
from beatneat.application.plex_playlist_writer import SongsNotAdded
from beatneat.automation.playlist_recovery import remove_verified_playlist
from beatneat.automation.playlist_settlements import PlaylistWriteHolds
from beatneat.automation.plex_arrange_look import (
    again_words,
    arrived,
    came_late,
    copy_words,
    differences,
    load_run,
    look_again,
    moment_words,
    rule_note,
    server_of,
)
from beatneat.automation.plex_arrange_state import (
    BACK,
    NEW_ORDER,
    OLD_ORDER,
    UNCHANGED,
    Own,
    Run,
    Server,
    Since,
    change_of,
    clock,
    copied,
    count,
    counted,
    emptied_until,
    emptying_open,
    late_words,
    names,
    own_playlists,
    own_title,
    pending_until,
    since_now,
    stays,
    step_until,
    wait_until,
    words_of,
)
from beatneat.automation.plex_arrange_state import Log as _Log
from beatneat.automation.plex_playlist_hold import playlist_hold
from beatneat.automation.plex_playlist_recipes import PlexPlaylistRecipes
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.plex_arrange_journal import (
    ArrangeHead,
    Details,
    PlexArrangeJournal,
    chunks,
    closing,
)
from beatneat.db.plex_playlist_carry_repository import PlexPlaylistCarryStore
from beatneat.ui.messages_tools_plex import PLAYLIST_ADD_UNCONFIRMED

type Connect = Callable[[], tuple[UserSettings, PlexClient, PlexPathMapper]]

_CHANGED: Final = f"The playlist changed after the preview. {UNCHANGED}"
_AGAIN: Final = "Preview it again to see the new order."
_GAP: Final = (
    "BeatNeat emptied the playlist and filled it again. A song added to the playlist in Plex "
    "during these seconds may be missing."
)
_ERRORS: Final = (PlexIntegrationError, ValueError, OSError)
# How many songs that Plex refuses the trial tries, and after how many of them a change stops.
_TRIES, _MANY = 12, 25
# Before BeatNeat says how a change ended, a step that Plex did not answer gets this many seconds.
_LAST_LOOK: Final = 10


class _NoRefill(PlaylistDiffers):
    """The trial went another way, and the playlist was left alone."""


class _NoCopy(PlaylistDiffers):
    """The playlist holds these songs, but Plex takes them into no other playlist."""

    def __init__(self, songs: Sequence[str]) -> None:
        super().__init__("The playlist holds a song that Plex takes into no other.")
        self.songs = tuple(songs)


class PlexPlaylistWriter:
    """The Plex writer of ``application/playlist_contract.PlaylistWriter``."""

    program: Program = "plex"

    def __init__(
        self,
        factory: SessionFactory,
        connect: Connect,
        keep_writing: Callable[[], None] = lambda: None,
    ) -> None:
        """``connect`` raises ValueError when Plex isn't set up. ``keep_writing`` raises when this
        process has lost the right to write."""

        self.journal = PlexArrangeJournal(factory)
        self.carries = PlexPlaylistCarryStore(factory)
        self.connect, self.keep_writing = connect, keep_writing

    # ---- the plan -------------------------------------------------------------------------------
    def plan(self, order: ArrangeOrder) -> WritePlan:
        return self._plan(order)[1]

    def _plan(self, order: ArrangeOrder) -> tuple[Server | None, WritePlan]:
        def stopped(block: PlaylistNotice) -> tuple[None, WritePlan]:
            return None, WritePlan("moves", 0, "", blocked=block)

        try:
            client = self.connect()[1]
        except ValueError:
            return stopped(blocked("not_set_up", program="Plex"))
        try:
            server = server_of(client)
            block = self._block(server, order)
        except (PlexIntegrationError, OSError):
            return stopped(blocked("unreachable", program="Plex"))
        if block is not None:
            return stopped(block)
        evidence = plan_digest([server.machine, server.version])
        if order.copy_name is not None:
            message = (
                f"BeatNeat makes the new playlist {order.copy_name} in Plex. "
                f"{order.name} stays as it is."
            )
            return server, WritePlan("new", len(order.after), message, evidence)
        rows = tuple((int(entry), song) for entry, song in order.before)
        song = dict(order.before)
        steps = single_steps(
            rows,
            [(int(entry), song[entry]) for entry in order.after],
            {song[entry] for entry, _stays in order.leaves},
        )
        songs = [song[entry] for entry in order.after]
        if _refills(songs_of(rows), songs, steps.commands) and (
            self.journal.trial(server.identity, server.version) is not False
        ):
            message = (
                "BeatNeat makes a copy in Plex, empties the playlist and fills it in the new "
                "order. Don't add songs to it in Plex meanwhile. The first time, BeatNeat tries "
                "this on a small playlist of its own. Undo of older changes to this playlist "
                "won't work after that."
            )
            return server, WritePlan("refill", len(rows) + len(order.after), message, evidence)
        repeats = len(steps.removes)
        message = " ".join(
            [
                f"BeatNeat takes {count(repeats, 'repeat')} out." if repeats else "",
                f"BeatNeat moves {count(len(steps.moves), 'song')} one by one."
                if steps.moves
                else "",
            ]
        ).strip()
        return server, WritePlan("moves", steps.commands, message, evidence)

    def _block(self, server: Server, order: ArrangeOrder) -> PlaylistNotice | None:
        other = self.journal.unfinished(server.scope, server.identity)
        if other is not None:
            notice = blocked(
                "open_change",
                playlist=other.started.get("title") or "",
                change_id=other.change_id if other.source == "arrange" else None,
            )
            if other.source == "arrange":
                return notice
            return replace(
                notice, help="Finish or undo it under Build on the Playlists page first."
            )
        held = playlist_hold(self.journal.factory, server.client, [order.ref.key])
        if held is not None:
            return held
        reason = PlaylistWriteHolds(self.journal.factory).blocked_reason(
            server.machine, server.client.server_url, order.ref.key, include_carries=False
        )
        if reason is not None:
            return PlaylistNotice("open_change", reason)
        if self._song_waits({order.ref.key}):
            return blocked("waiting_song")
        if any(re.fullmatch(r"[1-9][0-9]{0,19}", song) is None for _entry, song in order.before):
            return blocked("unreadable", detail="Plex did not give every song a number.")
        if order.copy_name is not None and _named(server.client, order.copy_name):
            return blocked("name_taken", name=order.copy_name)
        return None

    def _unconfirmed(self, server: Server) -> set[str]:
        return PlaylistWriteHolds(self.journal.factory).blocked(
            server.machine, server.client.server_url, include_carries=False
        )

    def _song_waits(self, keys: set[str]) -> bool:
        """Whether a song whose file moved still has to go back into one of these playlists."""

        return any(carry.playlist_key in keys for carry in self.carries.open_carries())

    # ---- apply ----------------------------------------------------------------------------------
    def execute(
        self, order: ArrangeOrder, plan: WritePlan, claim: Claim, controls: PlaylistControls
    ) -> WriteResult:
        server, now = self._plan(order)
        if now.blocked is not None or server is None:
            notice = now.blocked or blocked("unreachable", program="Plex")
            return WriteResult("refused", notice.reason, help=notice.help)
        self.look_again(server)
        writes = PlaylistWrites(server.client, server.machine, lambda *_step: None)
        items = server.client.list_playlist_items(order.ref.key)
        if (
            now.document() != plan.document()
            or tuple((str(entry), song) for entry, song in rows_of(items)) != order.before
            or (order.copy_name is None and writes.name(order.ref.key) != order.name)
        ):
            return WriteResult("refused", _CHANGED, help=_AGAIN)
        if not controls.begin_write("Changing the playlist in Plex."):
            return WriteResult("stopped", f"Stopped. {UNCHANGED}")
        place = {entry: number for number, (entry, _song) in enumerate(order.before)}
        started = {
            "source": "arrange",
            "playlist_key": order.ref.key,
            "title": order.name,
            "copy_name": order.copy_name,
            "method": plan.method,
            "machine": server.identity,
            "version": server.version,
            "tracks": len(order.after),
            "songs_before": len(order.before),
        }
        before = [[item.playlist_item_id, item.rating_key, words_of(item)] for item in items]
        after = [place[entry] for entry in order.after]
        log = _Log(self.journal, order.change_id, server.scope, self.keep_writing)
        log.add(
            [
                ("STARTED", started),
                *(
                    ("EDIT_STEP", {"phase": "saved", "before": part})
                    for _at, part in chunks(before)
                ),
                *(("EDIT_STEP", {"phase": "saved", "after": part}) for _at, part in chunks(after)),
            ],
            claim,
        )
        run = self._load(server, order.change_id, controls)
        run.planned = plan.method
        try:
            if run.copy_name is not None:
                return self._write_new(run)
            return self._arrange(run, rows_of(items))
        except _ERRORS as exc:
            return self._broke_off(run, exc)

    def _broke_off(self, run: Run, error: Exception) -> WriteResult:
        """An Apply that could not go on. When Plex answers and the playlist was not touched, it is
        left in order at once."""

        if isinstance(error, PlexIntegrationError) and not isinstance(error, PlexUnavailableError):
            try:
                rows = run.writes().rows(run.key) if run.copy_name is None else ()
                if run.copy_name is None and _untouched(run, rows):
                    ended = self._give_up(run, rows)
                    help_text = _AGAIN
                    if isinstance(error, _NoRefill):
                        help_text += " BeatNeat then moves the songs one by one."
                    return WriteResult("refused", f"{error} {ended.message}", help=help_text)
            except _ERRORS:
                pass
        return self._stopped(run, error)

    def _stopped(self, run: Run, error: Exception) -> WriteResult:
        change = self.change(run.log.change_id)
        choices = () if change is None else change.choices
        words = [*([] if change is None else [change.message]), str(error), *run.notes]
        return WriteResult("interrupted", " ".join(words), run.log.change_id, choices=choices)

    def _load(
        self, server: Server, change_id: str, controls: PlaylistControls | None = None
    ) -> Run:
        return load_run(self.journal.factory, server, change_id, self.keep_writing, controls)

    # ---- the way to the wanted order ------------------------------------------------------------
    def _arrange(self, run: Run, seen: Rows) -> WriteResult:
        """Bring the playlist from ``seen`` into the wanted order, and end there. Right before the
        first command it must still be ``seen``: what somebody did since stops the change."""

        writes = run.writes()
        while True:
            try:
                songs = self._bring(run, writes, seen)
                break
            except SongsRefused as exc:
                self._leave_out(run, exc)
                seen = writes.rows(run.key)
        self._ask(run)
        rows = writes.rows(run.key)
        if songs_of(rows) != songs or writes.name(run.key) is None:
            raise PlaylistDiffers("The playlist is not in the order BeatNeat gave it.")
        self._last_look(run, run.key, rows)
        run.log.step("complete")
        return self._done(run, rows)

    def _last_look(self, run: Run, key: str, rows: Rows) -> None:
        """An earlier step that Plex did not answer may arrive just now. Look once more before
        saying what the playlist holds."""

        if (late := run.log.facts.get("late")) is None or step_until({"late": late}) is None:
            return
        refill.pause(_LAST_LOOK)
        if (now := run.writes().rows(key)) != rows:
            if arrived(rows, now, late):
                run.landed()
            run.log.step("settled")
            what = "Somebody changed the playlist just now."
            if came_late(rows, now, late):
                what = (
                    "Plex carried out an earlier step only now, so the playlist changed once more."
                )
            raise PlaylistDiffers(
                f"{what} It has {count(len(now), 'song')}: {names(map(run.words, songs_of(now)))}."
            )

    def _bring(self, run: Run, writes: PlaylistWrites, rows: Rows) -> list[str]:
        """One of the ways to the wanted order; the songs it has."""

        self._without_gone(run, rows)
        now = songs_of(rows)
        # Songs that Plex did not take before are tried once more: it may only have been in trouble.
        wanted = _less(run.wanted(), run.left_out, now)
        songs = songs_of(wanted)
        if now == songs[: len(rows)]:
            # Its songs are the first of the wanted order already.
            if len(rows) == len(songs):
                return songs
            writes.unchanged(run.key, rows)
            run.total = len(songs)
            return self._fill(run, writes, run.key, rows, songs, "fill")
        if self._may_refill(run, rows, wanted):
            run.total = len(run.before) + len(songs)
            copied = self._copy(run, rows)
            self._note_fixed(run, rows)
            if copied is not None:
                run.highest = max(entry for entry, _song in rows)
                try:
                    left = writes.empty(run.key, rows, copied)
                except PartlyEmptied as exc:
                    if isinstance(exc.__cause__, PlexIntegrationError) and says_no(exc.__cause__):
                        self._tried(run, False)
                    raise
                except PlexIntegrationError as exc:
                    if not says_no(exc):
                        raise
                    self._tried(run, False)
                    self._steps_instead(run, exc)
                else:
                    if left:
                        return self._bring(run, writes, left)  # somebody added these meanwhile
                    songs = _without(songs_of(run.wanted()), run.left_out, ())
                    return self._fill(run, writes, run.key, (), songs, "fill")
        steps = single_steps(rows, wanted, run.leaving())
        if rows != tuple(run.base or run.old_rows):
            # What a later start compares the playlist with.
            run.base = list(rows)
            for at, part in chunks(rows):
                run.log.step("base", base=part, first=at == 0)
        writes.unchanged(run.key, rows)
        run.total, run.offset = steps.total, 0
        writes.rearrange(run.key, rows, steps)
        return songs

    def _done(self, run: Run, rows: Rows) -> WriteResult:
        back, told = run.back, _left_out(run, songs_of(rows))
        came = "came in between"
        if _maybe_late(run, [run.song(song) for song, _words in run.added]):
            came = "somebody added, or one of BeatNeat's steps late"
        told += self._clean(run, rows)
        late = self._late(run, rows)
        run.log.facts.pop("copy", None)
        songs = songs_of(rows)
        run.log.add(
            [
                (
                    "UNDONE" if back else "EDITED",
                    {
                        "phase": "done",
                        "digest": run.digest(songs),
                        "tracks": len(rows),
                        "told": told,
                        "late": late,
                    },
                )
            ]
        )
        words = [OLD_ORDER if back else NEW_ORDER]
        if run.added:
            words.append(
                f"At its end {'is' if len(run.added) == 1 else 'are'} "
                f"{count(len(run.added), 'song')} that {came}."
            )
        if run.log.facts.get("emptied"):
            words.append(_GAP)
        # With a song left out, the numbers no longer stand where the old ones did.
        entries = () if run.left_out else tuple(str(entry) for entry, _song in rows)
        return WriteResult(
            "undone" if back else "applied",
            " ".join([*words, *told, *late_words(late), *run.notes]),
            run.log.change_id,
            entries,
            () if back else ("undo",),
        )

    def _late(self, run: Run, rows: Rows) -> Details | None:
        """What a change notes that ends while a step may still arrive: since when, and just before
        it what the playlist holds. None: nothing comes any more."""

        late = _open_step(run, rows)
        run.log.facts = {**run.log.facts, "sent": None, "late": late}
        if late is None:
            return None
        for at, part in chunks(rows):
            run.log.step("held", held=part, first=at == 0)
        return {"what": "step", "since": late["since"], "copies": []}

    def _may_refill(self, run: Run, rows: Rows, wanted: Wanted) -> bool:
        """Whether the playlist may be emptied: it saves steps, and this Plex does it as it should.
        ``_trial`` finds that out when nobody knows yet."""

        commands = single_steps(rows, wanted, run.leaving()).commands
        if not _refills(songs_of(rows), songs_of(wanted), commands):
            return False
        if not {*run.left_out, *run.fixed}.isdisjoint(songs_of(rows)):
            return False  # what Plex doesn't take again must not leave
        server = run.server
        works = (run.log.facts.get("trials") or {}).get(server.version)
        if works is None:
            works = self.journal.trial(server.identity, server.version)
        if works is None:
            try:
                works = self._trial(run, rows)
            except PlexIntegrationError:
                if run.planned:
                    raise  # otherwise single steps do it: the choice must have a way
            # Many requests went by, so somebody may have changed the playlist.
            run.writes().unchanged(run.key, rows)
        if works is False:
            self._steps_instead(run)
        self._note_fixed(run, rows)
        return bool(works) and set(run.fixed).isdisjoint(songs_of(rows))

    def _note_fixed(self, run: Run, rows: Rows) -> None:
        """Say why it takes single steps when a song could not come back after an emptying."""

        there = set(songs_of(rows))
        fixed = [song for song in dict.fromkeys(run.fixed) if song in there]
        note = (
            f"Plex takes {names(map(run.words, fixed))} into no other playlist now, so BeatNeat "
            "changed the order one song at a time."
        )
        if fixed and note not in run.notes:
            run.notes.append(note)

    def _steps_instead(self, run: Run, error: Exception | None = None) -> None:
        """This version of Plex can't empty and refill a playlist. Whoever confirmed that way gets
        another preview; a choice about a change that stopped goes on with single steps."""

        if run.planned == "refill":
            raise _NoRefill(
                "This version of Plex can't empty and refill a playlist as BeatNeat needs it, so "
                "your playlist was left alone."
            ) from error

    # ---- songs that Plex has no more ------------------------------------------------------------
    def _without_gone(self, run: Run, rows: Rows) -> None:
        """Leave out the songs that Plex no longer has. A person hears their names first: they are
        only left out when the same choice is made again."""

        there = {*songs_of(rows), *run.left_out}
        missing = [song for song in dict.fromkeys(songs_of(run.wanted())) if song not in there]
        if not missing:
            return
        held: set[str] = set()
        for own in run.own:
            if own.kind == "copy" and own.key is not None and own.digest is not None:
                try:
                    held.update(songs_of(run.writes().rows(own.key)))
                except PlexNotFoundError:
                    continue
        known = held - {run.song(song) for song in run.gone}
        gone = _not_in_plex(run.server.client, [song for song in missing if song not in known])
        if new := [song for song in gone if song not in run.gone]:
            for _at, part in chunks(new):
                run.log.step("gone", gone=part)
            raise ValueError(
                f"Plex no longer has {count(len(new), 'song')} of this playlist: "
                f"{names(map(run.words, new))}. {_again(run)}"
            )
        run.left_out += gone

    def _leave_out(self, run: Run, error: SongsRefused) -> None:
        """Plex did not take these songs. The others go on, and a person hears of all of them at
        once in the end."""

        new = [song for song in error.songs if song not in {*run.refused, *run.unasked}]
        run.left_out += [song for song in error.songs if song not in run.left_out]
        if new:
            run.unasked += new
            run.log.step("tried_songs", tried=new)
        if len(run.unasked) >= _MANY:
            self._ask(run)

    def _ask(self, run: Run) -> None:
        """Stop when the playlist would lack songs that no person knows of yet."""

        new, run.unasked = run.unasked, []
        if not new:
            return
        for _at, part in chunks(new):
            run.log.step("refused", refused=part)
        raise ValueError(
            f"Plex did not take {count(len(new), 'song')} into the playlist: "
            f"{names(map(run.words, new))}. {_again(run)}"
        )

    def _fill(
        self,
        run: Run,
        writes: PlaylistWrites,
        key: str,
        rows: Rows,
        songs: list[str],
        what: str,
        held: Collection[str] = (),
    ) -> list[str]:
        """Add what is still missing behind ``rows``; the songs that stand there then. ``held``:
        what the playlist itself holds, when this fills its copy."""

        while True:
            try:
                writes.append(key, rows, songs[len(rows) :], what)
                return songs
            except SongsRefused as exc:
                if fixed := [song for song in exc.songs if song in held]:
                    raise _NoCopy(fixed) from exc
                self._leave_out(run, exc)
                rows = writes.rows(key)
                songs = _without(songs, run.left_out, songs_of(rows))
                if songs_of(rows) != songs[: len(rows)]:
                    raise PlaylistDiffers("Plex did not take the songs in their order.") from exc

    # ---- playlists of BeatNeat's own ------------------------------------------------------------
    def _make(self, run: Run, kind: str, writes: PlaylistWrites) -> Own:
        own = Own(
            "trial" if kind == "trial" else "copy",
            own_title(kind, run.title, run.log.change_id, run.made),
            since=since_now(),
        )
        run.own.append(own)
        run.made += 1
        run.log.step(kind, title=own.title, since=own.since)
        own.key = self._create(run, writes, own.title, "own_made")
        return own

    def _create(self, run: Run, writes: PlaylistWrites, title: str, made: str) -> str:
        """Make a playlist that was announced, and note its number. Whoever can't note it says its
        name, because nobody else may know of it."""

        try:
            key = writes.create(title)
        except PlexIntegrationError as exc:
            with suppress(*_ERRORS):
                if not unanswered(exc) and not _named(run.server.client, title):
                    run.log.step("not_made", title=title)
                    run.own = [own for own in run.own if own.title != title]
            raise
        try:
            run.log.step(made, key=key)
        except Exception as exc:
            raise ValueError(f"{exc} {stays([title])[0]}") from exc
        return key

    def _copy(self, run: Run, rows: Rows) -> list[str] | None:
        """A copy in Plex that holds every song of the playlist and of the old order, read back
        just now; its songs. None: Plex takes a song of the playlist into no other playlist. Older
        copies stay until the end, so all songs are somewhere at every moment."""

        quiet = run.writes(journal=False)
        now = songs_of(rows)
        songs = [song for _entry, song in run.old_order() if song not in run.left_out]
        songs += beyond(now, songs)
        for own in reversed(run.own):
            if own.kind != "copy" or own.key is None or own.digest is None or own.leaving:
                continue
            if quiet.name(own.key) is None:
                continue
            found = songs_of(quiet.rows(own.key))
            if run.digest(found) == own.digest and not beyond([*songs], found):
                run.offset = len(run.before)
                return found
        run.controls.position(0, run.total, "Making a copy of the playlist in Plex.")
        own = self._make(run, "copy", quiet)
        key = str(own.key)
        try:
            songs = self._fill(run, quiet, key, (), songs, "copy", now)
        except _NoCopy as exc:
            run.fixed += exc.songs
            self._remove(run, own, now)
            return None
        if songs_of(quiet.rows(key)) != songs or quiet.name(key) is None:
            raise PlaylistDiffers("Plex did not copy every song.")
        own.digest = run.digest(songs)
        run.log.facts = {**run.log.facts, "copy": own.title, "whole": not run.left_out}
        run.log.step("copy_checked", digest=own.digest)
        self._ask(run)
        run.offset = len(songs)
        return songs

    def _trial(self, run: Run, rows: Rows) -> bool | None:
        """Whether this version of Plex empties and refills a playlist as it should, tried on a
        playlist of BeatNeat's own. None: it takes no song of this playlist into another one. An
        error on the way is no answer to that."""

        run.controls.progress("Trying it on a small playlist of BeatNeat's own first.")
        writes = PlaylistWrites(
            run.server.client, run.server.machine, lambda *_step: self.keep_writing()
        )
        own = self._make(run, "trial", writes)
        works: bool | None = None
        try:
            if made := self._some_songs(run, writes, str(own.key), rows):
                works = self._refilled(writes, own, made)
        except PlexIntegrationError as exc:
            self._remove(run, own, ())
            if isinstance(exc, PlexUnavailableError):
                raise
            raise PlexIntegrationError(
                f"BeatNeat's trial on a small playlist of its own failed. {exc}"
            ) from exc
        self._remove(run, own, ())
        if works is not None:
            self._tried(run, works)
        return works

    def _tried(self, run: Run, works: bool) -> None:
        """Note for later changes what this version of Plex can do."""

        trials = {**(run.log.facts.get("trials") or {}), run.server.version: works}
        run.log.facts = {**run.log.facts, "trials": trials}
        run.log.step("tried", works=works)

    def _some_songs(self, run: Run, writes: PlaylistWrites, key: str, rows: Rows) -> Rows:
        """Put up to four songs of the playlist into the trial. One that Plex doesn't take is
        noted instead: it could not come back into the playlist either."""

        made: Rows = ()
        left = deque(dict.fromkeys(songs_of(rows)))
        while left and len(made) < 4 and len(run.fixed) < _TRIES:
            part = [left.popleft() for _ in range(min(4 - len(made), len(left)))]
            try:
                made = writes.append(key, made, part)
            except SongsRefused as exc:
                run.fixed += exc.songs
                made = writes.rows(key)
                there = {*songs_of(made), *exc.songs}
                left.extendleft(song for song in reversed(part) if song not in there)
        return made

    def _refilled(self, writes: PlaylistWrites, own: Own, made: Rows) -> bool:
        """Fill the trial playlist, empty it, and fill it in another order."""

        key = str(own.key)
        for seconds in (2, 8, 0):  # a server in trouble may take it a moment later
            try:
                made = writes.append(key, made, songs_of(made)[:1])  # a repeat belongs to it
                break
            except PlaylistDiffers as exc:
                if not isinstance(exc, SongsRefused) or not seconds:
                    _no_trouble(exc)
                    return False  # nor may it take the repeats of a playlist back
                refill.pause(seconds)
        if writes.rows(key) != made:
            raise PlaylistChanged("Somebody else changed BeatNeat's trial playlist.")
        first = songs_of(made)
        other = [*first[1:], first[0]]
        try:
            writes.empty(key, made, first)
        except PlaylistChanged:
            raise
        except PlaylistDiffers:
            return False
        except PlexIntegrationError as exc:
            if says_no(exc) or (isinstance(exc, PlexAccessRefusedError) and exc.status == 403):
                return False
            raise
        try:
            writes.append(key, (), other)
        except (PlaylistChanged, SongsRefused) as exc:
            _no_trouble(exc)
            raise
        except PlaylistDiffers as exc:
            _no_trouble(exc)
            return False
        return songs_of(writes.rows(key)) == other and writes.name(key) == own.title

    def _remove(self, run: Run, own: Own, now: Sequence[str]) -> str:
        """Remove a playlist that BeatNeat made, when it is as BeatNeat left it. A copy only goes
        when the playlist holds its songs (``now``). "": it is gone; otherwise what to say."""

        writes, client = run.writes(journal=False), run.server.client
        title = own.title
        try:
            if own.key is None:
                # Its number never arrived. The name alone proves nothing, so it stays.
                if words := _unnumbered(client, title, own.since):
                    return words
            elif (found := writes.name(own.key)) is None:
                if not client.playlist_gone(own.key):
                    return stays([title])[0]
            else:
                title = found
                held = songs_of(writes.rows(own.key))
                if title != own.title or not _ours(run, own, held):
                    return f"Somebody else changed it. {stays([title])[0]}"
                lacks = set(held) - set(now) - run.leaving()
                if own.kind == "copy" and lacks:
                    known = names(run.words(song) for song in dict.fromkeys(held) if song in lacks)
                    return (
                        f"BeatNeat's playlist {title} stays in Plex, because it holds songs that "
                        f"the playlist lacks: {known}."
                    )
                own.leaving = True
                run.log.step("removing", title=own.title)
                remove_verified_playlist(
                    client, own.key, run.server.scope, PlexPlaylistRecipes._server
                )
        except _ERRORS:
            return (
                f"BeatNeat could not remove its playlist {title}. Delete it in Plex if it is "
                "still there."
            )
        run.own = [other for other in run.own if other is not own]
        if run.log.facts.get("copy") == own.title:
            run.log.facts = {**run.log.facts, "copy": None}
        run.log.step("removed", title=own.title)
        return ""

    def _clean(self, run: Run, rows: Rows, *, keep_copies: bool = False) -> list[str]:
        """Remove what BeatNeat made beside the playlist, which was just read back whole; what to
        say of those that stay."""

        now, told = songs_of(rows), []
        for own in list(run.own):
            if keep_copies and own.kind == "copy" and own.key is not None:
                if (name := run.writes(journal=False).name(own.key)) is not None:
                    told.append(
                        f"BeatNeat's copy {name} stays in Plex, because Plex never said whether it "
                        "emptied the playlist. Delete it there when the playlist has all songs "
                        "you want."
                    )
            elif words := self._remove(run, own, now):
                told.append(words)
        return told

    # ---- a new playlist -------------------------------------------------------------------------
    def _write_new(self, run: Run) -> WriteResult:
        """Make the arranged copy, or go on with it."""

        writes, name, new = run.writes(), str(run.copy_name), run.new
        if new is None:
            if _named(run.server.client, name):
                raise ValueError(
                    f"Plex has a playlist with the name {name} now, but BeatNeat can't tell "
                    "whether it is the one it made. Look at it in Plex. When you don't need it, "
                    "delete it there and continue."
                )
            run.log.step("new", since=since_now())
            new = self._create(run, writes, name, "new_made")
        rows = writes.rows(new)
        run.log.facts = {**run.log.facts, "sent": None, "late": _open_step(run, rows)}
        self._without_gone(run, rows)
        there = songs_of(rows)
        songs = _without(songs_of(run.wanted()), run.left_out, there)
        if there != songs[: len(rows)]:
            # Whoever goes on knows of the songs that Plex did not take.
            run.left_out += [song for song in run.refused if song not in run.left_out]
            songs = _without(songs, run.left_out, there)
        if there != songs[: len(rows)]:
            raise PlaylistDiffers(f"Somebody else changed the new playlist {name}.")
        run.total = len(songs)
        songs = self._fill(run, writes, new, rows, songs, "fill")
        self._ask(run)
        rows = writes.rows(new)
        if songs_of(rows) != songs or writes.name(new) != name:
            raise PlaylistDiffers(f"The new playlist {name} is not as BeatNeat filled it.")
        self._last_look(run, new, rows)
        told, digest, late = _left_out(run, songs), run.digest(songs), self._late(run, rows)
        done = {"phase": "done", "digest": digest, "tracks": len(rows), "told": told, "late": late}
        run.log.add([("EDITED", done)])
        message = f"The new playlist {name} is in Plex. BeatNeat read it back song by song."
        return WriteResult(
            "applied",
            " ".join([message, *told, *late_words(late), *run.notes]),
            run.log.change_id,
            tuple(str(entry) for entry, _song in rows),
            ("undo",),
        )

    def _remove_new(self, run: Run) -> WriteResult:
        """Undo, or Put back after a stop: take the new playlist away again."""

        name, client, key = str(run.copy_name), run.server.client, run.new
        writes = run.writes(journal=False)
        done = run.log.state == "EDITED"
        gone, unnumbered, rows = False, "", cast("Rows", ())
        if key is None:
            # Its number never arrived. The name alone proves nothing, so it stays.
            unnumbered = _unnumbered(client, name, run.new_since)
            gone = not unnumbered
        elif writes.name(key) is None:
            gone = client.playlist_gone(key)
        else:
            rows = writes.rows(key)
            songs, made = songs_of(rows), songs_of(run.forward())
            less = [song for song in made if song not in run.missing]
            ours = (
                run.digest(songs) == run.done
                or came_late(run.held, rows, run.log.facts.get("late"))
                if run.done is not None
                else songs in (made[: len(songs)], less[: len(songs)])
            )
            if ours and writes.name(key) == name:
                if done:
                    run.log.add([("UNDO_STARTED", {"phase": "remove"})])
                run.log.step("removing", title=name)
                remove_verified_playlist(client, key, run.server.scope, PlexPlaylistRecipes._server)
                gone = True
        if not gone and done:
            return WriteResult(
                "refused",
                f"The playlist {name} changed since BeatNeat made it, so it stays.",
                run.log.change_id,
                choices=("undo",),
                help="Delete it in Plex if you don't need it.",
            )
        called = (None if key is None else writes.name(key)) or name
        what = f"A playlist with the name {called} is in Plex. "
        what += "Delete it there if you don't need it."
        stayed = f"BeatNeat stopped working on it. {unnumbered or what}"
        late = None
        if gone:
            run.log.close(phase="done", told=[])
        else:
            late = self._late(run, rows)
            run.log.close(phase="closed", kept=True, told=[stayed], late=late)
        words = [f"The new playlist {name} is no longer in Plex."] if gone else [stayed]
        return WriteResult("undone", " ".join([*words, *late_words(late)]), run.log.change_id)

    # ---- undo and the choices after a stop ------------------------------------------------------
    def settle(self, change_id: str, choice: Choice, controls: PlaylistControls) -> WriteResult:
        head = self.journal.head(change_id)
        if head is None:
            raise ValueError("BeatNeat has no such change of a Plex playlist.")
        choices = () if (change := self.change(change_id)) is None else change.choices
        if choice not in choices:
            raise ValueError("This can't be done with the change any more. Look at it again.")

        def refused(
            message: str, help_text: str = "", rest: Sequence[Choice] | None = None
        ) -> WriteResult:
            return WriteResult(
                "refused",
                message,
                change_id,
                choices=choices if rest is None else tuple(rest),
                help=help_text,
            )

        if choice == "keep":
            return self._keep(head, controls)
        server = server_of(self.connect()[1])
        if server.identity != head.started.get("machine"):
            return refused("This playlist is on another Plex server.")
        if not controls.begin_write("Checking the playlist in Plex."):
            return WriteResult("stopped", "Stopped. Nothing was changed.", change_id, (), choices)
        self.look_again(server)
        run = self._load(server, change_id, controls)
        run.notes = rule_note(self.journal.factory, run)
        keys = {run.key, run.new, *(own.key for own in run.own)} - {None}
        held = playlist_hold(
            self.journal.factory, server.client, keys, waits_only=True, but=change_id
        )
        if held is not None:
            return refused(held.reason, held.help)
        if not keys.isdisjoint(self._unconfirmed(server)):
            return refused(PLAYLIST_ADD_UNCONFIRMED.text)
        other = self.journal.unfinished(server.scope, server.identity, but=change_id)
        if other is not None:
            return refused(f"Finish the change of the playlist {other.started.get('title')} first.")

        def song_waits() -> WriteResult | None:
            if not self._song_waits({key for key in keys if key is not None}):
                return None
            until = pending_until(run.log.facts)  # the song waits for that too
            when = "first" if until is None else f"after {clock(until)}"
            reason = blocked("waiting_song").reason
            return refused(reason, f"Sync with Plex {when}. Then try again.")

        try:
            if run.copy_name is not None:
                if (waits := song_waits()) is not None:
                    return waits
                return self._write_new(run) if choice == "continue" else self._remove_new(run)
            try:
                items = server.client.list_playlist_items(run.key)
            except PlexNotFoundError:
                items = ()
                name = None
            else:
                name = run.writes().name(run.key)
            if name is None:
                return refused(*self._no_playlist(run))
            rows = rows_of(items)
            if (until := run.on_its_way(rows)) is not None:
                run.came(beyond(songs_of(rows), songs_of(run.old_order())))
                return refused(
                    "Plex did not finish emptying the playlist, and may still do it."
                    + copied(run.log.facts),
                    f"Choose this again after {clock(until)}. Until then BeatNeat leaves the "
                    "playlist and the copy as they are.",
                )
            if (waits := song_waits()) is not None:
                return waits
            run.unsure = emptying_open(run.log.facts, rows)
            late = run.log.facts.get("late")
            came = came_late(run.held, rows, late)
            if late is not None and arrived(run.held, rows, late):
                run.landed()
            late, pages = _open_step(run, rows), run.open_pages()
            # What nobody waits for any more may be there twice. Each event has room for a few.
            pages = [page for page in pages if late is None or page not in late["pages"]][-2:]
            done = {"emptying": None, "sent": None, "late": late, "pages": pages}
            run.log.facts = {**run.log.facts, **done}
            if name != run.title:
                run.notes.append(f"In Plex the playlist {run.title} has the name {name} now.")
            if choice == "undo":
                if not came and not _as_left(run, songs_of(rows)):
                    words = "The playlist changed since, so its old order can't come back."
                    if late is None:  # otherwise a new order has to wait too
                        words += again_words(self.journal.factory, run, rows)
                    return refused(words)
                trials = run.log.facts.get("trials")
                run.log.facts = {"trials": trials, "late": late, "pages": pages}
                run.log.add([("UNDO_STARTED", {"phase": "back"})])
                return self._arrange(run, rows)
            if choice == "continue":
                if strange := _strange(run, items):
                    return refused(
                        strange,
                        "Put the old order back, or keep the playlist as it is. Songs that "
                        "were added in between stay either way.",
                        BACK,
                    )
                return self._arrange(run, rows)
            if head.open:
                return self._put_back(run, items)
            if (newer := self._newer(run, head, items)) is not None:
                return refused(*newer)
            closed, run = run, self._anew(run, head)
            result = self._put_back(run, items, lambda: self._began(head, closed))
            if result.status == "undone":
                told = f"The old order was put back {moment_words()}."
                self.journal.look(
                    head, [told, *copy_words(closed, songs_of(run.writes().rows(run.key)))]
                )
            return result
        except _ERRORS as exc:
            return self._stopped(run, exc)

    def _newer(
        self, run: Run, head: ArrangeHead, items: tuple[PlexPlaylistItem, ...]
    ) -> tuple[str, str] | None:
        """Why the old order of a closed change must not come back, and where it is: somebody
        changed the playlist since BeatNeat looked at it. None: it still is as it was then."""

        rows, found = rows_of(items), self.journal.found(head)
        if songs_of(rows) == [run.song(song) for _entry, song in found]:
            return None
        if songs_of(rows) == songs_of(run.old_order()):
            return "The playlist has its old order again already.", ""
        run.titles = {item.rating_key: words_of(item) for item in items}
        told, _gone, _off = differences(run, found, rows)
        words = ["The playlist changed since BeatNeat looked at it, so its old order can't come"]
        again = again_words(self.journal.factory, run, rows)
        copies = self._copies(run)
        where = f"The songs of the old order are in BeatNeat's copy {copies[-1]}." if copies else ""
        return " ".join([*words, "back.", *told]) + again, where

    def _copies(self, run: Run) -> list[str]:
        """The names of the copies that are still as BeatNeat checked them."""

        writes = run.writes(journal=False)
        return [
            name
            for own in run.own
            if own.kind == "copy" and own.digest is not None and own.key is not None
            if (name := writes.name(own.key)) is not None
            if _ours(run, own, songs_of(writes.rows(own.key)))
        ]

    def _no_playlist(self, run: Run) -> tuple[str, str, tuple[Choice, ...]]:
        """Somebody deleted the playlist itself in Plex: what to say, and what can still be done."""

        if run.log.state in {"EDITED", "UNDONE", "ABANDONED"}:
            return "The playlist is no longer in Plex, so its old order can't come back.", "", ()
        copies = self._copies(run)
        where = f" Its songs are in BeatNeat's copy {copies[-1]}." if copies else ""
        help_text = "Keep closes the change and leaves the copy in Plex." if copies else ""
        return f"The playlist is no longer in Plex.{where}", help_text, ("keep",)

    def _anew(self, run: Run, head: ArrangeHead) -> Run:
        """A change of its own that puts the old order of a closed one back."""

        facts = {
            "touched": True,
            "trials": run.log.facts.get("trials"),
            "pages": run.open_pages()[-2:],
        }
        log = _Log(self.journal, uuid4().hex, run.server.scope, self.keep_writing, facts=facts)
        before = [[entry, run.song(song), words] for entry, song, words in run.before]
        added = [[run.song(song), words] for song, words in run.added]
        saved = [
            *({"phase": "added", "added": part} for _at, part in chunks(added)),
            *({"phase": "saved", "before": part} for _at, part in chunks(before)),
            *({"phase": "saved", "after": part} for _at, part in chunks(run.after)),
        ]
        started = {**run.started, "again": head.change_id, "version": run.server.version}
        log.add([("STARTED", started), *(("EDIT_STEP", details) for details in saved)])
        again = self._load(run.server, log.change_id, run.controls)
        again.notes = run.notes
        return again

    def _began(self, head: ArrangeHead, run: Run) -> None:
        """Say in a closed change that another one puts its old order back. That one is under way by
        then: as long as it isn't, the closed one keeps its button, whatever breaks off."""

        began = f"BeatNeat began to put the old order back {moment_words()}. That is a new change."
        keep = [f"Keep the copy {own.title} until it is done." for own in run.own if own.digest]
        self.journal.look(head, [began, *keep])

    def _put_back(
        self,
        run: Run,
        items: tuple[PlexPlaylistItem, ...],
        began: Callable[[], None] = lambda: None,
    ) -> WriteResult:
        rows = rows_of(items)
        if _untouched(run, rows):
            return self._give_up(run, rows)
        songs, old = songs_of(rows), songs_of(run.old_order())
        # After a look a person knows what is too much, so a single song counts too.
        ours = run.too_much(songs, old, least=1 if run.started.get("again") else 2)
        if ours:
            run.notes.append(
                "Plex had carried out one of BeatNeat's steps late, so "
                f"{count(len(ours), 'song')} stood in the playlist once more than before."
            )
        words = {item.rating_key: words_of(item) for item in items}
        added = [[song, words[song]] for song in beyond(songs, [*old, *ours])]
        facts = {**run.log.facts, "stage": None}
        if any(own.leaving and own.title == facts.get("copy") for own in run.own):
            facts["copy"] = None  # it may be gone, so a new one is made
        run.log.facts = facts
        run.log.add(
            [
                ("UNDO_STARTED", {"phase": "back"}),
                *(("UNDO_STEP", {"phase": "added", "added": part}) for _at, part in chunks(added)),
            ]
        )
        run.added += [(song, name) for song, name in added]
        began()
        return self._arrange(run, rows)

    def _give_up(self, run: Run, rows: Rows) -> WriteResult:
        """The playlist was never touched: remove what BeatNeat made beside it, and close."""

        run.log.facts = {**run.log.facts, "sent": None, "late": _open_step(run, rows)}
        self._last_look(run, run.key, rows)
        told = self._clean(run, rows, keep_copies=run.unsure)
        late = self._late(run, rows)
        run.log.close(phase="closed", closed=True, told=told, late=late)
        return WriteResult(
            "undone",
            " ".join([UNCHANGED, *told, *late_words(late), *run.notes]),
            run.log.change_id,
            tuple(str(entry) for entry, _song in rows) if rows == run.old_rows else (),
        )

    def _keep(self, head: ArrangeHead, controls: PlaylistControls) -> WriteResult:
        """End the change where it is. It only looks which of BeatNeat's own playlists are still
        there, so it works without Plex too."""

        if not controls.begin_write("Closing the change."):
            return WriteResult(
                "stopped",
                "Stopped. Nothing was changed.",
                head.change_id,
                (),
                change_of(head).choices,
            )
        left, rows = self._left_behind(head)
        details: Details = {"phase": "closed", "kept": True, **left}
        # A change that is only begun has no step that could still arrive.
        step = "UNDO_STEP" if head.back else "EDIT_STEP"
        held = [
            (step, {"phase": "held", "held": part, "first": at == 0, "facts": left["facts"]})
            for at, part in chunks(rows if left["late"] is not None else ())
        ]
        events = [*held, *closing(head.state, details)]
        self.journal.add(head.change_id, head.scope, head.events, events)
        ended = self.change(head.change_id)
        message = " ".join(details["told"]) if ended is None else ended.message
        return WriteResult("kept", message, head.change_id)

    def _left_behind(self, head: ArrangeHead) -> tuple[Details, Rows]:
        """What the journal must hold of a change that is closed as it is: its ``facts``, what a
        person is ``told``, whether somebody ``deleted`` the playlist, and, when Plex may still
        change it, ``late``: since when, and the copies that must stay until then. And what the
        playlist holds, if Plex says so."""

        facts, deleted, rows = dict(head.latest.get("facts") or {}), False, cast("Rows", ())
        try:
            server = server_of(self.connect()[1])
            if server.identity != head.started.get("machine"):
                raise ValueError("Another Plex server is set up now.")
            there = {row.rating_key: row.title for row in server.client.playlist_inventory()}
            run = self._load(server, head.change_id)
            key = run.new if run.copy_name is not None else run.key
            deleted = key is not None and key not in there
            rows = run.writes().rows(key) if key in there else ()
            if not emptying_open(facts, rows):
                facts["emptying"] = None
            facts["sent"], facts["late"] = None, _open_step(run, rows) if key in there else None
        except _ERRORS:
            there = None
        told, copies, empties = [], [], emptied_until(facts) is not None
        for own in own_playlists(self.journal.events(head.change_id)):
            title, where = own.title, "may still be in Plex, which did not answer now."
            if there is not None:
                where = "stays in Plex."
                if own.key is not None:
                    title = there.get(own.key, "")
                if title not in there.values():
                    if own.key is None and wait_until(own.since) is not None:
                        told.append(_may_appear(own.title))
                    continue
            if empties and own.kind == "copy":
                copies.append(title)
                continue
            when = ""
            if own.kind == "copy":
                when = " when you don't need its songs"
                if not deleted:
                    when = " when the playlist has all songs you want"
            told.append(f"BeatNeat's playlist {title} {where} Delete it there{when}.")
        what, late = "empty" if empties else "step", None
        for name in ("emptying",) if empties else ("late", "sent"):  # the newer one holds longer
            if (row := facts.get(name)) is not None and wait_until(row["since"]) is not None:
                late = {"what": what, "since": row["since"], "copies": copies}
        return {"facts": facts, "told": told, "late": late, "deleted": deleted}, rows

    def looks_due(self) -> bool:
        """Whether a change ended while Plex could still change its playlist, and nobody has looked
        since, or whether one that stopped waits for that."""

        return any(
            not head.open or pending_until(head.latest.get("facts") or {}) is not None
            for head in self.journal.waiting()
        )

    def look_again(self, server: Server | None = None) -> None:
        """Say what became of the playlists where Plex could still carry out a command, as far as
        that is certain now."""

        look_again(
            self.journal.factory,
            lambda: server or server_of(self.connect()[1]),
            self.keep_writing,
        )

    # ---- the history ----------------------------------------------------------------------------
    def changes(self, limit: int) -> tuple[ArrangeChange, ...]:
        looks = self.journal.looks()
        heads = self.journal.heads(max(0, limit))
        for head in heads:
            self._count(head)
        return tuple(change_of(head, looks.get(head.change_id)) for head in heads)

    def _count(self, head: ArrangeHead) -> None:
        if head.open or head.latest.get("late"):
            counted(self.journal, head, note=False)

    def change(self, change_id: str) -> ArrangeChange | None:
        head = self.journal.head(change_id)
        if head is None:
            return None
        self._count(head)
        looks = self.journal.looks() if head.latest.get("late") else {}
        return change_of(head, looks.get(change_id))


# ---- small steps --------------------------------------------------------------------------------
def _refills(songs: Sequence[str], wanted: Sequence[str], commands: int) -> bool:
    """More than 100 steps, and more than a copy, emptying and filling take."""

    pages = sum(1 for page in (*song_pages(songs), *song_pages(wanted)) if page)
    return commands > SINGLE_LIMIT and commands > pages


def _without(songs: Iterable[str], out: Collection[str], there: Iterable[str]) -> list[str]:
    """These songs without those in ``out``, but for as many of them as are ``there`` already."""

    return songs_of(_less([(None, song) for song in songs], out, there))


def _less(
    wanted: Wanted, out: Collection[str], there: Iterable[str]
) -> list[tuple[int | None, str]]:
    held = Counter(song for song in there if song in out)
    left = []
    for entry, song in wanted:
        if song not in out or held[song] > 0:
            held[song] -= 1
            left.append((entry, song))
    return left


def _left_out(run: Run, there: Collection[str]) -> list[str]:
    """Which songs the playlist had to go without, and why."""

    told = []
    out = [song for song in dict.fromkeys(run.left_out) if song not in there]
    if repeats := [song for song in dict.fromkeys(run.left_out) if song in there]:
        told.append(
            f"Plex did not take every repeat, so there are fewer of: "
            f"{names(map(run.words, repeats))}."
        )
    for why, songs in (
        ("Plex no longer has", [song for song in out if song in run.gone]),
        ("Plex did not take", [song for song in out if song not in run.gone]),
    ):
        if songs:
            them = "it" if len(songs) == 1 else "them"
            told.append(
                f"{why} {count(len(songs), 'song')}, so BeatNeat left {them} out: "
                f"{names(map(run.words, songs))}."
            )
    return told


def _no_trouble(error: PlaylistDiffers) -> None:
    """Only a clear no says what this version of Plex can do. When its answer was an error of a
    server in trouble, that error is raised, and the next change tries again."""

    # A successful reply followed by a verified omission is a refusal, not an outage.
    if isinstance(error.__cause__, SongsNotAdded):
        return
    if isinstance(cause := error.__cause__, PlexIntegrationError) and not says_no(cause):
        raise cause


def _as_left(run: Run, songs: list[str]) -> bool:
    """Whether the playlist still has the order the change gave it. The numbers of its entries
    don't count: a later change that was undone gave them new ones."""

    out = run.gone | run.refused
    new = [song for song in songs_of(run.wanted()) if song not in out]
    return songs == new or run.done == run.digest(songs)


def _ours(run: Run, own: Own, held: Sequence[str]) -> bool:
    if own.digest is not None:
        return run.digest(held) == own.digest
    if own.kind == "trial":
        known = {run.song(song) for _entry, song, _words in run.before}
        return len(held) <= 5 and set(held) <= known | {song for song, _words in run.added}
    return not beyond(held, songs_of(run.old_order()))


def _untouched(run: Run, rows: Rows) -> bool:
    """Whether BeatNeat never changed the playlist: it sent no command, or every old entry still
    stands in its place and nothing is on its way any more."""

    if run.back:
        return False
    if not run.log.facts.get("touched"):
        return True
    return rows == run.old_rows and run.on_its_way(rows) is None


def _strange(run: Run, items: tuple[PlexPlaylistItem, ...]) -> str:
    """Why the change can't simply go on: what the playlist holds beside BeatNeat's steps."""

    rows, facts = rows_of(items), run.log.facts
    songs, old = songs_of(rows), run.old_rows
    ways = _ways(run)
    if songs in ([run.song(song) for _entry, song in old], songs_of(run.old_order())):
        return ""
    if facts.get("touched"):
        last, done, upto = facts.get("last") or ("", 0, 0)
        for way in ways:
            wanted = songs_of(way)
            if songs == wanted or (last != "moves" and songs == wanted[: len(songs)]):
                return ""
            if last == "moves" and _between(run, songs, way, done, upto):
                return ""
        if last == "empty" and _emptied(run, rows):
            return ""
    known = [song for _entry, song in run.old_order()]
    extra = beyond(songs, known)
    ours = run.too_much(songs, known)
    added = beyond(extra, ours)
    words = {item.rating_key: words_of(item) for item in items}
    said = [f"The playlist has {count(len(songs), 'song')} now."]
    if ours:
        said.append(
            f"Plex carried out one of BeatNeat's steps late, so {count(len(ours), 'song')} "
            f"{'is' if len(ours) == 1 else 'are'} there once more: "
            f"{names(words[song] for song in ours)}."
        )
    if added:
        who = "BeatNeat had not put {} there"
        if _maybe_late(run, added):
            who = "Somebody added {}, or one of BeatNeat's steps did it late"
        said.append(
            f"{who.format(count(len(added), 'song'))}: {names(words[song] for song in added)}."
        )
    if not extra:
        said.append("They don't stand as BeatNeat left them.")
    said.append(f"The new order would have {count(len(ways[-1]), 'song')}.")
    return " ".join(said)


def _maybe_late(run: Run, songs: Iterable[str]) -> bool:
    """Whether a page of BeatNeat's own that Plex never answered may have added these songs."""

    return not {song for page in run.open_pages() for song in page}.isdisjoint(songs)


def _ways(run: Run) -> list[list[tuple[int | None, str]]]:
    """The wanted order, and what is left of it without the songs that Plex may not take."""

    full = run.wanted()
    known = run.known[run.back]
    known_out = known.gone | known.refused
    out = known_out | known.tried
    return [full, *([row for row in full if row[1] not in some] for some in (out, known_out))]


def _open_step(run: Run, rows: Rows) -> Details | None:
    """What may still be on its way to Plex, and since when: what was announced last and the
    playlist doesn't show, and what an earlier start left open."""

    facts = run.log.facts
    late, sent = (
        cast("Details", row)
        if (row := facts.get(name)) and wait_until(row["since"]) is not None
        else None
        for name in ("late", "sent")
    )
    if sent is None or _shown(run, rows, sent):
        return late
    if late is None:
        return sent
    # Both may come. The newer one was sent later, so its time holds for both.
    return {**sent, "pages": late["pages"] + sent["pages"], "steps": late["steps"] + sent["steps"]}


def _shown(run: Run, rows: Rows, sent: Details) -> bool:
    """Whether the playlist shows what was sent last."""

    if len(sent["steps"]) == 1:
        ((entry, after, leaves),) = sent["steps"]
        entries = [row[0] for row in rows]
        if entry not in entries:
            return True  # it has left, or nothing is there any more that could be moved
        place = entries.index(entry)
        return not leaves and after == (entries[place - 1] if place else None)
    songs, (last, _done, upto) = songs_of(rows), run.log.facts.get("last") or ("", 0, 0)
    for way in _ways(run):
        if last == "fill" and len(songs) >= upto and songs[:upto] == songs_of(way)[:upto]:
            return True
        if last == "moves" and _between(run, songs, way, upto, upto):
            return True
    return False


def _emptied(run: Run, rows: Rows) -> bool:
    """Whether Plex emptied the playlist or a part of it, and BeatNeat knows of all other songs."""

    old, came = set(run.old_rows), {run.song(song) for song, _words in run.added}
    left = [row for row in rows if row in old or row[1] not in came]
    kept = set(left)
    return left == [row for row in run.old_rows if row in kept]


def _between(run: Run, songs: list[str], wanted: Wanted, done: int, upto: int) -> bool:
    """Whether the playlist stands as single steps left it: after the last checked one, or after
    one of those that were announced then."""

    base = tuple((entry, run.song(song)) for entry, song in run.base or run.old_rows)
    try:
        steps = single_steps(base, wanted, run.leaving())
    except PlaylistDiffers:
        return False
    return any(order == songs for order in steps.orders(base, done, upto))


def _again(run: Run) -> str:
    """What the choices do about songs that Plex has no more or did not take."""

    if run.back:
        return "Put back goes on without them."
    if run.copy_name is not None:
        return "Continue goes on without them."
    return "Continue goes on without them, and Put back tries them again."


def _may_appear(title: str) -> str:
    return f"BeatNeat's playlist {title} may still appear in Plex. You can delete it there."


def _unnumbered(client: PlexClient, title: str, since: Since | None) -> str:
    """What to say of a playlist that was announced, but whose number never came. "": it isn't in
    Plex and won't come any more."""

    may_come = wait_until(since) is not None
    if not _named(client, title):
        if not may_come:
            return ""
        refill.pause(_LAST_LOOK)
        if not _named(client, title):
            return _may_appear(title)
    return stays([title])[0]


def _named(client: PlexClient, title: str) -> bool:
    def name(value: str) -> str:
        return normalize("NFKC", value.strip()).casefold()

    return any(name(row.title) == name(title) for row in client.playlist_inventory())


def _not_in_plex(client: PlexClient, songs: Sequence[str]) -> list[str]:
    there: set[str] = set()
    for start in range(0, len(songs), 64):
        part = songs[start : start + 64]
        # Plex may answer "not found" for a whole request when it misses one of its songs.
        for some in (part, *((song,) for song in part)):
            try:
                there |= {row.rating_key for row in client.list_tracks_by_rating_keys(some)}
            except PlexNotFoundError:
                continue
            if len(some) == len(part):
                break
    return [song for song in songs if song not in there]


__all__ = ["PlexPlaylistWriter"]
