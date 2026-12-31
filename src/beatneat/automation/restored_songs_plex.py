"""A restored song gets its own stars, plays and playlist places back in Plex (0.9.10).

Plex drops a song whose file is gone, with its rating, its plays, its collections and its places
in playlists. The removal's journal keeps them. After an Undo the file is back at once, but Plex
lists it only when it has read the folder again, and then as a new song that nobody rated. That
can take seconds or, on a busy server, minutes. So every way to bring removed songs back ends here:

1. :meth:`RestoredSongs.note` writes down what the song held, before its file comes back, so a
   stop at any moment loses no star and no play (``rename_user_data_events``, the entries
   ``restored``);
2. :meth:`RestoredSongs.finish` asks Plex to read the folders, writes down the playlist places,
   opens one row in Activity and waits a moment. The answer says what Plex shows by then;
3. what still waits goes on in the background, in the program that writes (:class:`_Follower`),
   with growing pauses, and after a restart from the journals. Activity's row ends when Plex shows
   every song with its values, or says what is missing.

A song gets a value only where Plex shows none for it: a Plex that still knows the song keeps its
own, and what a listener set since stays. Any other synchronization of the song with Plex gives it
its waiting values too (``RenameUserDataOperations.apply_after_sync`` and the playlist carry).
"""

from __future__ import annotations

import logging
import os
import threading
import time
import weakref
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from itertools import batched
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Final
from uuid import uuid4

from beatneat.application.home_overview import plural
from beatneat.application.plex_activity import RESTORED_VALUES, restored_rows
from beatneat.automation.duplicate_user_data_operations import _rating_keys
from beatneat.automation.rename_user_data import (
    KEPT_KEY,
    OPEN_STATES,
    REMOVAL_KEY,
    RESTORED_KEY,
    history_guid,
    is_restored,
    restored_file,
    worth_carrying,
)
from beatneat.automation.returned_copies import WITHOUT_KEY, own_values
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.plex_playlist_carry_repository import (
    NewPlexPlaylistCarryEvent,
    PlexPlaylistCarry,
    PlexPlaylistCarryStore,
)
from beatneat.db.plex_repair_journal import JournalEntry, NewJournalEvent
from beatneat.db.repositories import RootRepository, normalize_path
from beatneat.db.workflow_activity_repository import (
    WorkflowActivityEvent,
    WorkflowActivityEventStore,
)
from beatneat.db.writer_lease import started_lease
from beatneat.domain.plex_user_data import PlexUserData
from beatneat.ui.messages_pages import (
    DUP_RESTORE_PLEX_CHANGED,
    DUP_RESTORE_PLEX_INCOMPLETE,
    DUP_RESTORE_PLEX_PATHS,
    DUP_RESTORE_PLEX_PLACE,
    DUP_RESTORE_PLEX_PLAYS,
    DUP_RESTORE_PLEX_RESCAN,
)

if TYPE_CHECKING:
    from sqlalchemy import Engine

    from beatneat.automation.service import AutomationService

_LOG = logging.getLogger(__name__)
ORIGIN: Final = "restored songs"
# Songs per question to Plex, and per step between two looks at the clock.
_CHUNK: Final = 50
# How long one look may ask Plex while somebody waits for the answer; the rest follows by itself.
_LONGEST_LOOK: Final = 60.0
# A song that Plex doesn't list after this long gets its values at its next synchronization.
LONGEST: Final = timedelta(days=2)
_NAMED: Final = 3


def _key(path: str | Path) -> str:
    return normalize_path(Path(str(path)))


class RestoredSongs:
    """Give restored songs back what Plex knew of them."""

    # How long an answer waits for Plex, and between two looks.
    patience_seconds: ClassVar[float] = 15.0
    look_seconds: ClassVar[float] = 1.5

    def __init__(self, service: AutomationService) -> None:
        self._service = service
        self._journal = service._rename_user_data()._journal()
        self._playlists = PlexPlaylistCarryStore(service.session_factory)
        self._activity = WorkflowActivityEventStore(service.session_factory)
        # Each run's playlist places: written down at once, so their list stays the same.
        self._places: dict[str, tuple[str, ...]] = {}

    # ---------------------------------------------------------------- one song

    def note(
        self, details: Mapping[str, Any], *, removal_id: str, run_id: str
    ) -> Callable[[bool], None]:
        """Write down what Plex knew of the song that comes back now. The answer closes the note:
        whether the song is back."""

        data = details.get("duplicate_user_data")
        held = data.get("plex") if isinstance(data, Mapping) else None
        path = str(details.get("path") or "")
        entry_id = uuid4().hex

        def event(kind: str, message: str, more: dict[str, Any]) -> None:
            self._journal.append(
                NewJournalEvent(
                    entry_id=entry_id,
                    event_type=kind,
                    run_id=run_id,
                    scope=path,
                    message=message,
                    details={"operation_kind": "library.recovery.restore", **more},
                )
            )

        try:
            if (
                not isinstance(held, Mapping)
                or not self._service._settings().plex_enabled
                or not worth_carrying(PlexUserData.from_document(held))
            ):
                return lambda _back: None
            held, left_out = own_values(self._service.session_factory, path, held)
            event(
                "STARTED",
                f"What Plex knew of {Path(path).name} before it was removed.",
                {
                    RESTORED_KEY: True,
                    REMOVAL_KEY: removal_id,
                    KEPT_KEY: details.get("duplicate_kept_path"),
                    "sources": [{"path": path, "plex": dict(held)}],
                    **({WITHOUT_KEY: left_out} if left_out else {}),
                },
            )
        except Exception:  # the file matters more than its stars
            _LOG.warning("What Plex knew of a restored song was not noted.", exc_info=True)
            return lambda _back: None

        def close(back: bool) -> None:
            with suppress(Exception):
                if back:
                    proof = restored_file(self._service.session_factory, path, removal_id)
                    event("MOVED", _BACK, {"successor_path": path, "restored_file": proof})
                elif not os.path.lexists(path):
                    event("ABANDONED", "The song did not come back.", {})
                # Else it broke off after the file was back: the next start decides.

        return close

    # ---------------------------------------------------------------- one run

    def finish(
        self,
        run_id: str,
        paths: Iterable[str | Path],
        *,
        origin: str,
        told: bool | None = None,
        patient: bool = True,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """The step after the files are back: ``plex_songs`` says what Plex shows of them now.
        ``told``: whether Plex read their folders already; None: tell it here (``plex_rescan``)."""

        songs = list({_key(path): Path(str(path)) for path in paths}.values())
        if not songs or not self._service._settings().plex_enabled:
            return {}
        answer: dict[str, Any] = {}
        if told is None:
            rescan = self._ask(songs, origin, is_cancelled)
            answer["plex_rescan"] = rescan
            told = rescan.get("status") == "requested"
        try:
            self._service._plex_playlists().bring_back(songs, run_id=run_id)
            if waits := {_key(path): Path(path) for path, _item in self._open(run_id)}:
                self._open_row(run_id, list(waits.values()))
            ambiguous: set[str] = set()
            missing = self._look(
                run_id,
                songs,
                ambiguous=ambiguous,
                until=time.monotonic() + (self.patience_seconds if patient and told else 0.0),
                is_cancelled=is_cancelled or (lambda: False),
            )
            answer["plex_songs"] = self._answer(run_id, songs, missing)
            if ambiguous and missing:
                answer["plex_songs"]["message"] += " " + DUP_RESTORE_PLEX_PATHS.text
            elif not missing and answer["plex_songs"]["status"] == "waiting":
                answer["plex_songs"]["message"] += " " + DUP_RESTORE_PLEX_RESCAN.text
            self._close_row(run_id)
        except Exception:  # the songs are back: only what Plex shows of them is not known
            _LOG.warning("Restored songs could not be followed in Plex.", exc_info=True)
            answer["plex_songs"] = {
                "run_id": run_id,
                "status": "unknown",
                "song_count": len(songs),
                "message": f"What Plex shows of {plural(len(songs), 'song')} is not known now.",
            }
        if self._open(run_id):
            self.wake(told=run_id if told else None)
        return answer

    def _ask(
        self, songs: Sequence[Path], origin: str, is_cancelled: Callable[[], bool] | None = None
    ) -> dict[str, Any]:
        return self._service._plex_folder_rescan().run(
            songs, kind="restored", origin=origin, is_cancelled=is_cancelled, wait=False
        )

    def _look(
        self,
        run_id: str,
        songs: Sequence[Path],
        *,
        until: float,
        is_cancelled: Callable[[], bool],
        ambiguous: set[str],
    ) -> list[Path] | None:
        """Give what can be given; the songs Plex does not list. None: it does not answer."""

        missing, longest = list(songs), max(until, time.monotonic() + _LONGEST_LOOK)
        while True:
            try:
                ambiguous.clear()
                missing = self._give(
                    run_id,
                    missing,
                    lambda: is_cancelled() or time.monotonic() >= longest,
                    ambiguous=ambiguous,
                )
            except Exception as exc:  # Plex is away, or its library or token changed
                _LOG.info("Plex could not be asked about restored songs: %s", exc)
                return None
            if not (missing or self._open(run_id)):
                return missing
            if time.monotonic() >= until or is_cancelled():
                return missing
            time.sleep(min(self.look_seconds, max(0.0, until - time.monotonic())))

    def _give(
        self,
        run_id: str,
        songs: Sequence[Path],
        is_over: Callable[[], bool],
        *,
        ambiguous: set[str] | None = None,
    ) -> list[Path]:
        """One look at Plex: what the songs of this run wait for goes to those it lists. The songs
        it does not list yet, or was not asked for before the look was over."""

        settings, client, mapper = self._service._configured_plex()
        waits = self._open(run_id)
        paths = [*(str(path) for path in songs), *(path for path, _item in waits)]
        wanted = {_key(path): path for path in paths}
        listed = _rating_keys(
            client,
            mapper,
            str(settings.plex_library_key or ""),
            list(wanted.values()),
            batch_size=_CHUNK,
            stopped=is_over,
            ambiguous=ambiguous,
        )
        ready = [item for path, item in waits if _key(path) in listed]
        groups: dict[str, list[JournalEntry]] = {}
        for item in ready:
            if isinstance(item, JournalEntry):
                groups.setdefault(listed[_key(item.scope)], []).append(item)
        if len(groups) > _CHUNK:
            # A history can straddle two requests. Keep its keys in the same carry.
            # These reads only group work. The carry rechecks the live values under lock.
            histories: dict[str, list[JournalEntry]] = {}
            for batch in batched(groups, _CHUNK):
                if is_over():
                    return list(songs)
                by_key = {
                    item.rating_key: history_guid(item) for item in client.read_user_data(batch)
                }
                for key in batch:
                    histories.setdefault(by_key.get(key) or key, []).extend(groups[key])
            groups = histories
        for some in batched(groups.values(), _CHUNK):
            if is_over():
                break
            self._service._rename_user_data()._carry(
                [entry for group in some for entry in group],
                listed,
                look_up=False,
                check_setting=False,
            )
        if places := [item.carry_id for item in ready if isinstance(item, PlexPlaylistCarry)]:
            self._service._plex_playlists().apply(
                carry_ids=places, rating_keys_by_path=listed, record_missing=False
            )
        return [path for path in songs if _key(path) not in listed]

    def _open(self, run_id: str) -> list[tuple[str, JournalEntry | PlexPlaylistCarry]]:
        """What the songs of this run still wait for, with each song's path."""

        found: list[tuple[str, JournalEntry | PlexPlaylistCarry]] = [
            (entry.scope, entry)
            for entry in self._journal.run_entries(run_id)
            if is_restored(entry) and entry.state in OPEN_STATES
        ]
        if self._service._settings().plex_playlist_carry:
            found += [
                (str(carry.successor_path), carry) for carry in self._returns(run_id) if carry.open
            ]
        return found

    def _returns(self, run_id: str) -> list[PlexPlaylistCarry]:
        """The playlist places that songs of this run take again."""

        if run_id not in self._places:
            self._places[run_id] = tuple(
                carry.carry_id
                for carry in self._playlists.captured(batch_id=run_id)
                if carry.restored
            )
        return list(self._playlists.carries(self._places[run_id]))

    def _answer(
        self, run_id: str, songs: Sequence[Path], missing: Sequence[Path] | None
    ) -> dict[str, Any]:
        """What Plex shows of the songs. ``missing`` None: it did not answer."""

        entries = [entry for entry in self._journal.run_entries(run_id) if is_restored(entry)]
        waiting = {_key(path) for path, _item in self._open(run_id)}
        with_values = {_key(entry.scope) for entry in entries} - waiting
        missing_places = self._missing_places(run_id)
        partly = _incomplete(entries) | missing_places
        absent = {_key(path) for path in (songs if missing is None else missing)}
        counts = {
            "song_count": len(songs),
            "waiting_count": len(absent | waiting),
            "follows_count": len(waiting),
            "with_values_count": len(with_values - partly),
            "not_all_count": len(partly),
        }
        return {
            "run_id": run_id,
            "status": "waiting" if absent | waiting else "incomplete" if partly else "shown",
            "plex_answers": missing is not None,
            **counts,
            "message": _with_reason(_words(**counts), entries, missing_places),
        }

    # ---------------------------------------------------------------- Activity's row

    def _missing_places(self, run_id: str) -> set[str]:
        return {
            _key(str(place.successor_path))
            for place in self._returns(run_id)
            if place.state == "ABANDONED"
            or (place.state == "CARRIED" and place.outcome.get("verified") is not True)
        }

    def _open_row(self, run_id: str, songs: Sequence[Path]) -> None:
        count = len(songs)
        self._activity.append(
            operation_kind="plex_sync",
            event_type="STARTED",
            source_path=_scope(songs),
            message=f"{RESTORED_VALUES} started: {plural(count, 'song')} "
            f"{'waits' if count == 1 else 'wait'} until Plex shows {'it' if count == 1 else 'them'}"
            " again.",
            operation_id=run_id,
        )

    def _rows(self) -> dict[str, WorkflowActivityEvent]:
        pending = self._activity.unfinished("plex_sync")
        restores = restored_rows(self._service.session_factory, pending)
        return {event.operation_id: event for event in pending if event.operation_id in restores}

    def _close_row(self, run_id: str) -> None:
        """End the row of a run that waits for nothing any more, or has waited too long."""

        with _ROW_LOCK:
            if row := self._rows().get(run_id):
                self._end_row(row)

    def _end_row(self, row: WorkflowActivityEvent) -> None:
        run_id = row.operation_id
        waits = self._open(run_id)
        too_long = datetime.now(UTC) - _aware(row.occurred_at) > LONGEST
        if waits and self._service._settings().plex_enabled and not too_long:
            return
        entries = [entry for entry in self._journal.run_entries(run_id) if is_restored(entry)]
        songs = {
            _key(path): path
            for path in (
                *(entry.scope for entry in entries),
                *(str(each.successor_path) for each in self._returns(run_id)),
            )
        }
        waiting = {_key(path) for path, _item in waits}
        missing_places = self._missing_places(run_id)
        partly = _incomplete(entries) | missing_places
        gone = {
            _key(entry.scope)
            for entry in entries
            if entry.state == "NOT_NEEDED"
            and entry.outcome.get("reason") in {"gone", "moved_again"}
        }
        here = len(songs.keys() - gone)
        with_values = {_key(entry.scope) for entry in entries} - waiting - partly - gone
        message = (
            f"{_still(len(waiting))} The stars, plays and playlist places stay recorded and follow "
            "when the songs next go to Plex."
            if waiting
            else "The restored songs left their folders again before Plex showed them."
            if not here
            else _words(
                song_count=here,
                waiting_count=0,
                follows_count=0,
                with_values_count=len(with_values),
                not_all_count=len(partly),
            )
        )
        self._activity.append(
            operation_kind="plex_sync",
            event_type="FAILED" if waiting or partly else "COMPLETED",
            source_path=row.source_path,
            message=_with_reason(message, entries, missing_places),
            operation_id=run_id,
        )

    # ---------------------------------------------------------------- in the background

    def start(self) -> RestoredSongs:
        """This program now holds writing: go on with what an earlier one left."""

        self.wake(first=True)
        return self

    def stop(self, *, timeout: float = 5.0) -> bool:
        with _FOLLOWERS_LOCK:
            follower = _FOLLOWERS.pop(self._engine(), None)
        return follower is None or follower.close(timeout)

    def _engine(self) -> Engine:
        engine: Engine = self._service.session_factory.kw["bind"]
        return engine

    def wake(self, *, told: str | None = None, first: bool = False) -> None:
        """Follow the waiting songs, in a program that keeps writing. A single command leaves them
        in the journals, for the program that writes next."""

        engine = self._engine()
        if started_lease(engine) is None:
            return
        with _FOLLOWERS_LOCK:
            follower = _FOLLOWERS.get(engine)
            if follower is None or follower.over:
                follower = _FOLLOWERS[engine] = _Follower(self, first=first)
                follower.start()
            if told is not None:
                follower.asked[told] = time.monotonic()
            follower.again()

    def settle_unfinished(self) -> None:
        """At a start: a restore that broke off after a song was back, and before its end."""

        self._settle_songs()
        rows = self._rows()
        for run_id, songs in self._runs().items():
            if run_id in rows or not songs or not self._service._settings().plex_enabled:
                continue
            self._service._plex_playlists().bring_back(songs, run_id=run_id)
            with suppress(ValueError):  # its row ended: the songs waited too long
                self._open_row(run_id, songs)

    def _runs(self) -> dict[str, list[Path]]:
        """The runs whose songs still wait, and did not wait too long; with the songs."""

        now = datetime.now(UTC)
        found: dict[str, dict[str, Path]] = {}
        for entry in self._journal.restored_heads(OPEN_STATES):
            if now - _aware(entry.started_at) <= LONGEST:
                found.setdefault(entry.run_id, {})[_key(entry.scope)] = Path(entry.scope)
        for carry in self._playlists.open_carries():
            path = carry.successor_path
            young = now - _aware(carry.captured_at) <= LONGEST
            if carry.restored and carry.batch_id and path is not None and young:
                found.setdefault(carry.batch_id, {})[_key(path)] = Path(path)
        return {run_id: list(songs.values()) for run_id, songs in found.items()}

    def _settle_songs(self) -> None:

        started = self._journal.restored_heads(("STARTED",))
        removals = {str(entry.started.get(REMOVAL_KEY)): entry for entry in started}
        if not removals:
            return
        still_away = DuplicateRecoveryEventStore(
            self._service.session_factory
        ).restorable_library_removals(list(removals), include_duplicates=True)
        for removal, entry in removals.items():
            if removal not in still_away and Path(entry.scope).is_file():
                self._journal.append(
                    NewJournalEvent(
                        entry_id=entry.entry_id,
                        event_type="MOVED",
                        run_id=entry.run_id,
                        scope=entry.scope,
                        message=_BACK,
                        details={
                            "successor_path": entry.scope,
                            "restored_file": restored_file(
                                self._service.session_factory, entry.scope, removal
                            ),
                        },
                    )
                )

    def work(self, follower: _Follower) -> bool:
        """One look at everything that waits; whether something still does."""

        self._places.clear()  # a run may have written its places down since the last look
        in_use = self._service._settings().plex_enabled
        goes_on = False
        for run_id, songs in {**dict.fromkeys(self._rows(), ()), **self._runs()}.items():
            if follower.ended.is_set():
                return True
            if songs and in_use:
                self._leave_gone(self._open(run_id), follower)
                try:
                    missing = self._give(run_id, songs, follower.ended.is_set)
                except Exception as exc:  # Plex does not answer: later again
                    _LOG.info("Restored songs wait for Plex: %s", exc)
                    missing = []
                if missing and follower.may_ask(run_id):
                    self._ask(missing, ORIGIN)
                goes_on = bool(self._open(run_id)) or goes_on
            self._close_row(run_id)
        return goes_on

    def _leave_gone(
        self,
        waits: Sequence[tuple[str, JournalEntry | PlexPlaylistCarry]],
        follower: _Follower,
    ) -> None:
        """A song that is not in its folder at two looks, while its drive answers, waits for
        nothing: it was removed again, or somebody moved it."""

        with self._service.session_factory() as session:
            roots = [root.path for root in RootRepository(session).list_roots()]
        for path, item in waits:
            place = Path(path)
            if place.is_file() or not any(
                place.is_relative_to(root) and root.is_dir() for root in roots
            ):
                follower.gone.discard(_key(path))
                continue
            if _key(path) not in follower.gone:
                follower.gone.add(_key(path))
                continue
            if isinstance(item, JournalEntry):
                self._journal.append(
                    NewJournalEvent(
                        entry_id=item.entry_id,
                        event_type="NOT_NEEDED",
                        run_id=item.run_id,
                        scope=item.scope,
                        message=_GONE,
                        details={"successor_path": item.scope, "reason": "gone"},
                    )
                )
            elif not item.outcome.get("place"):
                # A missing file does not settle an interrupted playlist change.
                self._playlists.append(
                    NewPlexPlaylistCarryEvent(
                        carry_id=item.carry_id, event_type="ABANDONED", message=_GONE
                    )
                )


_BACK: Final = "The song is back; its Plex rating and plays follow once Plex shows it again."
_GONE: Final = "The song is no longer in its folder; nothing is given back."


def _incomplete(entries: Sequence[JournalEntry]) -> set[str]:
    return {
        _key(entry.scope)
        for entry in entries
        if entry.state == "PARTIAL" or entry.outcome.get("reason") == "restore_changed"
    }


def _with_reason(message: str, entries: Sequence[JournalEntry], missing_places: set[str]) -> str:
    if missing_places:
        message = f"{message} {DUP_RESTORE_PLEX_PLACE.text}"
    if any(entry.outcome.get("reason") == "restore_changed" for entry in entries):
        message += f" {DUP_RESTORE_PLEX_CHANGED.text}"
    if any(entry.outcome.get("verification", {}).get("plays_capped") for entry in entries):
        message += f" {DUP_RESTORE_PLEX_PLAYS.text}"
    return message


def _still(count: int) -> str:
    return f"{plural(count, 'song')} still {'waits' if count == 1 else 'wait'} for Plex."


def _words(
    *,
    song_count: int,
    waiting_count: int,
    follows_count: int,
    with_values_count: int,
    not_all_count: int,
) -> str:
    """What the answer and Activity's row say of the songs."""

    if waiting_count:
        what = _still(waiting_count)
        return (
            f"{what} The stars, plays and playlist places follow by themselves; Activity says when."
            if follows_count
            else what
        )
    if not_all_count:
        return DUP_RESTORE_PLEX_INCOMPLETE.text.format(songs=plural(not_all_count, "song"))
    shown = (
        "Plex shows the song again"
        if song_count == 1
        else f"Plex shows the {song_count:,} songs again"
    )
    if not with_values_count:
        return f"{shown}."
    return f"{shown} with {'its' if song_count == 1 else 'their'} stars and plays."


def _scope(songs: Sequence[Path]) -> str:
    names = ", ".join(path.name for path in songs[:_NAMED])
    more = f" and {len(songs) - _NAMED:,} more" if len(songs) > _NAMED else ""
    return f"Restored: {names}{more}"


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


# One per database, in the program that writes.
_FOLLOWERS: weakref.WeakKeyDictionary[Engine, _Follower] = weakref.WeakKeyDictionary()
_FOLLOWERS_LOCK = threading.Lock()
# An answer and the follower can both find a run's last song served.
_ROW_LOCK = threading.Lock()


class _Follower(threading.Thread):
    """Looks after the restored songs that wait for Plex. It ends when none does, and with its
    program's writer lease."""

    # Between two looks; the last one stays.
    pauses: ClassVar[tuple[float, ...]] = (5, 5, 10, 20, 30, 60, 60, 120, 300, 600, 900)
    # Plex is asked to read the folders again after this long.
    ask_again_seconds: ClassVar[float] = 6 * 3600.0

    def __init__(self, songs: RestoredSongs, *, first: bool) -> None:
        super().__init__(name="restored-songs-plex", daemon=True)
        self._songs = songs
        self._engine = songs._engine()
        self._first = first
        self._woken = threading.Event()
        self.ended = threading.Event()
        self.over = False
        self.asked: dict[str, float] = {}
        self.gone: set[str] = set()

    def again(self) -> None:
        self._woken.set()

    def may_ask(self, run_id: str) -> bool:
        """Whether Plex may be told now to read this run's folders (at a start, or long after)."""

        now, last = time.monotonic(), self.asked.get(run_id)
        if last is not None and now - last < self.ask_again_seconds:
            return False
        self.asked[run_id] = now
        return True

    def close(self, timeout: float) -> bool:
        self.ended.set()
        self._woken.set()
        if self is threading.current_thread():
            return True
        self.join(timeout)
        return not self.is_alive()

    def run(self) -> None:
        looks = 0
        while not self.ended.is_set() and (lease := started_lease(self._engine)) is not None:
            if self._woken.is_set():
                self._woken.clear()
                looks = 0
            waits = True
            try:
                # Not while another program writes, or this one still settles its start.
                if lease.writes_admitted():
                    if self._first:
                        self._songs.settle_unfinished()
                        self._first = False
                    waits = self._songs.work(self)
            except Exception:  # the database is busy: later again
                _LOG.warning("Restored songs could not be looked after.", exc_info=True)
            with _FOLLOWERS_LOCK:
                if not waits and not self._woken.is_set():
                    self.over = True
                    return
            self._woken.wait(self.pauses[min(looks, len(self.pauses) - 1)])
            looks += 1
        with _FOLLOWERS_LOCK:
            self.over = True


__all__ = ["LONGEST", "RestoredSongs"]
