"""0.8.64: Plex plays and ratings for the Genre explorer, the Library's Plex filter and a
track's details: a whole-library read, its matching and freshness.

**The read** (:func:`read_plex_plays`, read-only for Plex) pages through the configured music
library (``PlexClient.iter_track_plays``: each track's rating key, the token's account's play
count, last played time and rating, and its files), then the server's play history
(``iter_play_history``: every account's plays, newest first; after the first read only the plays
of the last :data:`HISTORY_RECHECK` and the newer ones, or from the newest stored play after a
longer gap) and the server's accounts (``list_accounts``). A history listing that changed while
it was read (a page repeating part of an earlier one) is read again, up to
:data:`HISTORY_ATTEMPTS` times; it is never taken as complete.

**A read only adds plays (0.8.64, review T1011d).** Plex's paged history can't prove a play is
gone, so a play deleted in Plex stays counted until the owner chooses Read all plays again
(``again``): it lists every play of the history, then lists them all once more, and replaces
the stored plays only when both lists were complete and named the same plays; otherwise it
keeps the plays already read and says so (``kept``). Review T1011e: a list is complete when
every page names its ``totalSize`` and shows its rows (``PlexListingUnprovenError`` otherwise:
:data:`KEPT_UNPROVEN`) and every entry has its history id (an entry with its id but without
its item, account or time is listed, so its stored play stays, but neither stored nor counted;
naming the token's account still needs every field, since such an entry could be the play
that contradicts it). Unless the server says the token is its admin's, the replacement drops
only plays of accounts the lists named. A play both lists name takes the facts they gave it.
A refused second list keeps the plays with its own reason (:data:`KEPT_REFUSED_AGAIN`; review
T1011g), and a list that kept changing on every attempt as :data:`KEPT_BUSY`, not as a failure.
Each Plex file is mapped to this computer through the same mapping as Plex sync
(``PlexPathMapper``) and kept as a Library path key; nothing is written to Plex. Pages are read
one at a time, with a short pause between them, and the read stops between pages when asked.
Everything goes into the plays cache (``db/plex_plays``) and is published at the end in one
transaction; a stopped or failed read publishes nothing. Only a refusal of the history (HTTP
401 or 403) publishes a read without it; any other failure of the history fails the read, so the
next one starts again from the last complete history.

**Matching** (:func:`plays_by_path`): a Plex item counts for the Library track whose normalised
path is its file's, whatever the file's size or modification time (Plex keeps an item, and its
plays, when BeatNeat rewrites tags). One rule (``db/plex_plays.play_units``) serves the
figures, the Library's Played filter and a track's details: an item with several parts counts
once, for its first file in the mapping; several items at one path add up there; a play of an
item Plex no longer lists counts for the path its item had when the play was stored.

**Whose plays.** The listing's play counts are the token's account's; the history holds every
account's plays, but only since Plex began keeping history. The token's account is found from
the server's admin check (``token_is_admin``: True only when the server answers it and
reports it is signed in to Plex; any other answer says nothing) or else from a complete
history's plays (``db/plex_plays``: the account whose latest plays fall on the listing's last
played times, for enough tracks and with no rival); a history with an entry that could not be
read names no account. So the token's account's plays of a track are the larger of its play
count and its history count, and every other account's are its history count. Everyone
(the default) adds them up; one account is that account's alone. When neither says, the
account stays unknown: the play counts stay this connection's, and as they may be any
account's plays, Everyone counts the larger of a track's play count and its history count
(never a play twice); one account's plays are its history alone. Plays by the year played
come from the history only; the token's account's plays from before it have no date.

**Freshness** (:class:`PlexPlaysKeeper`, one per library folder in a process): the desktop (after
start-up settles) and the automation server check every hour whether the last read is older than
a day and read again when it is; Read plays from Plex now reads at once, and Read all plays
again reads the whole history twice (see above). Only one process reads
at a time: a claim in the cache file, renewed after every page, expires when its holder stops.

**Read all plays again on its own (0.8.64).** The
``plex_plays_read_all_again`` setting: only when the owner chooses it, every week or every month
(the default). The same hourly check runs it in the nightly window (:data:`NIGHT_STARTS` to
:data:`NIGHT_ENDS`, local time, while nobody plays music, so the two lists agree), only in the
program that holds the writer lease, under the same two-list rule as the button. A week or a
month counts by calendar date from the night it last replaced the plays (a month from the 31st
ends on the next month's last day); a night the computer missed runs on the next one. It tries
once a night (``tried_on`` in the cache): one that could not run (Plex unreachable, the history
not shared, stopped) tries again the next night, never in a loop; another read running then
leaves the night untried for the next check. Every Read all plays again, chosen or automatic,
records when it ended and its result (:meth:`PlexPlaysStore.record_read_all_again`); the status
reports it beside the schedule and the next night. Stopping it is a read's stop: between pages,
publishing nothing.

**Review T1011f.**

* A Read all plays again that can never finish on this server (:func:`read_all_again_cannot_finish`:
  Plex's answer didn't show its whole history, an entry without its id, or a refused history)
  waits for the next week or month of the setting, counted from when it ended, not the next
  night; one that met a busy server or failed tries again the next night.
* Cancel (:meth:`PlexPlaysKeeper.cancel_read_all_again`) stops a running Read all plays again
  between pages through the keeper's stop: nothing is published, the plays already read stay,
  and it ends ``cancelled`` (:data:`READ_ALL_AGAIN_CANCELLED`).
* Every read ends with an outcome: a claim the cache can't take is a failed read
  (:data:`CACHE_UNREADABLE`), and the worker records one even when the read fails
  unexpectedly.
* A cache that can't be read (``db/plex_plays.PlexPlaysUnreadable``) is neither a first read
  nor an empty one: the status says so (``cache_unreadable``, no ``due``), and the hourly check
  still tries the daily read, whose failure is recorded (once a check, never a full re-read).
* The daily read records whether every page of the history named its total
  (``history_total_named``, Plex's ``totalSize``, which Read all plays again needs).

**Review T1011g.**

* Why a Read all plays again kept the plays is kept as a code (:data:`KEPT_REASONS`, the
  result's and the record's ``reason``), and only the code decides whether it can't finish on
  this server (:data:`CANNOT_FINISH_REASONS`: no ``totalSize``, an entry without its id, a
  refused history). A second list refused after the first was shared
  (:data:`KEPT_REFUSED_AGAIN`) and a page that didn't hold the rows it named
  (:data:`KEPT_PAGE_MISMATCH`) try again the next night.
* A damaged cache (``db/plex_plays.cache_damaged``) is set aside, never deleted
  (``PlexPlaysStore.set_aside``): the read ends failed with :data:`CACHE_SET_ASIDE` and the next
  read builds a new cache; until a read is published again the status gives
  ``cache_set_aside``. A lock or a busy file stays :data:`CACHE_UNREADABLE`, and that failed
  attempt clears once a status read finds the cache readable again.
"""

from __future__ import annotations

import calendar
import hashlib
import os
import sqlite3
import threading
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, tzinfo
from datetime import time as clock_time
from pathlib import Path
from typing import Any, Final, Protocol
from uuid import uuid4

from beatneat.application.plays_location import ready_to_create
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.plex_plays import (
    OWNER_ACCOUNT,
    PlexFullReadPaused,
    PlexHistoryEntry,
    PlexPlaysItem,
    PlexPlaysRead,
    PlexPlaysSnapshot,
    PlexPlaysStore,
    PlexPlaysUnreadable,
    PlexPlayUnit,
    PlexReadAllAgain,
    PlexTrackFacts,
    cache_damaged,
    play_units,
)

EVERYONE: Final = ""
FRESH_FOR: Final = timedelta(hours=24)
CHECK_EVERY_SECONDS: Final = 3600.0
START_DELAY_SECONDS: Final = 120.0
CLAIM_SECONDS: Final = 1800.0
PAGE_PAUSE_SECONDS: Final = 0.2
# Pages written to the plays cache (and the claim renewed) together: a write is one commit.
PAGES_PER_WRITE: Final = 10
# A later read lists the history's plays of this window again (and the newer ones), so a play
# Plex adds late with an earlier time is still found; a read never drops a stored play.
HISTORY_RECHECK: Final = timedelta(days=30)
# How many times a history listing that changed while it was read is read (then the read fails).
HISTORY_ATTEMPTS: Final = 3
# 0.8.64: how often Read all plays again runs on its own
# (``plex_plays_read_all_again``), and the nightly window it runs in (local time).
READ_ALL_AGAIN_SCHEDULES: Final = ("manual", "weekly", "monthly")
DEFAULT_READ_ALL_AGAIN: Final = "monthly"
NIGHT_STARTS: Final = clock_time(2, 0)
NIGHT_ENDS: Final = clock_time(6, 30)
# What a Read all plays again's end is recorded as (a ``read`` replaced the plays).
_AGAIN_RESULTS: Final = {
    "read": "replaced",
    "kept": "kept",
    "failed": "failed",
    "stopped": "stopped",
    # 0.8.64 (review T1011f): the owner's Cancel.
    "cancelled": "cancelled",
}

type Progress = Callable[[int, int | None, str], None]


class PlaysClient(Protocol):
    """What the read asks of a Plex client (``PlexClient``)."""

    def status(self) -> Any: ...

    def iter_track_plays(
        self, library_key: str, *, is_cancelled: Callable[[], bool] | None = None
    ) -> Iterable[tuple[Any, ...]]: ...

    def iter_play_history(
        self,
        library_key: str,
        *,
        after: int | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        incomplete: Callable[[], None] | None = None,
        listed_only: Callable[[str], None] | None = None,
        require_total: bool = False,
        total_named: Callable[[bool], None] | None = None,
    ) -> Iterable[tuple[Any, ...]]: ...

    def token_is_admin(self) -> bool | None: ...

    def list_accounts(self) -> tuple[Any, ...]: ...


class PathMapper(Protocol):
    def to_windows(self, plex_path: str) -> Any: ...


@dataclass(frozen=True, slots=True)
class PlexPlaysSetup:
    """What one read needs: the Plex configuration's digest, the music library's key, a client
    for the configured server and token, and the mapping to this computer's folders."""

    configuration: str
    library_key: str
    client: PlaysClient
    mapper: PathMapper


def path_key_of(mapper: PathMapper, plex_path: str) -> str | None:
    """A Plex file as a Library path key (the mapped path, normalised and NFC), None when it is
    outside the mapping."""

    local = mapper.to_windows(plex_path)
    if local is None:
        return None
    return library_key_of(normalize_path(Path(str(local))))


def library_key_of(normalized_path: str) -> str:
    """A Library track's ``normalized_path`` as the plays cache keys it (NFC)."""

    return unicodedata.normalize("NFC", normalized_path)


# ---- the read ----------------------------------------------------------------------------------
def read_plex_plays(
    setup: PlexPlaysSetup,
    store: PlexPlaysStore,
    *,
    owner: str,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Progress | None = None,
    pause: float = PAGE_PAUSE_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.time,
    again: bool = False,
    automatic: bool = False,
    cancelled: Callable[[], bool] | None = None,
    paused: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Read every track's plays, the new history and the accounts, then publish them (see
    the module). ``owner`` names this reader in the claim. The result's ``status``: ``read``,
    ``stopped``, ``busy`` (another process reads now), ``failed`` (with ``message``) or, for
    Read all plays again (``again``), ``kept`` (with ``message``: the two lists of the history
    were not both complete and alike, so nothing changed). ``clock``: now, in Unix seconds
    (the window of the history listed again). A Read all plays again's end is recorded in the
    cache (0.8.64; ``automatic``: the schedule's own), unless another process was reading.
    ``cancelled`` (0.8.64, review T1011f): whether a stop is the owner's Cancel; the read then
    ends ``cancelled`` (with :data:`READ_ALL_AGAIN_CANCELLED`) instead of ``stopped``."""

    result = _read_plays(
        setup,
        store,
        owner=owner,
        is_cancelled=is_cancelled,
        progress=progress,
        pause=pause,
        sleep=sleep,
        clock=clock,
        again=again,
    )
    if result.get("status") in {"stopped", "paused"}:
        if cancelled is not None and cancelled():
            result = {**result, "status": "cancelled", "message": READ_ALL_AGAIN_CANCELLED}
        elif result.get("status") == "paused" or (paused is not None and paused()):
            result = {**result, "status": "paused", "message": READ_ALL_AGAIN_PAUSED}
    outcome = _AGAIN_RESULTS.get(str(result.get("status")))
    if again and outcome is not None:
        with suppress(Exception):  # the read's own result stands; the record says less
            store.record_read_all_again(
                setup.configuration,
                result=outcome,
                message=str(result.get("message") or ""),
                dropped=int(result.get("dropped_plays") or 0),
                automatic=automatic,
                reason=str(result.get("reason") or ""),
            )
    return result


def _read_plays(
    setup: PlexPlaysSetup,
    store: PlexPlaysStore,
    *,
    owner: str,
    is_cancelled: Callable[[], bool] | None,
    progress: Progress | None,
    pause: float,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
    again: bool,
) -> dict[str, Any]:
    def stopped() -> bool:
        return is_cancelled is not None and is_cancelled()

    read: PlexPlaysRead | None = None
    claimed = False
    try:
        # 0.8.64 (review T1011f): a claim the cache can't take (a damaged file, a lock that
        # outlasts the timeout) is a failed read with its reason, not a worker that dies.
        if not store.claim(owner, CLAIM_SECONDS):
            return {
                "status": "busy",
                "message": "Another BeatNeat process is reading Plex now.",
            }
        claimed = True
        if again:
            record = store.read_all_again(setup.configuration)
            if record is not None and record.paused:
                return {"status": "paused"}
        status = setup.client.status()
        server = str(getattr(status, "machine_identifier", "") or "")
        if not getattr(status, "authenticated", False) or not server or server == "unknown":
            raise ValueError("Verify the configured Plex server and its token first.")
        read = store.open_read(setup.configuration, server, setup.library_key)
        # Whose the listing is: account 1 only on the server's word (its admin check answers
        # and its root reports it is signed in to Plex); anything else says nothing (review
        # T1011d). Plays after the listing was read do not decide it.
        token_admin = (
            getattr(status, "signed_in", None) is True and setup.client.token_is_admin() is True
        )
        listed_at = int(clock())
        tracks = outside = pages = 0
        items: list[PlexPlaysItem] = []
        for page in setup.client.iter_track_plays(setup.library_key, is_cancelled=stopped):
            pages += 1
            for track in page:
                mapped = False
                for part, plex_path in enumerate(track.file_paths):
                    key = path_key_of(setup.mapper, plex_path)
                    if key is None:
                        continue
                    mapped = True
                    items.append(
                        PlexPlaysItem(
                            str(track.rating_key),
                            part,
                            key,
                            int(track.view_count),
                            track.last_viewed_at,
                            getattr(track, "user_rating", None),
                        )
                    )
                tracks += 1
                outside += 0 if mapped else 1
            if pages % PAGES_PER_WRITE == 0:
                _write_items(store, read, items, owner)
            if progress is not None:
                progress(tracks, None, "tracks")
            if stopped():
                break
            sleep(pause)
        if stopped():
            store.discard(read)
            return {"status": "stopped", "tracks": tracks}
        _write_items(store, read, items, owner)
        history = _read_history(
            setup,
            store,
            read,
            owner=owner,
            stopped=stopped,
            progress=progress,
            pause=pause,
            sleep=sleep,
            now=clock(),
            again=again,
        )
        if stopped():
            store.discard(read)
            return {"status": "stopped", "tracks": tracks}
        if again and not history.verified:
            # Read all plays again replaces the stored plays only from two lists alike.
            store.discard(read)
            reason = history.kept or "changed"
            return {
                "status": "kept",
                "tracks": tracks,
                "reason": reason,
                "message": KEPT_REASONS[reason],
            }
        published = store.publish(
            read,
            tracks=tracks,
            outside=outside,
            accounts=history.accounts,
            history_read=history.read,
            history_note=history.note,
            complete=history.complete,
            token_admin=token_admin,
            listed_at=listed_at,
            rebuild=again,
            history_total_named=history.total_named,
        )
        return {
            "status": "read",
            "again": again,
            "tracks": tracks,
            "outside_mapping": outside,
            "history_read": history.read,
            "history_note": history.note,
            "history_complete": history.complete,
            "history_total_named": published.history_total_named,
            "new_plays": history.added,
            "dropped_plays": published.dropped,
            "accounts": len(history.accounts),
            "token_account_found": published.token_account_found,
            "read_at": published.published_at,
        }
    except Exception as error:
        if read is not None:
            with suppress(Exception):  # the next read removes staged rows anyway
                store.discard(read)
        if isinstance(error, PlexFullReadPaused):
            return {"status": "paused"}
        if isinstance(error, sqlite3.Error):
            # Review T1011g: a damaged cache is set aside (never deleted) for the next read to
            # build a new one; a lock, a busy file or a file that can't be moved stays.
            parked = store.set_aside() if cache_damaged(error) else None
            if parked is not None:
                claimed = False  # the claim went aside with the damaged file
                return {"status": "failed", "message": CACHE_SET_ASIDE, "set_aside": parked.name}
            return {"status": "failed", "message": CACHE_UNREADABLE}
        return {"status": "failed", "message": _plain(error)}
    finally:
        if claimed:
            with suppress(Exception):  # an unreleased claim expires on its own
                store.release(owner)


def _plain(error: BaseException) -> str:
    """An error in words, on one line (at most 300 characters)."""

    return " ".join(str(error).split())[:300] or type(error).__name__


# Why Read all plays again kept the plays already read (``kept``).
KEPT_REFUSED: Final = (
    "Read all plays again kept the plays already read: Plex did not share its play history."
)
KEPT_UNREADABLE: Final = (
    "Read all plays again kept the plays already read: a play in Plex's history could not be read."
)
KEPT_CHANGED: Final = (
    "Read all plays again kept the plays already read: Plex listed different plays on two "
    "reads in a row (a play may have ended meanwhile). Try again when nothing is playing."
)
# 0.8.64 (review T1011e): a list that did not show it was whole, and a list that kept changing
# while it was read. Review T1011g: no total (:data:`KEPT_UNPROVEN`, on every read) apart from a
# page without the rows it named (:data:`KEPT_PAGE_MISMATCH`, which may pass), and a second list
# refused after the first was shared (:data:`KEPT_REFUSED_AGAIN`).
KEPT_UNPROVEN: Final = (
    "Read all plays again kept the plays already read: Plex didn't say how many plays its "
    "history holds, so it can't show it listed them all."
)
KEPT_PAGE_MISMATCH: Final = (
    "Read all plays again kept the plays already read: a page of Plex's play history didn't "
    "hold the plays it named (Plex may have been busy)."
)
KEPT_REFUSED_AGAIN: Final = (
    "Read all plays again kept the plays already read: Plex shared its play history, then "
    "refused the second read of it (its sign-in may have changed, or Plex restarted)."
)
KEPT_BUSY: Final = (
    "Read all plays again kept the plays already read: Plex kept changing while it was read "
    "(someone may be playing music). Try again when nothing is playing."
)
# Review T1011g: why a Read all plays again kept the plays, by the code its result and its
# record keep (``reason``); the schedule reads the code, never the words.
KEPT_REASONS: Final[Mapping[str, str]] = {
    "refused": KEPT_REFUSED,
    "refused_again": KEPT_REFUSED_AGAIN,
    "unreadable_entry": KEPT_UNREADABLE,
    "changed": KEPT_CHANGED,
    "no_total": KEPT_UNPROVEN,
    "page_mismatch": KEPT_PAGE_MISMATCH,
    "busy": KEPT_BUSY,
}
CACHE_UNREADABLE: Final = "The Plex plays cache couldn't be read."
# Review T1011g: a damaged cache, set aside for the next read to build a new one.
CACHE_SET_ASIDE: Final = (
    "The Plex plays cache was damaged, so it was set aside. Plex's plays will be read again at "
    "the next read."
)
READ_ALL_AGAIN_CANCELLED: Final = "Read all plays again was cancelled. The plays already read stay."
READ_ALL_AGAIN_PAUSED: Final = (
    "Read all plays again is paused. Continue starts the read from the beginning."
)


@dataclass(frozen=True, slots=True)
class _History:
    """What a read found of the history: whether it was read (``read``; else ``note`` says
    why), the new plays, the accounts and whether every entry could be read (``complete``;
    else the plays name no account). For Read all plays again: whether a second full list
    named the same plays (``verified``; else ``kept`` says why nothing changes, as a code of
    :data:`KEPT_REASONS`). Whether every page named its total (``total_named``; review
    T1011f)."""

    read: bool
    note: str
    added: int
    accounts: dict[int, str]
    complete: bool = True
    verified: bool = False
    kept: str = ""
    # 0.8.64 (review T1011f): whether every page listed named its total (None: not read).
    total_named: bool | None = None


class _Listed:
    """The plays one full list of the history named, without keeping them: how many, and
    the sum of a 128-bit hash of each play's id (two lists alike agree on both)."""

    __slots__ = ("count", "total")

    def __init__(self) -> None:
        self.count = 0
        self.total = 0

    def add(self, history_id: str) -> None:
        digest = hashlib.blake2b(history_id.encode("utf-8"), digest_size=16).digest()
        self.count += 1
        self.total = (self.total + int.from_bytes(digest, "big")) % (1 << 128)

    def same(self, other: _Listed) -> bool:
        return self.count == other.count and self.total == other.total


def _read_history(
    setup: PlexPlaysSetup,
    store: PlexPlaysStore,
    read: PlexPlaysRead,
    *,
    owner: str,
    stopped: Callable[[], bool],
    progress: Progress | None,
    pause: float,
    sleep: Callable[[float], None],
    now: float,
    again: bool = False,
) -> _History:
    """The new plays of the history and the accounts. After the first read the history is
    listed from the start of :data:`HISTORY_RECHECK` (or from the newest stored play after a
    longer gap); a read only adds plays. Read all plays again (``again``) lists every play,
    then lists them all once more and is ``verified`` only when both lists were complete and
    named the same plays. Only a refusal (HTTP 401 or 403: a token that is not the owner's)
    leaves the play counts alone, without the history, the plays this read staged removed. A
    listing that changed while it was read is read again (its staged plays removed first), up
    to :data:`HISTORY_ATTEMPTS` times. Any other failure fails the read: nothing is published
    and the next read starts from the last complete one."""

    from beatneat.application.plex_integration import (
        PlexAccessRefusedError,
        PlexListingChangedError,
        PlexListingTotalMissingError,
        PlexListingUnprovenError,
    )

    try:
        accounts = {
            int(account.account_id): str(account.name) for account in setup.client.list_accounts()
        }
    except PlexAccessRefusedError:
        return _History(
            False,
            "Plex did not list its accounts, so only your own plays are counted.",
            0,
            {},
            kept="refused",
        )
    if again:
        after: int | None = None
    else:
        newest = store.history_through(read.configuration, read.server_id)
        # The window listed again, and one second of overlap: a play at the newest stored
        # second is read again and left alone; a play Plex adds late with an earlier time is
        # still found. After a longer gap the read lists from the newest stored play.
        window = max(0, int(now - HISTORY_RECHECK.total_seconds()))
        after = None if newest is None else max(0, min(newest - 1, window))
    # Which plays this read listed: the accounts its history shows, and for Read all plays
    # again the plays that stay.
    listed = again or after is not None
    attempt = 0
    # This attempt's entries without a history id, and those with one but without their item,
    # account or time (listed, neither stored nor counted).
    unreadable: list[bool] = []
    partial: list[str] = []
    # Review T1011f: whether each page of this attempt named its total (``totalSize``).
    totals: list[bool] = []
    while True:
        attempt += 1
        unreadable.clear()
        partial.clear()
        totals.clear()
        first = _Listed()
        try:
            added = _list_history(
                setup,
                store,
                read,
                after,
                owner=owner,
                listed=listed,
                stopped=stopped,
                progress=progress,
                pause=pause,
                sleep=sleep,
                incomplete=lambda: unreadable.append(True),
                partial=partial.append,
                seen=first.add if again else None,
                again=again,
                total_named=totals.append,
            )
        except PlexAccessRefusedError:
            store.unstage_history(read)
            return _History(
                False,
                "Plex did not share its play history, so only your own plays are counted.",
                0,
                accounts,
                kept="refused",
            )
        except PlexListingUnprovenError as error:
            store.unstage_history(read)
            if not again:
                raise
            # Review T1011g: no total is met on every read; a page without its rows may pass.
            missing = isinstance(error, PlexListingTotalMissingError)
            return _History(True, "", 0, accounts, kept="no_total" if missing else "page_mismatch")
        except PlexListingChangedError:
            store.unstage_history(read)
            if stopped():
                return _History(True, "", 0, accounts)  # the caller sees the stop
            if attempt < HISTORY_ATTEMPTS:
                continue
            if not again:
                raise
            return _History(True, "", 0, accounts, kept="busy")
        # Every entry read in full: only then may the plays name the token's account.
        complete = not unreadable and not partial
        named = all(totals) if totals else None
        if not again or stopped():
            return _History(True, "", added, accounts, complete=complete, total_named=named)
        if unreadable:
            return _History(True, "", added, accounts, complete=False, kept="unreadable_entry")
        second = _list_again(
            setup, store, owner=owner, stopped=stopped, progress=progress, pause=pause, sleep=sleep
        )
        if isinstance(second, str):
            return _History(True, "", added, accounts, complete=complete, kept=second)
        if not second.same(first):
            return _History(True, "", added, accounts, complete=complete, kept="changed")
        return _History(
            True, "", added, accounts, complete=complete, verified=True, total_named=named
        )


def _list_again(
    setup: PlexPlaysSetup,
    store: PlexPlaysStore,
    *,
    owner: str,
    stopped: Callable[[], bool],
    progress: Progress | None,
    pause: float,
    sleep: Callable[[float], None],
) -> _Listed | str:
    """Read all plays again's second full list of the history (nothing staged), or why it
    can't confirm the first, as a code of :data:`KEPT_REASONS` (review T1011e): refused after
    the first list was shared (``refused_again``; review T1011g), changed while it was read
    (``busy``), without its total (``no_total``) or a page's rows (``page_mismatch``), or with
    an entry without its id (``unreadable_entry``); stopped: the caller sees the stop."""

    from beatneat.application.plex_integration import (
        PlexAccessRefusedError,
        PlexListingChangedError,
        PlexListingTotalMissingError,
        PlexListingUnprovenError,
    )

    second = _Listed()
    unreadable: list[bool] = []
    try:
        pages = setup.client.iter_play_history(
            setup.library_key,
            after=None,
            is_cancelled=stopped,
            incomplete=lambda: unreadable.append(True),
            listed_only=second.add,
            require_total=True,
        )
        for number, page in enumerate(pages, 1):
            for play in page:
                second.add(str(play.history_id))
            if number % PAGES_PER_WRITE == 0:
                _renew(store, owner)
            if progress is not None:
                progress(second.count, None, "history check")
            if stopped():
                return "changed"
            sleep(pause)
    except PlexAccessRefusedError:
        return "refused_again"
    except PlexListingChangedError:
        return "busy"
    except PlexListingTotalMissingError:
        return "no_total"
    except PlexListingUnprovenError:
        return "page_mismatch"
    _renew(store, owner)
    return "unreadable_entry" if unreadable else second


def _list_history(
    setup: PlexPlaysSetup,
    store: PlexPlaysStore,
    read: PlexPlaysRead,
    after: int | None,
    *,
    owner: str,
    listed: bool,
    stopped: Callable[[], bool],
    progress: Progress | None,
    pause: float,
    sleep: Callable[[float], None],
    incomplete: Callable[[], None],
    partial: Callable[[str], None] | None = None,
    seen: Callable[[str], None] | None = None,
    again: bool = False,
    total_named: Callable[[bool], None] | None = None,
) -> int:
    """Stage the history's plays after ``after`` (every play when None); returns how many
    were new. ``incomplete`` hears of each entry without its id; ``partial`` of each one with
    its id but not its item, account or time (listed when ``listed``, neither stored nor
    counted); ``seen`` of each listed id. ``again`` (Read all plays again): the pages must show
    the whole history, and the plays stored already take the facts listed (review T1011e).
    ``total_named`` (review T1011f) hears, for each page, whether it named its total."""

    added = 0
    entries: list[PlexHistoryEntry] = []
    only: list[str] = []

    def listed_only(history_id: str) -> None:
        only.append(history_id)
        if partial is not None:
            partial(history_id)
        if seen is not None:
            seen(history_id)

    pages = setup.client.iter_play_history(
        setup.library_key,
        after=after,
        is_cancelled=stopped,
        incomplete=incomplete,
        listed_only=listed_only,
        require_total=again,
        total_named=total_named,
    )
    for number, page in enumerate(pages, 1):
        for play in page:
            entry = PlexHistoryEntry(
                str(play.history_id),
                int(play.account_id),
                str(play.rating_key),
                int(play.viewed_at),
            )
            entries.append(entry)
            if seen is not None:
                seen(entry.history_id)
        if number % PAGES_PER_WRITE == 0:
            added += _write_history(store, read, entries, owner, listed=listed, only=only)
        if progress is not None:
            progress(added + len(entries), None, "history")
        if stopped():
            break
        sleep(pause)
    return added + _write_history(store, read, entries, owner, listed=listed, only=only)


def _write_items(
    store: PlexPlaysStore, read: PlexPlaysRead, items: list[PlexPlaysItem], owner: str
) -> None:
    """Write the pages read so far (one commit) and renew the claim; ``items`` is emptied."""

    if items:
        store.stage_items(read, items)
        items.clear()
    _renew(store, owner)


def _write_history(
    store: PlexPlaysStore,
    read: PlexPlaysRead,
    entries: list[PlexHistoryEntry],
    owner: str,
    *,
    listed: bool,
    only: list[str] | None = None,
) -> int:
    """Stage the plays read so far (one commit) and renew the claim; ``only``: the ids listed
    without their facts. Both lists are emptied."""

    listed_only = list(only or ())
    added = (
        store.stage_history(read, entries, listed=listed, listed_only=listed_only)
        if entries or listed_only
        else 0
    )
    entries.clear()
    if only is not None:
        only.clear()
    _renew(store, owner)
    return added


def _renew(store: PlexPlaysStore, owner: str) -> None:
    if not store.renew(owner, CLAIM_SECONDS):
        raise ValueError("Another BeatNeat process took over the Plex plays read.")


# ---- matching ----------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class TrackPlays:
    """One Library track's Plex plays: in all, and by the year played (local time). The plays
    without a date (``undated``) are the owner's plays from before Plex kept history."""

    total: int
    years: Mapping[int, int] = field(default_factory=dict)

    @property
    def undated(self) -> int:
        return max(0, self.total - sum(self.years.values()))


@dataclass(frozen=True, slots=True)
class LibraryPlays:
    """Plays per Library path key for one choice of account, and when they were read."""

    by_path: Mapping[str, TrackPlays]
    read_at: datetime | None
    accounts: Mapping[int, str]
    note: str = ""
    found: bool = True


def account_ids(accounts: Mapping[int, str], account: str) -> frozenset[int] | None:
    """The account ids an account choice names: None for everyone, else the accounts with that
    name (letter case aside; empty when there is none)."""

    if account == EVERYONE:
        return None
    wanted = account.casefold().strip()
    return frozenset(key for key, name in accounts.items() if name.casefold().strip() == wanted)


def path_plays(
    units: Iterable[PlexPlayUnit], token: int | None, chosen: frozenset[int] | None
) -> tuple[int, int, Counter[int]]:
    """One path's plays from its units (``db/plex_plays.play_units``) for an account choice
    (``chosen``: None for everyone): (the token's account's, the others', the dated plays by
    year). The one rule the figures, the Library's Played filter and a track's details share.

    The token's account counts the larger of its play counts (each listed item's play count or
    its history plays, the larger, added up) and all its history plays at the path; every other
    account its history plays. 0.8.64 (review T1011d): the plays of an item Plex no longer lists
    join the history there, so a play count Plex carried over to a new item is never added to
    the same plays again. While the token's account is unknown, everyone counts the larger of
    the listed items' counts (each item's play count or history, the larger) and all the
    history's plays at the path (this connection's play counts first), and one account its
    history plays only. Only the history dates a play."""

    units = tuple(units)
    by_unit = [unit.by_account() for unit in units]
    accounts = {account for counts in by_unit for account in counts}
    counted = accounts if chosen is None else accounts & chosen
    years: Counter[int] = Counter()
    for unit in units:
        for (account, year), plays in unit.plays.items():
            if account in counted and year is not None:
                years[year] += plays
    listed = [
        (unit, counts) for unit, counts in zip(units, by_unit, strict=True) if unit.rating_key
    ]
    if token is None:
        if chosen is not None:
            return 0, sum(counts.get(a, 0) for counts in by_unit for a in counted), years
        history = sum(sum(counts.values()) for counts in by_unit)
        listing = sum(max(unit.view_count, sum(counts.values())) for unit, counts in listed)
        own = sum(unit.view_count for unit, _counts in listed)
        return own, max(listing, history) - own, years
    others = sum(counts.get(a, 0) for counts in by_unit for a in counted if a != token)
    if chosen is not None and token not in chosen:
        return 0, others, years
    listing = sum(max(unit.view_count, counts.get(token, 0)) for unit, counts in listed)
    history = sum(counts.get(token, 0) for counts in by_unit)
    return max(listing, history), others, years


def plays_by_path(
    snapshot: PlexPlaysSnapshot,
    account: str,
    present: Callable[[set[str]], set[str]] | None = None,
) -> LibraryPlays:
    """Each Library path's plays for ``account`` (see the module), from the snapshot's units
    (``db/plex_plays.play_units``: an item counts once, on its first file; several items at
    one path add up there) by :func:`path_plays`, as the Library's Played filter and a track's
    details count them.
    ``present`` is no longer asked (0.8.64: which file of an item counts no longer depends on
    the Library)."""

    del present
    chosen = account_ids(snapshot.accounts, account)
    if chosen is not None and not chosen:
        return LibraryPlays(
            {},
            snapshot.read.read_at,
            snapshot.accounts,
            "No Plex account of that name was found at the last read.",
            found=False,
        )
    token = snapshot.read.token
    found: dict[str, TrackPlays] = {}
    for path, units in play_units(snapshot.items, snapshot.history).items():
        own, others, years = path_plays(units, token, chosen)
        total = own + others
        if total > 0:
            found[path] = TrackPlays(total, dict(years))
    return LibraryPlays(
        found, snapshot.read.read_at, snapshot.accounts, whose_note(account, snapshot)
    )


def whose_note(account: str, snapshot: PlexPlaysSnapshot | None = None) -> str:
    """Whose Plex plays a figure counts, in words."""

    unknown = snapshot is not None and snapshot.read.history_read and snapshot.read.token is None
    if account == EVERYONE:
        words = "Plex plays for everyone in your Plex Home."
        if unknown:
            return (
                words + " BeatNeat couldn't tell which account it signs in to Plex with, so "
                "each track counts the larger of that account's play count and the play "
                "history's plays."
            )
        if snapshot is None or snapshot.read.history_read:
            return (
                words + " Plays from before Plex started keeping history are counted only for "
                "your own account."
            )
        return f"{words} {snapshot.read.history_note}".strip()
    if unknown:
        return (
            f"Plex plays for {account}, from the play history only: BeatNeat couldn't tell "
            "which account it signs in to Plex with."
        )
    return f"Plex plays for {account}."


def track_play_counts(facts: PlexTrackFacts) -> tuple[int, int]:
    """One Library track's Plex plays: (the token's account's, everyone else's in the Plex
    Home), from its units as the Genre explorer's Everyone counts them (:func:`path_plays`).
    While the token's account is unknown: (this connection's play count, the history's plays
    beyond it)."""

    own, others, _years = path_plays(facts.units, facts.read.token, None)
    return own, others


# ---- freshness ---------------------------------------------------------------------------------
def due(read: PlexPlaysRead | None, *, now: datetime | None = None) -> bool:
    """Whether a read is due: none yet, or the last one is older than a day."""

    if read is None or read.read_at is None:
        return True
    moment = now or datetime.now(UTC)
    return moment - read.read_at >= FRESH_FOR


def night_of(moment: datetime) -> date | None:
    """The night whose window (:data:`NIGHT_STARTS` to :data:`NIGHT_ENDS`, in ``moment``'s own
    time zone) holds ``moment``: its date; None outside the window."""

    return moment.date() if NIGHT_STARTS <= moment.time() < NIGHT_ENDS else None


def read_all_again_due_on(
    schedule: str, replaced: datetime | None, zone: tzinfo | None = None
) -> date | None:
    """The first night an automatic Read all plays again is due under ``schedule``: a week or
    a calendar month from the local date (``zone``) it last replaced the plays (a month from the
    31st ends on the next month's last day); ``date.min`` when it never did; None when only the
    owner chooses it."""

    if schedule not in {"weekly", "monthly"}:
        return None
    if replaced is None:
        return date.min
    day = replaced.astimezone(zone).date()
    if schedule == "weekly":
        return day + timedelta(days=7)
    year, month = (day.year + 1, 1) if day.month == 12 else (day.year, day.month + 1)
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


# 0.8.64 (review T1011f): why a Read all plays again can never finish on this server: not worth
# reading every track and the history again the next night. Review T1011g: by the stored code
# (:data:`KEPT_REASONS`): Plex never names its history's total, an entry has no id, or Plex
# keeps its history to itself.
CANNOT_FINISH_REASONS: Final = frozenset({"no_total", "unreadable_entry", "refused"})


def read_all_again_cannot_finish(last: PlexReadAllAgain | None) -> bool:
    """0.8.64 (review T1011f): whether the last Read all plays again ended in a way it would
    end again on this server (it kept the plays because Plex didn't say how many plays its
    history holds, an entry had no id, or Plex didn't share its history), not because Plex was
    busy, changing, out of reach or refused a second list. Review T1011g: by the record's code
    (``reason``), never its words; a record without one tries again the next night."""

    return last is not None and last.result == "kept" and last.reason in CANNOT_FINISH_REASONS


def _due_night(schedule: str, last: PlexReadAllAgain | None, zone: tzinfo | None) -> date | None:
    """The first night the schedule reads all plays again: a period after it last replaced
    the plays and, after one that can't finish on this server, a period after that one ended
    (review T1011f); None when only the owner chooses it."""

    if last is not None and last.paused:
        return None
    due_on = read_all_again_due_on(schedule, None if last is None else last.replaced, zone)
    if due_on is None or not read_all_again_cannot_finish(last):
        return due_on
    assert last is not None  # nosec B101 - read_all_again_cannot_finish checked it
    retry = read_all_again_due_on(schedule, last.finished, zone)
    return due_on if retry is None else max(due_on, retry)


def read_all_again_due(schedule: str, last: PlexReadAllAgain | None, now: datetime) -> bool:
    """Whether the schedule reads all plays again now: ``now`` (local) is in the nightly
    window, on or after the night it is due, and no automatic one was started this night.
    Review T1011f: after one that can't finish on this server, a week or a month after it
    ended (:func:`read_all_again_cannot_finish`)."""

    night = night_of(now)
    if night is None:
        return False
    due_on = _due_night(schedule, last, now.tzinfo)
    if due_on is None or due_on > night:
        return False
    return last is None or last.tried_on != night.isoformat()


def next_read_all_again(schedule: str, last: PlexReadAllAgain | None, now: datetime) -> date | None:
    """The night the next automatic Read all plays again is due (None: only when chosen):
    its due night, or tonight while tonight's window is still ahead or open and untried, else
    the next night."""

    due_on = _due_night(schedule, last, now.tzinfo)
    if due_on is None:
        return None
    today = now.date()
    tried = last is not None and last.tried_on == today.isoformat()
    first = today if now.time() < NIGHT_ENDS and not tried else today + timedelta(days=1)
    return max(due_on, first)


class PlexPlaysKeeper:
    """Reads Plex plays in the background for one library folder (see the module)."""

    def __init__(self, data_dir: Path) -> None:
        self.store = PlexPlaysStore(data_dir, ready_to_create=ready_to_create)
        self._lock = threading.Lock()
        self._owner = f"{os.getpid()}-{uuid4().hex[:8]}"
        self._reader: threading.Thread | None = None
        self._starting = False
        self._cancel = threading.Event()
        self._progress: dict[str, Any] = {}
        self._last: dict[str, Any] | None = None
        self._schedule: threading.Thread | None = None
        self._stop = threading.Event()
        # Raised by every stop or cancel: a read still opening when it moves never starts.
        self._generation = 0
        # 0.8.64 (review T1011f): set by the owner's Cancel of a Read all plays again (a stop
        # then ends ``cancelled``); cleared when a read starts.
        self._cancelled = threading.Event()
        self._paused = threading.Event()
        self._active_again: tuple[str, str | None] | None = None

    @property
    def owner(self) -> str:
        return self._owner

    def running(self) -> bool:
        with self._lock:
            return self._reader is not None and self._reader.is_alive()

    def read_now(
        self,
        opener: Callable[[], PlexPlaysSetup],
        *,
        scheduled: bool = False,
        again: bool = False,
        automatic: bool = False,
        resume: bool = False,
    ) -> dict[str, Any]:
        """Start a read on a thread of its own unless one runs; returns what happened
        (``started``, ``running``, ``busy``, ``not_configured``, or ``stopped`` when a stop or
        cancel came while it was opening). ``scheduled``: the schedule's own read, never after
        the schedule stopped. ``again``: Read all plays again (see :func:`read_plex_plays`;
        ``automatic``: the schedule's own)."""

        again = again or resume
        with self._lock:
            if scheduled and self._stop.is_set():
                return {"status": "stopped", "message": "Reading Plex plays stopped."}
            if self._starting or (self._reader is not None and self._reader.is_alive()):
                return {"status": "running", "message": "Plex plays are being read now."}
            self._starting = True
            generation = self._generation
        resume_claim = False
        started = False
        try:
            holder = self.store.holder()
            if holder is not None and holder.owner != self._owner:
                return {
                    "status": "busy",
                    "message": "Another BeatNeat process is reading Plex plays now.",
                }
            try:
                setup = opener()
            except (ValueError, RuntimeError, OSError) as error:
                message = " ".join(str(error).split())[:300]
                return {"status": "not_configured", "message": message}
            baseline = None
            if again:
                try:
                    record = self.store.read_all_again(setup.configuration)
                    paused = record is not None and record.paused
                    published = self.store.published(setup.configuration)
                    baseline = None if published is None else published.key
                except (sqlite3.Error, PlexPlaysUnreadable):
                    if resume:
                        return {"status": "failed", "message": CACHE_UNREADABLE}
                    paused = False  # the reader will diagnose the cache with its claim
                if paused and not resume:
                    return {"status": "paused", "message": READ_ALL_AGAIN_PAUSED}
                if resume and not paused:
                    return {"status": "not_paused", "message": "No full plays read is paused."}
            with self._lock:
                if self._generation != generation:
                    return {"status": "stopped", "message": "Reading Plex plays stopped."}
                if resume:
                    try:
                        resume_claim = self.store.claim(self._owner, CLAIM_SECONDS)
                        if not resume_claim:
                            return {
                                "status": "busy",
                                "message": "Another program is reading Plex plays.",
                            }
                        if not self.store.continue_read_all_again(setup.configuration):
                            return {
                                "status": "not_paused",
                                "message": "No full plays read is paused.",
                            }
                    except sqlite3.Error:
                        return {"status": "failed", "message": CACHE_UNREADABLE}
                self._cancel.clear()
                self._cancelled.clear()
                self._paused.clear()
                self._active_again = (setup.configuration, baseline) if again else None
                self._progress = {
                    "tracks": 0,
                    "new_plays": 0,
                    "stage": "tracks",
                    "again": again,
                    "automatic": automatic,
                }
                reader = threading.Thread(
                    target=self._run,
                    args=(setup, again, automatic),
                    name="mp3-cleaner-plex-plays",
                    daemon=True,
                )
                reader.start()
                self._reader = reader
                started = True
        finally:
            if resume_claim and not started:
                with suppress(sqlite3.Error):
                    self.store.release(self._owner)
            with self._lock:
                self._starting = False
        return {
            "status": "started",
            "message": "Reading all plays from Plex again."
            if again
            else "Reading plays from Plex.",
        }

    def _run(self, setup: PlexPlaysSetup, again: bool = False, automatic: bool = False) -> None:
        """The reader thread: one read, and its outcome kept for the status in every case
        (0.8.64, review T1011f: a read that fails unexpectedly is a failed attempt, recorded
        for a Read all plays again too, never a thread that ends without one)."""

        counted = {"tracks": "tracks", "history": "new_plays", "history check": "checked_plays"}

        def report(done: int, _total: int | None, stage: str) -> None:
            with self._lock:
                self._progress = {
                    **self._progress,
                    "stage": stage,
                    counted.get(stage, "new_plays"): done,
                }

        result: dict[str, Any] = {
            "status": "failed",
            "message": "Reading Plex plays ended before it finished.",
        }
        try:
            result = read_plex_plays(
                setup,
                self.store,
                owner=self._owner,
                is_cancelled=self._cancel.is_set,
                progress=report,
                again=again,
                automatic=automatic,
                cancelled=self._cancelled.is_set,
                paused=self._paused.is_set,
            )
        except Exception as error:  # the attempt still has its outcome
            result = {"status": "failed", "message": _plain(error)}
            if again:
                with suppress(Exception):  # the status still says it
                    self.store.record_read_all_again(
                        setup.configuration,
                        result="failed",
                        message=result["message"],
                        automatic=automatic,
                    )
        finally:
            with self._lock:
                if self._paused.is_set() and self._cancelled.is_set():
                    # Keep the durable publish guard until the cancelled worker has finished.
                    with suppress(sqlite3.Error):
                        self.store.cancel_paused_read_all_again(
                            setup.configuration, self._owner, READ_ALL_AGAIN_CANCELLED
                        )
                    result = {**result, "status": "cancelled", "message": READ_ALL_AGAIN_CANCELLED}
                elif self._paused.is_set():
                    result = self._end_late_pause(setup.configuration, result)
                self._active_again = None
                self._last = {
                    **result,
                    "again": again,
                    "automatic": automatic,
                    "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
                }

    def _end_late_pause(self, configuration: str, result: dict[str, Any]) -> dict[str, Any]:
        """0.8.65: the read gave its claim back, so a Pause it accepted can't come any later.
        One that landed while the read was ending never stays behind a finished read: kept
        plays were read in full, so the pause goes; a read that stopped or failed ends paused
        (Continue starts it again)."""

        state = result.get("status")
        if state == "kept":
            with suppress(sqlite3.Error):
                self.store.drop_pause(configuration)
        elif state in {"stopped", "failed"} and not result.get("set_aside"):
            return {**result, "status": "paused", "message": READ_ALL_AGAIN_PAUSED}
        return result

    def wait(self, timeout: float | None = None) -> bool:
        """Wait for a running read (True once none runs)."""

        with self._lock:
            reader = self._reader
        if reader is not None:
            reader.join(timeout)
            return not reader.is_alive()
        return True

    def cancel(self) -> None:
        """Stop a running read between pages, and a read still opening before it starts."""

        with self._lock:
            self._generation += 1
            self._cancel.set()

    def pause_read_all_again(self) -> dict[str, Any]:
        """Keep the published plays and remember the pause before asking the reader to end."""

        with self._lock:
            active = self._active_again
            if active is None or self._cancelled.is_set():
                return {"status": "not_running", "message": "No full plays read is running here."}
            configuration, baseline = active
            try:
                paused = self.store.pause_read_all_again(configuration, self._owner, baseline)
            except sqlite3.Error:
                return {"status": "failed", "message": CACHE_UNREADABLE}
            if not paused:
                return {
                    "status": "not_running",
                    "message": "The full plays read has ended or moved.",
                }
            self._paused.set()
            self._cancel.set()
        return {"status": "pausing", "message": "Pausing after the current Plex page."}

    def continue_read_all_again(self, opener: Callable[[], PlexPlaysSetup]) -> dict[str, Any]:
        """Start the paused full read from the first page so both history lists are verified."""

        return self.read_now(opener, again=True, resume=True)

    def cancel_read_all_again(self, configuration: str | None = None) -> dict[str, Any]:
        """Cancel a full read running here or paused for this configuration."""

        with self._lock:
            active = self._active_again
            if active is None:
                if configuration is not None:
                    try:
                        record = self.store.read_all_again(configuration)
                        if (
                            record is not None
                            and record.paused
                            and self.store.cancel_paused_read_all_again(
                                configuration, self._owner, READ_ALL_AGAIN_CANCELLED
                            )
                        ):
                            return {"status": "cancelled", "message": READ_ALL_AGAIN_CANCELLED}
                    except sqlite3.Error:
                        return {"status": "failed", "message": CACHE_UNREADABLE}
                return {
                    "status": "not_running",
                    "message": "No Read all plays again is running in this program.",
                }
            self._cancelled.set()
            self._generation += 1
            self._cancel.set()
        return {
            "status": "cancelling",
            "message": (
                "Read all plays again ends after the page it is reading. The plays already "
                "read stay."
            ),
        }

    def status(
        self,
        configuration: str | None,
        *,
        schedule: str | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """The last published read of ``configuration`` and what this process does now; with a
        configuration, ``read_all_again`` too: ``schedule`` (the setting; None: its default),
        the ``last`` one recorded (None: none yet), when one last replaced the plays and the
        night the next automatic one is due (``now``: local now). Review T1011g:
        ``cache_set_aside`` (the ``file`` and ``set_aside_at``) while a damaged cache was set
        aside and no read was published since; the ``last`` one's ``reason`` code.

        0.8.64 (review T1011f): ``cache_unreadable`` when the plays cache can't be read just
        now (then no ``due`` and no read; the record of Read all plays again says
        ``record_unreadable``); ``history_total_named``, whether the published read's history
        pages named their total; ``last_attempt`` names whether it was a Read all plays again
        (``again``) and the schedule's (``automatic``)."""

        with self._lock:
            running = self._reader is not None and self._reader.is_alive()
            progress = dict(self._progress) if running else {}
            last = dict(self._last) if self._last is not None else None
        holder = self.store.holder()
        document: dict[str, Any] = {
            "configured": configuration is not None,
            "reading": running,
            "reading_elsewhere": holder is not None and holder.owner != self._owner,
            "reader_process_id": None if holder is None else holder.process_id,
            "progress": progress,
            "last_attempt": last,
            "read_at": None,
            "read_key": None,
            "age_seconds": None,
            "due": True,
            # 0.8.64 (review T1011f): the plays cache can't be read just now (not "never read").
            "cache_unreadable": False,
            "history_total_named": None,
            # Review T1011g: a damaged cache set aside, until a read is published again.
            "cache_set_aside": None,
        }
        if configuration is None:
            return document
        document["read_all_again"] = self._read_all_again_status(
            configuration, schedule or DEFAULT_READ_ALL_AGAIN, now
        )
        try:
            summary = self.store.summary(configuration)
        except PlexPlaysUnreadable:
            # Neither a first read nor an empty one: nothing is due from a cache that can't
            # be read (the hourly check still tries the daily read, which says why it failed).
            document.update({"cache_unreadable": True, "due": None})
            return document
        if last is not None and last.get("message") == CACHE_UNREADABLE and not running:
            # Review T1011g: the cache reads again, so that failure is no longer the news.
            with self._lock:
                if self._last is not None and self._last.get("message") == CACHE_UNREADABLE:
                    self._last = None
            document["last_attempt"] = None
        read = None if summary is None else summary["read"]
        parked = self.store.set_aside_copy()
        if parked is not None and (
            not isinstance(read, PlexPlaysRead) or read.read_at is None or read.read_at < parked[1]
        ):
            document["cache_set_aside"] = {
                "file": parked[0],
                "set_aside_at": parked[1].isoformat(timespec="seconds"),
            }
        if summary is None:
            return document
        assert isinstance(read, PlexPlaysRead)  # nosec B101 - the store's own type
        stamp = read.read_at
        accounts = summary["accounts"]
        assert isinstance(accounts, list)  # nosec B101 - the store's own type
        document.update(
            {
                "read_at": read.published_at,
                # Which read is published (two reads within one second have other keys).
                "read_key": read.key,
                "age_seconds": (
                    None
                    if stamp is None
                    else max(0, int((datetime.now(UTC) - stamp).total_seconds()))
                ),
                "due": due(read),
                "tracks": read.tracks,
                "outside_mapping": read.outside,
                "tracks_played": summary["tracks_played"],
                "tracks_rated": summary["tracks_rated"],
                "your_play_count": summary["view_count_total"],
                "your_account_found": read.token_account_found,
                "plays_dropped": read.dropped,
                "history_read": read.history_read,
                "history_note": read.history_note,
                "history_total_named": read.history_total_named,
                "history_plays": summary["history_plays"],
                "accounts": [
                    {
                        "name": name,
                        # Only an account the server or the plays named (none while unknown).
                        "yours": account == read.token,
                        # Whether the last read's history listed a play of it (a cache
                        # of an earlier build did not record it: every account counts).
                        "in_last_read": read.visible is None or account in read.visible,
                        "history_plays": plays,
                        "first_played": _time_text(first),
                        "last_played": _time_text(last_play),
                    }
                    for account, name, plays, first, last_play in accounts
                ],
            }
        )
        return document

    def _read_all_again_status(
        self, configuration: str, schedule: str, now: datetime | None
    ) -> dict[str, Any]:
        moment = now if now is not None else datetime.now().astimezone()
        try:
            record = self.store.read_all_again(configuration)
        except sqlite3.Error:
            # 0.8.64 (review T1011f): the record can't be read now, so neither the last one
            # nor the next night is known (none would say "tonight").
            return {
                "schedule": schedule,
                "last": None,
                "replaced_at": None,
                "next_night": None,
                "record_unreadable": True,
                "paused": False,
            }
        last: dict[str, Any] | None = None
        if record is not None and record.result:
            finished = record.finished
            last = {
                "result": record.result,
                "message": record.message,
                # Review T1011g: why it kept the plays, as a code (empty otherwise).
                "reason": record.reason,
                "dropped": record.dropped,
                "automatic": record.automatic,
                "finished_at": record.finished_at,
                "ago": age_text(
                    None
                    if finished is None
                    else max(0, int((datetime.now(UTC) - finished).total_seconds()))
                ),
                # Review T1011f: it would end the same way on this server (the next one waits
                # a week or a month).
                "cannot_finish": read_all_again_cannot_finish(record),
            }
        following = next_read_all_again(schedule, record, moment)
        return {
            "schedule": schedule,
            "last": last,
            "replaced_at": None if record is None else record.replaced_at,
            "next_night": None if following is None else following.isoformat(),
            "record_unreadable": False,
            "paused": record is not None and record.paused,
        }

    # -- the schedule ----------------------------------------------------------------------
    def start_schedule(
        self,
        opener: Callable[[], PlexPlaysSetup],
        configuration: Callable[[], str | None],
        *,
        first_delay: float = START_DELAY_SECONDS,
        check_every: float = CHECK_EVERY_SECONDS,
        paused: Callable[[], bool] = lambda: False,
        read_all_again: Callable[[], str] = lambda: "manual",
        writer: Callable[[], bool] = lambda: False,
    ) -> bool:
        """Check every ``check_every`` seconds, from ``first_delay`` on, whether a read is due
        (Plex set up, the last read over a day old) and read when it is. 0.8.64: first whether
        an automatic Read all plays again is due (``read_all_again``: the setting, asked each
        time; ``writer``: whether this program holds the writer lease now), which reads all the
        plays instead. False when a schedule runs already in this process."""

        with self._lock:
            if self._schedule is not None and self._schedule.is_alive():
                return False
            self._stop.clear()

            def loop() -> None:
                delay = first_delay
                while not self._stop.wait(delay):
                    delay = check_every
                    try:
                        self._tick(
                            opener,
                            configuration,
                            paused,
                            read_all_again=read_all_again,
                            writer=writer,
                        )
                    except Exception:  # nosec B112 - a failed check waits for the next one
                        continue

            thread = threading.Thread(target=loop, name="mp3-cleaner-plex-plays-check", daemon=True)
            self._schedule = thread
            thread.start()
        return True

    def _tick(
        self,
        opener: Callable[[], PlexPlaysSetup],
        configuration: Callable[[], str | None],
        paused: Callable[[], bool],
        *,
        read_all_again: Callable[[], str] = lambda: "manual",
        writer: Callable[[], bool] = lambda: False,
        now: datetime | None = None,
    ) -> None:
        if paused():
            return
        key = configuration()
        if key is None:
            return
        moment = now if now is not None else datetime.now().astimezone()
        try:
            record = self.store.read_all_again(key)
        except sqlite3.Error:
            # The record can't be read now: no full re-read from it (it would read all plays
            # again at once). Review T1011f: the daily read is still tried below, so its
            # failure is recorded; once a check, never a loop.
            pass
        else:
            if read_all_again_due(read_all_again(), record, moment) and writer():
                self._read_all_again(opener, key, moment)
                return
        try:
            published = self.store.published(key)
        except PlexPlaysUnreadable:
            published = None  # which read is published is unknown: the read says why it fails
        if not due(published):
            return
        if self.read_now(opener, scheduled=True).get("status") == "started":
            self.wait()

    def _read_all_again(
        self, opener: Callable[[], PlexPlaysSetup], key: str, moment: datetime
    ) -> None:
        """The schedule's own Read all plays again: tonight counts as tried once it starts, or
        once Plex could not be opened (recorded as failed); another read running leaves the
        night untried for the next check."""

        night = night_of(moment)
        if night is None:
            return
        started = self.read_now(opener, scheduled=True, again=True, automatic=True)
        state = started.get("status")
        if state == "started":
            self.store.mark_read_all_again_tried(key, night)
            self.wait()
        elif state == "not_configured":
            self.store.mark_read_all_again_tried(key, night)
            self.store.record_read_all_again(
                key,
                result="failed",
                message=str(started.get("message") or "Plex could not be opened."),
                automatic=True,
            )

    def stop(self, *, timeout: float = 5.0) -> bool:
        """Stop the schedule and a running read (it stops between pages), and keep a read still
        opening from starting; True once both end."""

        with self._lock:
            self._stop.set()
            self._generation += 1
            self._cancel.set()
        stopped = True
        for thread in (self._schedule, self._reader):
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout)
                stopped = stopped and not thread.is_alive()
        return stopped


def _time_text(value: int | None) -> str | None:
    if value is None:
        return None
    return datetime.fromtimestamp(value, UTC).isoformat(timespec="seconds")


_KEEPERS: dict[str, PlexPlaysKeeper] = {}
_KEEPERS_LOCK = threading.Lock()


def keeper_for(data_dir: Path) -> PlexPlaysKeeper:
    """This process's keeper of ``data_dir``'s Plex plays."""

    key = os.path.normcase(os.path.abspath(data_dir))
    with _KEEPERS_LOCK:
        keeper = _KEEPERS.get(key)
        if keeper is None:
            keeper = PlexPlaysKeeper(data_dir)
            _KEEPERS[key] = keeper
        return keeper


def age_text(seconds: int | None) -> str:
    """How long ago a read was, in words ("3 h ago")."""

    if seconds is None:
        return "never"
    if seconds < 90:
        return "just now"
    if seconds < 3600:
        return f"{round(seconds / 60)} min ago"
    if seconds < 48 * 3600:
        return f"{round(seconds / 3600)} h ago"
    return f"{round(seconds / 86400)} days ago"


__all__ = [
    "CACHE_SET_ASIDE",
    "CACHE_UNREADABLE",
    "CANNOT_FINISH_REASONS",
    "CHECK_EVERY_SECONDS",
    "CLAIM_SECONDS",
    "DEFAULT_READ_ALL_AGAIN",
    "EVERYONE",
    "FRESH_FOR",
    "HISTORY_ATTEMPTS",
    "HISTORY_RECHECK",
    "KEPT_BUSY",
    "KEPT_CHANGED",
    "KEPT_PAGE_MISMATCH",
    "KEPT_REASONS",
    "KEPT_REFUSED",
    "KEPT_REFUSED_AGAIN",
    "KEPT_UNPROVEN",
    "KEPT_UNREADABLE",
    "NIGHT_ENDS",
    "NIGHT_STARTS",
    "OWNER_ACCOUNT",
    "READ_ALL_AGAIN_CANCELLED",
    "READ_ALL_AGAIN_SCHEDULES",
    "LibraryPlays",
    "PlexPlaysKeeper",
    "PlexPlaysSetup",
    "TrackPlays",
    "account_ids",
    "age_text",
    "due",
    "keeper_for",
    "library_key_of",
    "next_read_all_again",
    "night_of",
    "path_key_of",
    "path_plays",
    "plays_by_path",
    "read_all_again_cannot_finish",
    "read_all_again_due",
    "read_all_again_due_on",
    "read_plex_plays",
    "track_play_counts",
    "whose_note",
]
