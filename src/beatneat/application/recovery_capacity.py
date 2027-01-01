"""Read-only recovery-location capacity checks performed before file actions.

0.7.74:

* :func:`measure_recovery_usage` walks a recovery folder once and records its disk's free
  space, for a caller that measures off the GUI thread and shows or reuses the figures
  (:class:`RecoveryUsageMeasurement`); :func:`evaluate_recovery_capacity` judges one prospective
  action against such a measurement without any I/O. The desktop's Settings > Safety > Backup
  usage reads it from a background task (the walk of a real store, about 30,000 files on a
  NAS, took 48-60 s on the GUI thread at every start).
* A batch caller's reused measurement (``usage_cache_seconds``, the automation service) now
  counts what it allowed since: every allowed action reserves its planned files and bytes, and a
  reused measurement allows an action only while the walk's figures, the reservations and the
  action stay within the limits, so the actions of one reuse window can no longer pass the
  ceiling together. Otherwise, and before any refusal, the folder is walked again and the exact
  figures decide. The reported figures stay the walk's (a preview and its execution agree).

0.7.88 (part A): every assessment also carries the limit proposed from the recovery volume
(``application/recovery_limit``) when the caller passes ``proposal_share_percent``; with
``limit_sizing="follow_proposal"`` that proposal is the enforced limit, and a refusal names the
projected need, the limit and, when higher, the proposal. :func:`measure_recovery_limit` reports
the measurement, the proposal and the warnings for saved limits without reserving anything.

0.8.20: :func:`assess_recovery_capacity_for` is the one settings-driven check the
automation service and the desktop share (``recovery_usage_check``: the figures of a recent walk,
refreshed in the background, instead of a walk per write; the desktop walked the whole folder,
over SMB on production, before every Apply), and :func:`measure_recovery_usage` (the desktop's
background usage walk) leaves its figures for those checks to reuse.

0.8.61: one recovery folder has one key whatever its spelling: a desktop Apply spells it as its
manifest does (``Path.resolve()``: the UNC path of a mapped network drive), the background
refresh as Settings does (the drive), and the Apply never found the refreshed figures, so it
walked the whole folder first (on production 9 minutes, with the window saying "Checking space
in the recovery folder..."; :func:`recovery_root_key`). A capacity check also stops on its
caller's ``cancelled`` (a walk in a child process is ended; a wait for another caller's walk
ends) and reports the folders walked so far to its ``progress``.

0.8.62 (apply-recovery-walk): on 2026-11-29 a desktop Bulk Apply of 32 files waited on a whole walk
of the recovery folder under its UNC spelling while Settings walked it under the drive's, two
walks of one NAS folder side by side. Three changes:

* **One folder, one key, whatever the spelling.** A worker learns each spelling's folder identity
  once (``os.stat``: the volume's serial number and the folder's file id;
  :func:`learn_recovery_root`), and a second spelling of a known folder is keyed as the first
  (:func:`recovery_root_key`, no I/O). The walk itself always uses the caller's spelling.
* **A desktop check answers from the figures it has** (``answer_from_figures``): the last walk's
  figures, of any age up to :data:`FIGURES_ANSWER_MAX_SECONDS`, plus every write allowed since
  (this process's own accounting of what it let through) decide while they stay the headroom below
  every limit, and a background walk refreshes them. Only a check without figures, or one near a
  limit, waits for a walk: the background walk (one per folder), with its files and folders so far
  as progress, and Cancel ends the wait, not the walk, so the next Apply answers from its figures.
* **Limits off, no walk**: with ``recovery_limit_mode`` disabled such a check reads only the disk's
  free space.

0.8.63 (recovery-count): a freshly started desktop has no figures (they live in each process), so
its first Apply waited for the whole start-up count of production's NAS recovery folder (176,482
folders, 175,259 files: about 4.5 minutes single-threaded on a warm NAS, 9-20 minutes measured
before). Three changes:

* **The walk lists folders on parallel lanes** (:data:`RECOVERY_WALK_THREADS` threads of the
  walking process, :func:`walk_here`): each listing waits on the network, not on Python. The
  totals are exact and the same refusals apply (a link, a non-regular entry, the safety bound).
* **One walk serves every reader.** Each walk keeps the journals' mark taken before it began
  (``journal_mark``), and Settings' measurement (:func:`measure_recovery_usage`) stands on the
  walk it waited for, or on a finished one that is still current, instead of walking again.
* **A start-up count can be stopped**: a background walk takes its owner's ``cancelled`` (the
  desktop's closing window, a deploy), and a check that was waiting for a walk stopped that way
  starts its own instead of failing.

0.9.7 (stored figures): the figures still lived only in each program's memory, so the first
write preview after a server start waited for a whole count (on 21 Dec 2026 about 107 s for a NAS
folder of about 176,000 files). A program that keeps a ledger (``application/recovery_ledger``:
the automation and MCP servers, a command-line call and the window) now stores each count it
makes and the room every allowed write holds (before the write starts), and its checks read the
stored figures (:func:`_sync_stored_figures`): the newest count, plus the room every other
program holds since. Four rules keep the limit as safe as before:

* **Stored figures answer only with the headroom.** Figures read from the store, and not counted
  again by this program, are treated as older than any refresh: they allow a write only while
  it, plus everything allowed since their count began, stays ``headroom_percent`` below every
  limit, and only up to the check's maximum age; otherwise the check waits for a count, as a check
  without figures does. A start counts the folder again in the background
  (:func:`warm_recovery_usage`), and that count replaces them.
* **Every allowed write's room is stored before it starts**, or the stored figures are marked as
  not counting it (``not_counted_since``: the limits are off in the window, every check counts
  the folder, or saving failed), and no count that began before then is read again.
* **A newer count stored by another program replaces this program's older one** (with this
  program's reservations made since it began), so the room the other program holds is always
  counted against the count it belongs to.
* **Removals lower only a count that ended before they began**
  (:func:`count_recovery_removal`); a count that overlapped them may hold some of them.

Review fixes: only the program that writes stores figures; a program that does not write holds
its room in memory as 0.9.6 did (no store, no take of the lease, no refusal) and stores it, or
marks the figures, when it takes writing, before its writes are admitted; a write's "not
counted" mark is stored before it starts while the program writes; figures read only from the
store are dropped once the store can no longer be read; a step of the wall clock moves this
program's own wall times (:func:`_follow_clock`), and a stored time in the future means the
clock went back (no count from before the step is read again); a stored write holds room for a
few more like it (:func:`_credit`), given back before the program lets writing go.
"""

from __future__ import annotations

import contextlib
import functools
import json
import os
import queue
import shutil
import stat
import subprocess  # nosec B404 # the desktop's recovery walk in a child process (0.8.34)
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field, fields, replace
from functools import partial
from pathlib import Path
from typing import IO, TYPE_CHECKING, Final, Literal

from beatneat.application import phase_timing
from beatneat.application.failure_detail import os_error_text
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.recovery_count import stopped_text
from beatneat.application.recovery_limit import (
    EffectiveRecoveryLimits,
    RecoveryLimitProposal,
    RecoveryLimitWarning,
    effective_recovery_limits,
    format_bytes,
    format_limit,
    propose_recovery_limit,
    recovery_limit_warnings,
    recovery_volume_kind,
    recovery_volume_label,
    unavailable_recovery_proposal,
    validate_proposal_settings,
)
from beatneat.domain.transient_errors import is_transient_error
from beatneat.filesystem.path_identity import absolute_path_spelling, drive_spelling

if TYPE_CHECKING:
    from beatneat.application.recovery_ledger import LedgerUpdate, RecoveryLedger
    from beatneat.config import UserSettings

RecoveryLimitMode = Literal["disabled", "file_count", "disk_space", "both"]
# 0.9.7: the wall clock of the stored figures (seconds since 1970: comparable across programs and
# restarts, unlike ``time.monotonic``). Its own name, so a test's clock of the walks leaves it.
_wall_clock = time.time
_MAX_SCANNED_ENTRIES = 1_000_000
_REPARSE_POINT = 0x400
# 0.8.63: how many folders a walk lists at a time. Each listing over SMB is a few round trips
# and the NAS's own lookups, so the threads mostly wait; the walk's Python work stays small.
# Measured read-only on production's recovery folder (176,482 folders, 175,259 files on the NAS,
# its cache warm; 8.5 s of each walk is the root's own listing of 124,687 entries): 1 thread
# 274 s, 2 threads 133 s, 4 threads 107 s, 8, 12 and 16 threads 106-108 s. Past 4 the NAS
# answers no faster; 8 keeps room for a slower (cold) NAS without loading it for nothing.
RECOVERY_WALK_THREADS: Final = 8
# 0.8.63: a measurement is current at most this long after its walk began (with the same folder
# and the same journals' mark: ``application/recovery_usage``, whose ``CURRENT_FOR_SECONDS`` this
# is). It bounds changes made outside BeatNeat, which no journal records.
MEASUREMENT_CURRENT_SECONDS: Final = 600.0


@dataclass(slots=True)
class _CachedUsage:
    """One reused tree measurement and what was allowed since its walk began."""

    walk_started: float
    file_count: int
    total_bytes: int
    # (order, files, bytes) of every action allowed against this entry or during its walk;
    # ``order`` is _RESERVATION_ORDER at the reservation (a clock is too coarse to order them).
    reservations: list[tuple[int, int, int]] = field(default_factory=list)
    # 0.7.93 (F1): when the walk ended: the figures' age is counted from here (a 124 s walk of
    # 43,566 folders outlived a 120 s validity counted from its start, so every check walked).
    walk_finished: float = 0.0
    # 0.8.63: the journals' mark taken before the walk began (None: its caller had none), so
    # Settings' measurement can stand on this walk instead of walking again.
    journal_mark: tuple[int, ...] | None = None
    # 0.9.7: read from the stored figures and not counted again by this program yet: they answer
    # only with the headroom, never as fresh figures (``application/recovery_ledger``).
    stored: bool = False
    # 0.9.7: this program counted them (its count is stored; another's is only read).
    own_count: bool = False
    # 0.9.7: when the count began and ended by the wall clock (0: not known).
    started_wall: float = 0.0
    finished_wall: float = 0.0
    # 0.9.7: the room the other programs hold in the folder since this count began (stored).
    others: tuple[int, int] = (0, 0)

    def age(self, now: float) -> float:
        return now - (self.walk_finished or self.walk_started)

    def reserved(self) -> tuple[int, int]:
        """What was allowed since the walk began: this program's reservations and (0.9.7) the
        room the other programs hold."""

        return (
            sum(files for _when, files, _bytes in self.reservations) + self.others[0],
            sum(size for _when, _files, size in self.reservations) + self.others[1],
        )


# Recent full-tree usage measurements, keyed by normalized recovery root. A network recovery
# tree of ~8,000 files takes ~11 s to walk; Full Auto asks four times per written file.
_USAGE_CACHE: dict[str, _CachedUsage] = {}
_USAGE_CACHE_LOCK = threading.Lock()
_RESERVATION_ORDER = [0]
# 0.7.93: one walk of a recovery root at a time; the other callers wait
# for it and take its figures (with what was reserved since) instead of walking beside it.
_WALKS_IN_FLIGHT: dict[str, threading.Event] = {}
_WALK_WAIT_SECONDS = 600.0
# 0.8.61: how many folders the walk of a root in flight has listed (a caller waiting for that
# walk reports them as its own progress). 0.8.62: and how many files it has counted.
_WALK_PROGRESS: dict[str, int] = {}
_WALK_FILES: dict[str, int] = {}
# 0.8.62: one key per folder whatever its spelling. Each spelling's key (normalized, a mapped
# drive's UNC prefix as the drive) is looked up once on a worker (``learn_recovery_root``):
# a second spelling of a folder already known by its identity (volume serial, file id) is an
# alias of the first. Its own lock: keys are made while _USAGE_CACHE_LOCK is held.
_ROOT_ALIASES: dict[str, str] = {}
_ROOT_IDENTITIES: dict[tuple[int, int], str] = {}
_LEARNED_SPELLINGS: set[str] = set()
_ALIAS_LOCK = threading.Lock()
# 0.8.62: the error of a background walk that failed, with the walk's in-flight event (a check
# waiting for that walk raises it).
_BACKGROUND_FAILURES: dict[str, tuple[threading.Event, Exception]] = {}
# How old (s, from the walk's end) figures may be for a desktop check that answers from them
# (``answer_from_figures``), always with the headroom; older ones wait for a walk.
FIGURES_ANSWER_MAX_SECONDS: Final = 24 * 3600.0
# How long (s) such a check waits for the background walk before it gives up (transient).
_BACKGROUND_WAIT_SECONDS = 3600.0
# How often (s) a wait for another caller's walk looks at its ``cancelled`` and ``progress``.
_WAIT_POLL_SECONDS = 0.25
# A walk in a child process reports its folder count on its error output at most this often (s).
_CHILD_PROGRESS_SECONDS = 0.5
_CHILD_PROGRESS_PREFIX: Final = "progress "
# 0.8.61: the ``cancelled`` and ``progress`` of the capacity check running on this thread
# (``assess_recovery_capacity``), seen by its walk and by its wait for another caller's walk.
_CHECK_HOOKS = threading.local()
# 0.9.7 (stored figures): when each reservation of this program was made (wall clock, by its
# order), for the room the ledger stores; when a write was last let through here without its room
# stored (no count that began before is stored); and how many checks wait for a count of each
# folder now (``recovery_usage_state``). All under _USAGE_CACHE_LOCK.
_RESERVATION_WALL: dict[int, float] = {}
_UNKEPT_AT: dict[str, float] = {}
_WAITING_CHECKS: dict[str, int] = {}
# 0.9.7: the room the stored figures hold for this program at least ``(its ledger's token, files,
# bytes, until)``, and the last update made of it:
# a reservation within it, made by ``until`` (wall clock), is stored already and needs no write
# of its own. Never more than is stored: lowered when an update is made, raised once stored.
_STORED_HELD: dict[str, tuple[str, int, int, float]] = {}
_STORED_SEQ: dict[str, int] = {}
# 0.9.7 (review fix, speed): this program's reservations of each folder when its last update was
# made, and what it reserved since (a release only lowers the real sum), so a check tells whether
# the stored room holds them without adding them all up; and the room it holds beyond them
# ``(files, bytes, until, holder, writes)`` (wall clock; ``_holder``; how many writes like the
# one that stored it), carried by every update until then.
_OWN_AT_UPDATE: dict[str, tuple[int, int]] = {}
_OWN_ADDED: dict[str, list[int]] = {}
_CREDIT_HELD: dict[str, tuple[int, int, float, str, int]] = {}
# 0.9.7: when this program last read the stored figures of each folder (``time.monotonic``).
_LAST_SYNC: dict[str, float] = {}
# 0.9.7: a check reads the stored figures at most this often (s) while it has figures (another
# program cannot write meanwhile: one program writes at a time; a recount reads them at once).
_SYNC_SECONDS: Final = 1.0
# 0.9.7: a stored reservation holds more room beyond itself, for this long (s), so most writes need
# no write of the stored figures of their own: room for this many more writes like it, never more
# than the check's headroom share of each limit it enforces (review fixes: a fixed 1 GiB made
# large writes store at almost every check; the whole headroom share was counted by a program
# taking over within the minute). A store made while the last one still holds its minute (the
# room ran out first) holds ``_HELD_CREDIT_GROWTH`` times as many writes, never more than that
# (review fix: growing again and again rebuilt a large held room in a fast burst). Only
# another program, or a later start, sees that room, as room held (it only ever counts more); a
# program gives it back before it lets writing go (a hand-over, a stop, its closing flush). A
# reservation made without a check holds room for that many writes, at most the caps below.
_HELD_CREDIT_WRITES: Final = 15
_HELD_CREDIT_GROWTH: Final = 4
_HELD_CREDIT_MAX_WRITES: Final = _HELD_CREDIT_WRITES * _HELD_CREDIT_GROWTH
_HELD_CREDIT_FILES: Final = 1_000
_HELD_CREDIT_BYTES: Final = 1024**3
_HELD_CREDIT_SECONDS: Final = 60.0
# 0.9.7 (review fix): the wall clock's offset from the monotonic one when last seen. A change of
# more than ``_CLOCK_STEP_SECONDS`` between two looks is a step of the wall clock (set by hand,
# or a time sync): this program's own wall times move with it, so they keep their order against
# the times it reads and stores from then on. Its own monotonic clock (tests move the module's
# ``time``).
_CLOCK_OFFSET: list[float | None] = [None]
_CLOCK_STEP_SECONDS: Final = 5.0
_monotonic_clock = time.monotonic


@contextlib.contextmanager
def _check_hooks(
    cancelled: Callable[[], bool] | None, progress: Callable[[int], None] | None
) -> Iterator[None]:
    previous = getattr(_CHECK_HOOKS, "hooks", None)
    _CHECK_HOOKS.hooks = (cancelled, progress)
    try:
        yield
    finally:
        _CHECK_HOOKS.hooks = previous


def _hooks() -> tuple[Callable[[], bool] | None, Callable[[int], None] | None]:
    hooks = getattr(_CHECK_HOOKS, "hooks", None)
    return (None, None) if hooks is None else hooks


# 0.7.93: a re-walk that fails for a reason that is no fact about the folder (a network error,
# an entry it could not inspect) falls back to the last walk at most this old, with what was
# reserved since: the figures only grow, so the check stays conservative.
_STALE_FALLBACK_SECONDS = 900.0
# 0.7.93 (F1, recovery_usage_check background_refresh): what the background walks last did, per
# root: the walk's duration, when it ended, its figures, and the error of a failed one.
_BACKGROUND_WALKS: dict[str, dict[str, object]] = {}
RECOVERY_USAGE_CHECKS = ("background_refresh", "walk_when_stale", "walk_every_check")
# How long a write's capacity check reuses a walk under ``walk_when_stale`` (and the floor under
# ``background_refresh``). Full Auto checks four times per written file; re-walking a network
# recovery tree each time dominated write time (~45 s of ~52 s per file in tranche 15).
RECOVERY_USAGE_CACHE_SECONDS: Final = 120.0


@dataclass(frozen=True, slots=True)
class _DiskSpace:
    total: int
    free: int


class RecoveryCapacityError(RuntimeError):
    """Recovery usage could not be measured without weakening path safety.

    ``transient`` (0.7.93): the recovery location was momentarily unreachable (a network error
    that outlasted the walk's retries); a caller waits for the volume instead of failing."""

    def __init__(self, message: str, *, transient: bool = False) -> None:
        super().__init__(message)
        self.transient = transient


class RecoveryUsageCancelled(RecoveryCapacityError):
    """A background measurement stopped because its owner went away (0.7.74)."""


@dataclass(frozen=True, slots=True)
class RecoveryCapacityAssessment:
    current_file_count: int
    current_bytes: int
    projected_file_count: int
    projected_bytes: int
    disk_total_bytes: int
    disk_free_bytes: int
    projected_disk_free_bytes: int
    disk_free_percent: float
    projected_disk_free_percent: float
    minimum_free_percent: int
    low_disk_warning: bool
    allowed: bool
    message: str
    # 0.7.88 (part A): the action's own need, the limits this check enforced (the settings, or
    # the proposal they follow) and the limit proposed from the volume (None: not asked for).
    planned_file_count: int = 0
    planned_bytes: int = 0
    maximum_file_count: int | None = None
    maximum_bytes: int | None = None
    limit_source: str = "setting"
    proposal: RecoveryLimitProposal | None = None


class FixedLimitRefusal(RecoveryCapacityAssessment):
    """The saved response precludes increasing the limit for a single run."""

    __slots__ = ()


@dataclass(frozen=True, slots=True)
class RecoveryUsageMeasurement:
    """One walk of a recovery folder and its disk's free space when the walk ended (0.7.74).

    ``journal_mark`` is the caller's token of the write journals taken *before* the walk began
    (``application.recovery_usage.recovery_journal_mark``): an unchanged token later proves no
    journaled write happened since, so the figures still describe the folder.
    """

    root_key: str
    file_count: int
    total_bytes: int
    disk_total_bytes: int
    disk_free_bytes: int
    started_monotonic: float
    finished_monotonic: float
    journal_mark: tuple[int, ...] | None = None
    # 0.7.88 (part A): the volume the folder is on (``M:``, a UNC share) and its kind.
    volume: str = ""
    volume_kind: str = "unknown"

    def is_for(self, root: Path) -> bool:
        return self.root_key == recovery_root_key(root)

    def age_seconds(self, now: float | None = None) -> float:
        return (time.monotonic() if now is None else now) - self.started_monotonic


def recovery_root_key(root: Path) -> str:
    """The normalized identity of a recovery folder (its absolute, case-folded path).

    0.8.61: a UNC path under a mapped network drive is keyed as the drive's folder, so the
    figures a walk leaves under one spelling answer a check under the other (the desktop's Apply
    spells the folder through ``Path.resolve()``, its background refresh as Settings does).

    0.8.63 (T1000): the spelling is expanded and normalised without resolving it
    (``absolute_path_spelling``), so older journal spellings and the folder in Settings
    share the same measurements.

    0.8.62: no I/O; a spelling :func:`learn_recovery_root` found to name a folder already known
    under another spelling (the same volume serial and file id) is keyed as that one."""

    spelled = _spelled_key(root)
    with _ALIAS_LOCK:
        return _ROOT_ALIASES.get(spelled, spelled)


def _spelled_key(root: Path) -> str:
    # Expanded and normalised, never resolved (T1000): ``..`` and either slash are the
    # same spelling; another prefix is learned from the folder's identity.
    return os.path.normcase(drive_spelling(absolute_path_spelling(root)))


def learn_recovery_root(root: Path) -> str:
    """0.8.62: look up which folder ``root`` names (one ``os.stat`` per spelling per process, on
    a worker: it may reach the share) and return its key. The first spelling seen of a folder is
    its key; a later spelling of the same folder (the same volume serial number and file id: a
    mapped drive and its UNC path, the NAS by name and by address, ``\\\\?\\`` prefixes, short
    names) becomes an alias of it, so one folder has one set of figures and one walk at a time.
    The caller's spelling is never rewritten: only the key is shared."""

    spelled = _spelled_key(root)
    with _ALIAS_LOCK:
        if spelled in _LEARNED_SPELLINGS:
            return _ROOT_ALIASES.get(spelled, spelled)
    try:
        status = os.stat(root)
    except (OSError, ValueError):
        return recovery_root_key(root)  # not there (yet): learned once it is
    with _ALIAS_LOCK:
        _LEARNED_SPELLINGS.add(spelled)
        if not stat.S_ISDIR(status.st_mode) or not status.st_ino:
            return _ROOT_ALIASES.get(spelled, spelled)  # no file id to compare by
        known = _ROOT_ALIASES.get(spelled, spelled)
        canonical = _ROOT_IDENTITIES.setdefault((status.st_dev, status.st_ino), known)
        if canonical != spelled:
            _ROOT_ALIASES[spelled] = canonical
        return canonical


def recovery_walk_progress(root: Path) -> int | None:
    """0.8.61: how many folders the walk of ``root`` in flight has listed (no I/O); None when
    no walk of it runs."""

    with _USAGE_CACHE_LOCK:
        return _WALK_PROGRESS.get(recovery_root_key(root))


def recovery_walk_counts(root: Path) -> tuple[int, int | None] | None:
    """0.8.62: ``(folders listed, files counted)`` so far by the walk of ``root`` in flight (no
    I/O; files None before the walk has reported them); None when no walk of it runs."""

    key = recovery_root_key(root)
    with _USAGE_CACHE_LOCK:
        folders = _WALK_PROGRESS.get(key)
        if folders is None:
            return None
        return folders, _WALK_FILES.get(key)


def measure_recovery_usage(
    root: Path,
    *,
    journal_mark: Callable[[], tuple[int, ...]] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> RecoveryUsageMeasurement:
    """Walk ``root`` once (the same exact, link-refusing walk as every check) and its disk.

    Raises :class:`RecoveryCapacityError` (or ``OSError``) exactly where a check would, and
    :class:`RecoveryUsageCancelled` between two folders once ``cancelled()`` is true.

    0.8.34 (part SB): a walk of the same folder already in flight (a write's check, a background
    refresh) is waited for first, so two walks of one folder never run side by side.

    0.8.62: the folder's identity is learned first (another spelling of it waits for the same
    walk), and the wait lasts as long as the walk does (up to an hour, then a transient error):
    after ten minutes it walked beside a walk still running.

    0.8.63: with ``journal_mark``, it stands on another walk instead of walking again
    (:func:`_adopted_measurement`): the walk it waited for, or a finished walk that is still
    current, when that walk kept the journals' mark taken before it began. The measurement is
    then that walk's (its start, its mark, its figures), with the disk's free space read now:
    exactly what this call would have found had it walked then. Before, a measurement asked while
    a check's walk ran waited for it and then walked the whole folder a second time.
    """

    learn_recovery_root(root)
    key = recovery_root_key(root)
    deadline = time.monotonic() + _BACKGROUND_WAIT_SECONDS
    while True:
        with _USAGE_CACHE_LOCK:
            before = _USAGE_CACHE.get(key)
        waited = wait_for_walk_in_flight(
            root, cancelled, timeout_seconds=max(0.0, deadline - time.monotonic())
        )
        adopted = _adopted_measurement(
            root, key, before=before, waited=waited, journal_mark=journal_mark
        )
        if adopted is not None:
            return adopted
        mark = None if journal_mark is None else journal_mark()
        started = time.monotonic()
        started_wall = _wall_clock()
        with _USAGE_CACHE_LOCK:
            walk_order = _RESERVATION_ORDER[0]
            # 0.8.33: this walk counts as the root's walk in flight, so a check or a background
            # refresh asked meanwhile waits for its figures instead of walking the same folder
            # at the same time (two walks of a large recovery folder ran side by side). 0.8.62:
            # and it never starts beside another one (a walk registered after the wait ended).
            in_flight: threading.Event | None = None
            if key not in _WALKS_IN_FLIGHT:
                in_flight = _WALKS_IN_FLIGHT[key] = threading.Event()
        if in_flight is not None:
            break
        if time.monotonic() >= deadline:
            raise RecoveryCapacityError(
                "The recovery folder is still being measured by another walk; try again later.",
                transient=True,
            )
    try:
        if root.is_symlink() or _is_reparse(root):
            raise RecoveryCapacityError("The recovery location is a link or reparse point.")
        file_count, total_bytes = _walk(root, cancelled)
        disk = _disk_usage(root)
        # 0.8.20: the capacity checks reuse this walk as they reuse one of their own.
        _remember_walk(
            root,
            file_count,
            total_bytes,
            walk_started=started,
            walk_order=walk_order,
            journal_mark=mark,
            started_wall=started_wall,
        )
    finally:
        if in_flight is not None:
            with _USAGE_CACHE_LOCK:
                if _WALKS_IN_FLIGHT.get(key) is in_flight:
                    del _WALKS_IN_FLIGHT[key]
            in_flight.set()
    return RecoveryUsageMeasurement(
        root_key=recovery_root_key(root),
        file_count=file_count,
        total_bytes=total_bytes,
        disk_total_bytes=disk.total,
        disk_free_bytes=disk.free,
        started_monotonic=started,
        finished_monotonic=time.monotonic(),
        journal_mark=mark,
        volume=recovery_volume_label(root.absolute()),
        volume_kind=recovery_volume_kind(root.absolute()),
    )


def wait_for_walk_in_flight(
    root: Path,
    cancelled: Callable[[], bool] | None = None,
    *,
    timeout_seconds: float = _WALK_WAIT_SECONDS,
) -> bool:
    """0.8.34 (part SB): return once no walk of ``root`` is in flight (at most
    ``timeout_seconds``); :class:`RecoveryUsageCancelled` once ``cancelled()`` is true.
    0.8.63: True when a walk was in flight (it was waited for)."""

    key = recovery_root_key(root)
    deadline = time.monotonic() + timeout_seconds
    waited = False
    while True:
        with _USAGE_CACHE_LOCK:
            in_flight = _WALKS_IN_FLIGHT.get(key)
        if in_flight is None:
            return waited
        waited = True
        if cancelled is not None and cancelled():
            raise RecoveryUsageCancelled("The recovery usage measurement was cancelled.")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return waited
        in_flight.wait(min(0.25, remaining))


def _adopted_measurement(
    root: Path,
    key: str,
    *,
    before: _CachedUsage | None,
    waited: bool,
    journal_mark: Callable[[], tuple[int, ...]] | None,
) -> RecoveryUsageMeasurement | None:
    """0.8.63: the measurement of a walk Settings can stand on instead of walking again, or None.

    Only a walk that kept the journals' mark taken before it began qualifies, and only:

    * the walk this measurement just waited for (it ended with figures); or
    * a finished walk that is still current: at most :data:`MEASUREMENT_CURRENT_SECONDS` since it
      began, and the journals' mark unchanged since (no journaled write has touched the folder).

    The measurement keeps that walk's start, mark and figures, so it ages and is judged
    (``application/recovery_usage.measurement_is_current``) exactly as if this call had walked
    then; only the disk's free space is read now."""

    if journal_mark is None:
        return None
    with _USAGE_CACHE_LOCK:
        cached = _USAGE_CACHE.get(key)
    if cached is None or cached.journal_mark is None or -1 in cached.journal_mark:
        return None
    if not (waited and cached is not before):
        if not 0 <= time.monotonic() - cached.walk_started <= MEASUREMENT_CURRENT_SECONDS:
            return None
        if _mark_now(journal_mark) != cached.journal_mark:
            return None
    if root.is_symlink() or _is_reparse(root):
        raise RecoveryCapacityError("The recovery location is a link or reparse point.")
    disk = _disk_usage(root)
    return RecoveryUsageMeasurement(
        root_key=key,
        file_count=cached.file_count,
        total_bytes=cached.total_bytes,
        disk_total_bytes=disk.total,
        disk_free_bytes=disk.free,
        started_monotonic=cached.walk_started,
        finished_monotonic=cached.walk_finished or cached.walk_started,
        journal_mark=cached.journal_mark,
        volume=recovery_volume_label(root.absolute()),
        volume_kind=recovery_volume_kind(root.absolute()),
    )


def _mark_now(journal_mark: Callable[[], tuple[int, ...]] | None) -> tuple[int, ...] | None:
    """0.8.63: the journals' mark now, or None (no source, or it could not be read: a walk
    without a mark is never stood on)."""

    if journal_mark is None:
        return None
    try:
        return tuple(journal_mark())
    except Exception:  # an unreadable mark only means the figures cannot be stood on
        return None


def recovery_walk_in_flight(root: Path) -> bool:
    """0.8.34 (part SB): whether a walk of ``root`` runs now (no I/O)."""

    with _USAGE_CACHE_LOCK:
        return recovery_root_key(root) in _WALKS_IN_FLIGHT


def recovery_figures_age(root: Path, now: float | None = None) -> float | None:
    """0.8.34 (part SB): how old (s, from the walk's end) the figures the capacity checks reuse
    for ``root`` are; None when there are none (no I/O)."""

    with _USAGE_CACHE_LOCK:
        cached = _USAGE_CACHE.get(recovery_root_key(root))
    if cached is None:
        return None
    return cached.age(time.monotonic() if now is None else now)


def recovery_figures(root: Path, now: float | None = None) -> tuple[int, int, float] | None:
    """0.8.37 (part LE): the last walk's figures of ``root`` this process keeps for the capacity
    checks: ``(files, bytes, age in seconds from the walk's end)``; None when there are none (no
    I/O). What was reserved since the walk is not added: these are what the walk counted."""

    with _USAGE_CACHE_LOCK:
        cached = _USAGE_CACHE.get(recovery_root_key(root))
    if cached is None:
        return None
    return (
        cached.file_count,
        cached.total_bytes,
        cached.age(time.monotonic() if now is None else now),
    )


def _remember_walk(
    root: Path,
    file_count: int,
    total_bytes: int,
    *,
    walk_started: float,
    walk_order: int,
    journal_mark: tuple[int, ...] | None = None,
    started_wall: float | None = None,
) -> None:
    """Keep a finished walk's figures for the capacity checks, as ``_walk_and_cache`` does, unless
    a walk that began later has already stored its own; what was allowed since this walk began
    stays reserved (it may or may not be in the figures). 0.8.63: with the journals' mark taken
    before the walk began. 0.9.7: and stores them (``application/recovery_ledger``)."""

    key = recovery_root_key(root)
    with _USAGE_CACHE_LOCK:
        previous = _USAGE_CACHE.get(key)
        if previous is not None and previous.walk_started >= walk_started:
            return
        _USAGE_CACHE[key] = _counted_entry(
            previous,
            walk_started=walk_started,
            walk_order=walk_order,
            file_count=file_count,
            total_bytes=total_bytes,
            journal_mark=journal_mark,
            started_wall=started_wall,
        )
    _store_figures(key)


def _counted_entry(
    previous: _CachedUsage | None,
    *,
    walk_started: float,
    walk_order: int,
    file_count: int,
    total_bytes: int,
    journal_mark: tuple[int, ...] | None,
    started_wall: float | None,
) -> _CachedUsage:
    """A walk's figures, with what was allowed since it began carried over (under the lock).

    0.9.7: the room the other programs held stays counted until the next read of the stored
    figures says what they hold since this walk began; the reservations not carried forget
    their times."""

    carried = (
        []
        if previous is None
        else [entry for entry in previous.reservations if entry[0] > walk_order]
    )
    if previous is not None:
        kept = {entry[0] for entry in carried}
        for order, _files, _size in previous.reservations:
            if order not in kept:
                _RESERVATION_WALL.pop(order, None)
    finished = time.monotonic()
    finished_wall = _wall_clock()
    return _CachedUsage(
        walk_started,
        file_count,
        total_bytes,
        carried,
        walk_finished=finished,
        journal_mark=journal_mark,
        own_count=True,
        started_wall=(
            started_wall if started_wall is not None else finished_wall - (finished - walk_started)
        ),
        finished_wall=finished_wall,
        others=(0, 0) if previous is None else previous.others,
    )


def _ledger() -> RecoveryLedger | None:
    """0.9.7: the ledger this program keeps (``application/recovery_ledger``), or None. Never
    imported here: a program that keeps one imported it to start it (the walk worker never)."""

    module = sys.modules.get("beatneat.application.recovery_ledger")
    if module is None:
        return None
    ledger: RecoveryLedger | None = module.recovery_ledger()
    return ledger


def _sync_stored_figures(key: str, *, force: bool = False) -> None:
    """0.9.7: bring this program's figures of ``key`` in line with the stored ones (one read of
    one row; nothing without a ledger).

    * No figures here: the stored ones are taken, marked ``stored`` (they answer only with the
      headroom until this program counts the folder itself).
    * A newer count stored by another program: it replaces this program's, with this program's
      reservations made since it began (the older ones are in it, or held again).
    * The room every other program holds since the count began is counted (``others``).

    With figures here, at most once per :data:`_SYNC_SECONDS` unless ``force``.

    Review fix: figures that came only from the store are dropped when the stored ones can no
    longer be read (marked as not counted, another database file, a clock that went back): the
    next check waits for a count, as at a start without figures."""

    ledger = _ledger()
    if ledger is None:
        return
    _follow_clock()
    now = time.monotonic()
    with _USAGE_CACHE_LOCK:
        last = _LAST_SYNC.get(key)
        if (
            not force
            and key in _USAGE_CACHE
            and last is not None
            and 0 <= now - last < _SYNC_SECONDS
        ):
            return
        _LAST_SYNC[key] = now
    stored = ledger.read(key)
    if stored is None:
        # Nothing stored that may be read: this program's own count stays as it is.
        with _USAGE_CACHE_LOCK:
            cached = _USAGE_CACHE.get(key)
            if cached is not None and cached.stored:
                for order, _files, _size in cached.reservations:
                    _RESERVATION_WALL.pop(order, None)
                del _USAGE_CACHE[key]
                _STORED_HELD.pop(key, None)
                _OWN_AT_UPDATE.pop(key, None)
        return
    now_mono, now_wall = time.monotonic(), _wall_clock()
    counted = stored.counted
    with _USAGE_CACHE_LOCK:
        cached = _USAGE_CACHE.get(key)
        if cached is None or counted.started_at > cached.started_wall:
            reservations = [] if cached is None else cached.reservations
            kept = [
                entry
                for entry in reservations
                if _RESERVATION_WALL.get(entry[0], now_wall) >= counted.started_at
            ]
            kept_orders = {entry[0] for entry in kept}
            for order, _files, _size in reservations:
                if order not in kept_orders:
                    _RESERVATION_WALL.pop(order, None)
            cached = _CachedUsage(
                now_mono - (now_wall - counted.started_at),
                counted.file_count,
                counted.total_bytes,
                kept,
                walk_finished=now_mono - (now_wall - counted.finished_at),
                stored=cached is None or cached.stored,
                started_wall=counted.started_at,
                finished_wall=counted.finished_at,
            )
            _USAGE_CACHE[key] = cached
        # Counted since the stored count began; when this program's own count is newer (not
        # stored yet), that is more than since its own began: counted all the same.
        cached.others = (stored.others_files, stored.others_bytes)


def _follow_clock() -> None:
    """0.9.7 (review fix): when the wall clock stepped since last seen (see ``_CLOCK_OFFSET``),
    move this program's own wall times by the step, and know nothing stored (its next write
    stores its room again with the new times). A clock that went back leaves stored times in
    the future: the ledger then reads no count stored before (``application/recovery_ledger``)."""

    offset = _wall_clock() - _monotonic_clock()
    with _USAGE_CACHE_LOCK:
        last = _CLOCK_OFFSET[0]
        _CLOCK_OFFSET[0] = offset
        if last is None or abs(offset - last) <= _CLOCK_STEP_SECONDS:
            return
        step = offset - last
        for cached in _USAGE_CACHE.values():
            if cached.started_wall:
                cached.started_wall += step
            if cached.finished_wall:
                cached.finished_wall += step
        for order in _RESERVATION_WALL:
            _RESERVATION_WALL[order] += step
        for key in _UNKEPT_AT:
            _UNKEPT_AT[key] += step
        _STORED_HELD.clear()
        _CREDIT_HELD.clear()
        _LAST_SYNC.clear()


def _held_room(cached: _CachedUsage) -> tuple[int, int, float | None, float | None]:
    """``(files, bytes, first, last)`` of this program's reservations (under the lock)."""

    files = size = 0
    first: float | None = None
    last: float | None = None
    for order, count, amount in cached.reservations:
        files += count
        size += amount
        moment = _RESERVATION_WALL.get(order, cached.started_wall)
        first = moment if first is None else min(first, moment)
        last = moment if last is None else max(last, moment)
    return files, size, first, last


def _ledger_update(
    key: str,
    cached: _CachedUsage,
    ledger: RecoveryLedger,
    *,
    credit: tuple[int, int, int] | None = None,
) -> LedgerUpdate:
    """0.9.7: this program's figures of ``key`` for the ledger (under the lock): its count when it
    made it (and no write was let through uncounted since it began), and the room it holds, with
    ``credit`` (files, bytes, writes) more held for :data:`_HELD_CREDIT_SECONDS` from now
    (carried by every update until then, or until it is given back; ``_STORED_HELD`` says so
    once stored; until then it says only what is stored either way)."""

    from beatneat.application.recovery_ledger import CountedFigures, HeldRoom, LedgerUpdate

    files, size, first, last = _held_room(cached)
    _OWN_AT_UPDATE[key] = (files, size)
    _OWN_ADDED[key] = [0, 0]
    now = _wall_clock()
    holder = _holder(ledger)
    if credit is not None:
        _CREDIT_HELD[key] = (credit[0], credit[1], now + _HELD_CREDIT_SECONDS, holder, credit[2])
    extra = _CREDIT_HELD.get(key)
    if extra is not None and (extra[2] <= now or extra[3] != holder):
        del _CREDIT_HELD[key]
        extra = None
    given = (0, 0)
    if extra is not None:
        # Held until then even once every reservation is given back (the next write is near).
        given = (extra[0], extra[1])
        files, size = files + extra[0], size + extra[1]
        first = now if first is None else first
        last = extra[2] if last is None else max(last, extra[2])
    held = (
        None
        if first is None or last is None or (files == 0 and size == 0)
        else HeldRoom(files, size, first, last)
    )
    before = _STORED_HELD.get(key)
    after = (0, 0, 0.0) if held is None else (held.file_count, held.total_bytes, held.last_at)
    # Until this update is stored, the row holds the room stored before or this, the lesser.
    _STORED_HELD[key] = (
        (holder, 0, 0, 0.0)
        if before is None or before[0] != holder
        else (
            holder,
            min(before[1], after[0]),
            min(before[2], after[1]),
            min(before[3], after[2]),
        )
    )
    seq = ledger.next_seq()
    _STORED_SEQ[key] = seq
    unkept = _UNKEPT_AT.get(key)
    counted = (
        CountedFigures(
            cached.started_wall,
            max(cached.started_wall, cached.finished_wall),
            cached.file_count,
            cached.total_bytes,
            ledger.by,
        )
        if cached.own_count
        and cached.started_wall > 0
        and (unkept is None or cached.started_wall > unkept)
        else None
    )
    return LedgerUpdate(
        key, counted, held, seq, ledger.token, given if held is not None else (0, 0)
    )


def _store_figures(
    key: str, *, wait: bool = False, credit: tuple[int, int, int] | None = None
) -> None:
    """0.9.7: store this program's figures of ``key`` (``wait``: now, raising
    ``RecoveryLedgerError`` when that fails, ``RecoveryLedgerNotWriting`` when this program is
    not writing, ``RecoveryLedgerClosing`` when it is closing; else on the ledger's background
    writer, which stores only while this program writes)."""

    ledger = _ledger()
    if ledger is None:
        return
    with _USAGE_CACHE_LOCK:
        cached = _USAGE_CACHE.get(key)
        if cached is None:
            return
        update = _ledger_update(key, cached, ledger, credit=credit)
    try:
        stored = ledger.write(update, wait=wait)
    except Exception:
        with _USAGE_CACHE_LOCK:
            _STORED_HELD.pop(key, None)
        raise
    if stored and wait:
        with _USAGE_CACHE_LOCK:
            # Stored now: known held, unless an update made since may lower it when stored.
            if _STORED_SEQ.get(key) == update.seq:
                held = update.held
                holder = _holder(ledger)
                _STORED_HELD[key] = (
                    (holder, 0, 0, 0.0)
                    if held is None
                    else (holder, held.file_count, held.total_bytes, held.last_at)
                )


def _holder(ledger: RecoveryLedger) -> str:
    """0.9.7: whose room ``_STORED_HELD`` and ``_CREDIT_HELD`` know stored: this program's ledger,
    since it last gave back the room it held beyond its writes (review fix)."""

    return f"{ledger.token}:{ledger.given_back}"


def _room_is_stored(key: str, ledger: RecoveryLedger, newest: float) -> bool:
    """0.9.7: whether the stored figures hold this program's reservations already (under the
    lock): no more than the room known stored for its ledger (not once it gave that room back or
    is closing), and its newest reservation (made at ``newest``) not after that room ends.
    Review fix (speed): told from what it held at its last update and what it reserved since,
    without adding up every reservation."""

    stored = _STORED_HELD.get(key)
    if stored is None or stored[0] != _holder(ledger) or newest > stored[3] or ledger.closing:
        return False
    base = _OWN_AT_UPDATE.get(key)
    added = _OWN_ADDED.get(key)
    if base is None or added is None:
        return False
    return base[0] + added[0] <= stored[1] and base[1] + added[1] <= stored[2]


def _credit(
    file_count: int,
    byte_count: int,
    room: tuple[int | None, int | None] | None = None,
    *,
    writes: int = _HELD_CREDIT_WRITES,
) -> tuple[int, int]:
    """0.9.7: the room a stored reservation holds beyond itself (see ``_HELD_CREDIT_WRITES``):
    ``writes`` more writes like it, at most the check's headroom share of each limit it enforces
    (``room``; None: a limit it does not enforce). A reservation made without a check (``room``
    None) holds at most the caps."""

    if room is None:
        return (
            min(file_count * writes, _HELD_CREDIT_FILES),
            min(byte_count * writes, _HELD_CREDIT_BYTES),
        )
    files_share, bytes_share = room
    return (
        file_count * writes if files_share is None else min(file_count * writes, files_share),
        byte_count * writes if bytes_share is None else min(byte_count * writes, bytes_share),
    )


def _credit_writes(key: str, ledger: RecoveryLedger) -> int:
    """0.9.7: how many writes the next stored room holds beyond its own (see
    ``_HELD_CREDIT_GROWTH``; under no lock)."""

    with _USAGE_CACHE_LOCK:
        previous = _CREDIT_HELD.get(key)
        if previous is None or previous[3] != _holder(ledger) or previous[2] <= _wall_clock():
            return _HELD_CREDIT_WRITES
        return min(previous[4] * _HELD_CREDIT_GROWTH, _HELD_CREDIT_MAX_WRITES)


def _credit_room(
    mode: str, maximum_file_count: int, maximum_bytes: int, headroom_percent: int
) -> tuple[int | None, int | None]:
    """0.9.7 (review fix): the headroom share of each limit ``mode`` enforces (None: none)."""

    share = headroom_percent / 100.0
    return (
        int(maximum_file_count * share) if mode in {"file_count", "both"} else None,
        int(maximum_bytes * share) if mode in {"disk_space", "both"} else None,
    )


def _unsaved_message(error: BaseException) -> str:
    from beatneat.application.recovery_ledger import (
        RecoveryLedgerClosing,
        RecoveryLedgerNotWriting,
    )

    if isinstance(error, RecoveryLedgerClosing):
        return str(error)
    if isinstance(error, RecoveryLedgerNotWriting):
        return (
            "This program is not writing now (another BeatNeat program holds writing, or this "
            "one is still getting ready to write), so the recovery folder's figures "
            "could not count this write and it was not started. Try again in a moment."
        )
    return (
        "The recovery folder's figures could not be saved just now (the database did not "
        "answer), so this write was not started. Try again."
    )


def _not_counted(key: str, *, required: bool = True) -> None:
    """0.9.7: a write is let through without its room stored (the limits are off in the window,
    every check counts the folder itself, no figures here, or storing failed): the stored
    figures stop counting as complete (no count that began before now is read or stored again).

    Review fixes: while this program writes, ``required`` (a write that has not started) stores
    the mark first and raises a transient :class:`RecoveryCapacityError` when the database did
    not answer: the write must not start. A program that does not write keeps the mark in memory
    until it takes writing, as in 0.9.6 (nothing is refused); one that is closing refuses
    (``required``) or logs it. Otherwise a mark that cannot be stored now waits on the ledger's
    background writer."""

    now = _wall_clock()
    with _USAGE_CACHE_LOCK:
        _UNKEPT_AT[key] = max(now, _UNKEPT_AT.get(key, now))
    ledger = _ledger()
    if ledger is None:
        return
    try:
        ledger.not_counted(key, at=now, required=required)
    except Exception as error:
        raise RecoveryCapacityError(_unsaved_message(error), transient=True) from error


def recovery_disk_space(root: Path) -> tuple[int, int]:
    """``(total, free)`` bytes of the disk holding ``root`` (one call; no walk; 0.7.74)."""

    disk = _disk_usage(root)
    return disk.total, disk.free


def evaluate_recovery_capacity(
    measurement: RecoveryUsageMeasurement,
    *,
    mode: RecoveryLimitMode,
    maximum_file_count: int,
    maximum_bytes: int,
    planned_file_count: int,
    planned_bytes: int,
    minimum_free_percent: int = 5,
    proposal_share_percent: int | None = None,
    limit_sizing: str = "manual",
) -> RecoveryCapacityAssessment:
    """Judge one prospective action against an earlier measurement (no I/O; 0.7.74).

    The caller decides whether the measurement may still be relied on; the desktop shows it
    and refuses early only from a provably current one, while every write still checks the
    folder itself (``assess_recovery_capacity``) before it changes anything.
    """

    _validate(
        mode,
        maximum_file_count,
        maximum_bytes,
        planned_file_count,
        planned_bytes,
        minimum_free_percent,
        proposal_share_percent,
        limit_sizing,
    )
    return _assessment(
        current_file_count=measurement.file_count,
        current_bytes=measurement.total_bytes,
        disk_total=measurement.disk_total_bytes,
        disk_free=measurement.disk_free_bytes,
        mode=mode,
        maximum_file_count=maximum_file_count,
        maximum_bytes=maximum_bytes,
        planned_file_count=planned_file_count,
        planned_bytes=planned_bytes,
        minimum_free_percent=minimum_free_percent,
        proposal_share_percent=proposal_share_percent,
        limit_sizing=limit_sizing,
        volume=measurement.volume or recovery_volume_label(measurement.root_key),
        volume_kind=measurement.volume_kind,
    )


def _timed_check[**P, R](function: Callable[P, R]) -> Callable[P, R]:
    """0.7.94 (part A, F9): a capacity check's time counts as the batch's ``recovery_wait``
    (``application/phase_timing``)."""

    @functools.wraps(function)
    def call(*args: P.args, **kwargs: P.kwargs) -> R:
        with phase_timing.phase("recovery_wait", "recovery capacity check"):
            return function(*args, **kwargs)

    return call


@_timed_check
def assess_recovery_capacity(
    root: Path,
    *,
    mode: RecoveryLimitMode,
    maximum_file_count: int,
    maximum_bytes: int,
    planned_file_count: int,
    planned_bytes: int,
    minimum_free_percent: int = 5,
    usage_cache_seconds: float = 0.0,
    proposal_share_percent: int | None = None,
    limit_sizing: str = "manual",
    usage_check: str = "walk_when_stale",
    refresh_seconds: float | None = None,
    headroom_percent: int = 10,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int], None] | None = None,
    answer_from_figures: bool = False,
    journal_mark: Callable[[], tuple[int, ...]] | None = None,
    on_reserved: Callable[[int], None] | None = None,
    fresh_seconds: float | None = None,
    reserve: bool = True,
    require_room: bool = False,
    protect_free_space: bool = False,
) -> RecoveryCapacityAssessment:
    """Measure the exact recovery tree and evaluate one prospective file action.

    0.8.64: ``reserve=False`` (a preview, which writes nothing) answers without reserving: the
    write's own check reserves when it runs, so a preview declined, abandoned or followed by its
    write is never counted beside it.

    0.8.63: ``journal_mark`` (the desktop's): a walk this check starts keeps the journals' mark
    taken before it began, so Settings' measurement stands on that walk instead of walking again.
    It decides nothing here. ``on_reserved`` hears the order of the reservation an allowed check
    makes (:func:`release_recovery_reservation` gives it back); ``fresh_seconds`` shortens how
    long the figures answer without the headroom (the re-check just before a confirmed write).

    0.8.62: ``answer_from_figures`` (the desktop's checks before a write) never walks the folder
    on the caller's thread. With the limits disabled it reads only the disk's free space. Under
    ``walk_when_stale`` and ``background_refresh`` the last walk's figures answer up to
    :data:`FIGURES_ANSWER_MAX_SECONDS` old (beyond the refresh interval only with the headroom,
    counting every write allowed since) while a background walk refreshes them; a check without
    figures, or near a limit, waits for that background walk (``cancelled`` ends the wait, not
    the walk; ``progress`` hears its folders). ``walk_every_check`` keeps its walk per check.

    0.8.61: a walk (or a wait for another caller's walk) stops with
    :class:`RecoveryUsageCancelled` once ``cancelled()`` is true, and reports the folders walked
    so far to ``progress``.

    0.7.93 (F1, ``recovery_usage_check``): ``walk_when_stale`` reuses a walk at most
    ``usage_cache_seconds`` old (counted from the walk's end); ``walk_every_check`` walks every
    time (no reuse); ``background_refresh`` reuses a walk at most ``refresh_seconds`` old as
    ``walk_when_stale`` does, and an older one (up to the hard maximum age, ``max(4 x refresh,
    60 min)``) only while this action, plus everything allowed since the walk began, stays
    ``headroom_percent`` below every limit that applies, while a background walk refreshes the
    figures. A check near a limit, one without figures, one past the hard maximum age and every
    refusal are decided by a fresh walk, as before.

    ``usage_cache_seconds`` lets a batch caller reuse a recent tree measurement instead of
    re-walking a large (often network) recovery location for every file. The root's link
    check and the disk free-space measurement always run live; 0 disables reuse. Since 0.7.74
    a reused measurement allows an action only when the walk's figures plus everything allowed
    since the walk began plus this action stay within the limits; otherwise (and before any
    refusal) the folder is walked again and the exact figures decide. The figures reported
    stay the walk's, so a preview and its execution see the same numbers.

    0.7.88 (part A): ``proposal_share_percent`` adds the limit proposed from the volume (see
    ``application/recovery_limit``); ``limit_sizing="follow_proposal"`` enforces it instead of
    ``maximum_bytes`` (and ``maximum_file_count`` when a count is proposed).
    """

    _validate(
        mode,
        maximum_file_count,
        maximum_bytes,
        planned_file_count,
        planned_bytes,
        minimum_free_percent,
        proposal_share_percent,
        limit_sizing,
    )
    volume = recovery_volume_label(root.absolute())
    volume_kind = (
        recovery_volume_kind(root.absolute()) if proposal_share_percent is not None else "unknown"
    )
    if isinstance(usage_cache_seconds, bool) or not 0 <= usage_cache_seconds <= 3600:
        raise ValueError("Recovery usage cache duration must be between 0 and 3600 seconds.")
    if usage_check not in RECOVERY_USAGE_CHECKS:
        raise ValueError(f"Recovery usage check is one of {', '.join(RECOVERY_USAGE_CHECKS)}.")
    if isinstance(headroom_percent, bool) or not 0 <= headroom_percent <= 90:
        raise ValueError("Recovery usage headroom must be between 0 and 90 percent.")
    cache_seconds = usage_cache_seconds
    stale_seconds = 0.0
    if usage_check == "walk_every_check":
        cache_seconds = 0.0
    elif usage_check == "background_refresh":
        interval = float(refresh_seconds if refresh_seconds is not None else usage_cache_seconds)
        if not 0 < interval <= 7200:
            raise ValueError("The recovery usage refresh interval is 1 second to 120 minutes.")
        cache_seconds = interval
        stale_seconds = max(4.0 * interval, 3600.0)
    if fresh_seconds is not None and cache_seconds > 0:
        cache_seconds = min(cache_seconds, max(0.001, fresh_seconds))
    # 0.8.62: one key for every spelling of this folder (a stat, here on the caller's worker).
    learn_recovery_root(root)
    background = answer_from_figures and cache_seconds > 0
    check_started = time.monotonic()
    if background:
        stale_seconds = max(stale_seconds, FIGURES_ANSWER_MAX_SECONDS)
    if answer_from_figures and mode == "disabled":
        if reserve and (planned_file_count or planned_bytes):
            # 0.9.7: this write's room is counted nowhere: no stored count before it is read.
            _not_counted(recovery_root_key(root))
        return _assessment_without_walk(
            root,
            maximum_file_count=maximum_file_count,
            maximum_bytes=maximum_bytes,
            planned_file_count=planned_file_count,
            planned_bytes=planned_bytes,
            minimum_free_percent=minimum_free_percent,
            proposal_share_percent=proposal_share_percent,
            limit_sizing=limit_sizing,
            volume=volume,
            volume_kind=volume_kind,
        )

    def within_headroom(assessment: RecoveryCapacityAssessment) -> bool:
        """0.7.93 (F1): the projected figures stay ``headroom_percent`` below each limit the
        mode enforces."""

        if not assessment.allowed:
            return False
        share = 1.0 - headroom_percent / 100.0
        if (
            mode in {"file_count", "both"}
            and assessment.maximum_file_count is not None
            and assessment.projected_file_count > assessment.maximum_file_count * share
        ):
            return False
        return not (
            mode in {"disk_space", "both"}
            and assessment.maximum_bytes is not None
            and assessment.projected_bytes > assessment.maximum_bytes * share
        )

    fell_back = [False]

    def judge(*, refresh: bool) -> tuple[RecoveryCapacityAssessment, bool, bool]:
        """``(assessment, reused, within limits counting what was allowed since the walk)``."""

        with _check_hooks(cancelled, progress):
            usage = _measured_recovery_usage(
                root,
                cache_seconds,
                refresh=refresh,
                stale_seconds=stale_seconds,
                background=background,
                not_before=check_started,
                journal_mark=journal_mark,
            )
        disk = _disk_usage(root)

        def evaluate(extra_files: int, extra_bytes: int) -> RecoveryCapacityAssessment:
            return _assessment(
                current_file_count=usage.file_count,
                current_bytes=usage.total_bytes,
                disk_total=disk.total,
                disk_free=disk.free,
                mode=mode,
                maximum_file_count=maximum_file_count,
                maximum_bytes=maximum_bytes,
                planned_file_count=planned_file_count + extra_files,
                planned_bytes=planned_bytes + extra_bytes,
                minimum_free_percent=minimum_free_percent,
                proposal_share_percent=proposal_share_percent,
                limit_sizing=limit_sizing,
                volume=volume,
                volume_kind=volume_kind,
            )

        assessment = evaluate(0, 0)
        fell_back[0] = usage.fell_back
        if usage.stale or (require_room and usage.reused and (not refresh or usage.fell_back)):
            # A count made at startup can predate another program's copies. For a fixed
            # limit, even recent figures need headroom. Otherwise a fresh walk decides.
            counted = within_headroom(evaluate(usage.reserved_files, usage.reserved_bytes))
        else:
            counted = assessment.allowed and (
                not (usage.reserved_files or usage.reserved_bytes)
                or evaluate(usage.reserved_files, usage.reserved_bytes).allowed
            )
        return assessment, usage.reused, counted

    assessment, reused, counted = judge(refresh=False)
    if reused and not counted:
        # A refusal, or what was allowed since the walk would pass a limit: walk again.
        assessment, _reused, counted = judge(refresh=True)
    if not counted and assessment.allowed and fell_back[0]:
        # 0.8.63 (T1005 finding 6): the walk this check needed failed, and the last figures are
        # too old to allow this write this close to a limit.
        assessment = replace(
            assessment,
            allowed=False,
            message=(
                "The recovery folder could not be counted again just now (it did not answer), "
                "and its last count is too old to allow this write this close to a limit. Try "
                "again when the recovery location answers."
            ),
        )
    elif not counted and assessment.allowed:
        # Actions allowed while that walk ran may not be in it: refuse rather than guess.
        assessment = replace(
            assessment,
            allowed=False,
            message=(
                "Recovery usage changed while it was measured; the limits could not be "
                "confirmed for this action. Try again."
            ),
        )
    if (require_room and planned_bytes > assessment.disk_free_bytes) or (
        protect_free_space and assessment.low_disk_warning
    ):
        assessment = replace(assessment, allowed=False)
    if cache_seconds > 0 and assessment.allowed and reserve:
        order = _reserve(
            root,
            planned_file_count,
            planned_bytes,
            refuse_unstored=True,
            credit_room=_credit_room(mode, maximum_file_count, maximum_bytes, headroom_percent),
        )
        if order is not None and on_reserved is not None:
            on_reserved(order)
    elif assessment.allowed and reserve and (planned_file_count or planned_bytes):
        # 0.9.7: every check counts the folder itself: this write's room is counted nowhere.
        _not_counted(recovery_root_key(root))
    return assessment


def assess_recovery_capacity_for(
    settings: UserSettings,
    root: Path,
    *,
    planned_file_count: int,
    planned_bytes: int,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int], None] | None = None,
    answer_from_figures: bool = False,
    journal_mark: Callable[[], tuple[int, ...]] | None = None,
    on_reserved: Callable[[int], None] | None = None,
    fresh_seconds: float | None = None,
    reserve: bool = True,
) -> RecoveryCapacityAssessment:
    """The capacity check of one write under the saved settings (0.8.20): the limits,
    and ``recovery_usage_check``'s reuse of a recent walk (``background_refresh`` answers from
    the last walk while a background walk refreshes it). The automation service and the desktop
    share it, so a desktop Apply no longer walks the whole recovery folder first. 0.8.61:
    ``cancelled`` and ``progress`` as in :func:`assess_recovery_capacity`; 0.8.62:
    ``answer_from_figures`` too (the desktop's checks); 0.8.63: ``journal_mark`` too."""

    from beatneat.application.run_capacity import run_settings

    response = settings.full_auto_recovery_response
    if response == "current":
        settings = run_settings(settings, root)
    other = (
        response == "secondary"
        and bool(settings.secondary_recovery_directory)
        and (Path(settings.secondary_recovery_directory or "") == root)
    )
    extra = {} if response == "current" else {"require_room": True, "protect_free_space": other}
    check = assess_recovery_capacity(
        root,
        mode=settings.recovery_limit_mode,
        maximum_file_count=settings.recovery_max_file_count,
        maximum_bytes=settings.recovery_max_bytes,
        planned_file_count=planned_file_count,
        planned_bytes=planned_bytes,
        minimum_free_percent=settings.recovery_min_free_percent,
        usage_cache_seconds=RECOVERY_USAGE_CACHE_SECONDS,
        usage_check="walk_every_check" if other else settings.recovery_usage_check,
        refresh_seconds=settings.recovery_usage_refresh_minutes * 60.0,
        headroom_percent=settings.recovery_usage_headroom_percent,
        # 0.7.88 (part A): the limit proposed from the volume (named in a refusal; the
        # enforced limit with recovery_limit_sizing follow_proposal).
        proposal_share_percent=settings.recovery_limit_proposal_share_percent,
        limit_sizing=settings.recovery_limit_sizing,
        cancelled=cancelled,
        progress=progress,
        answer_from_figures=answer_from_figures,
        journal_mark=journal_mark,
        on_reserved=on_reserved,
        fresh_seconds=fresh_seconds,
        reserve=reserve,
        **extra,
    )
    if response == "current":
        return check
    from beatneat.ui import messages_write_safety as words
    from beatneat.ui.storage_sizes import storage_size

    if (
        check.allowed
        and planned_bytes <= check.disk_free_bytes
        and not (other and check.low_disk_warning)
    ):
        if response == "secondary" and not other and not reserve:
            return replace(check, message=f"{check.message} {words.ROOM_NOTICE()}")
        return check

    values = {item.name: getattr(check, item.name) for item in fields(check)}
    reason = words.ROOM_NEEDED(
        count=f"{planned_file_count:,}",
        needed=storage_size(planned_bytes),
        free=storage_size(check.disk_free_bytes),
    )
    action = {
        "pause": words.ROOM_RETRY,
        "cleanup": words.ROOM_CLEANUP,
        "secondary": words.ROOM_OTHER_FULL if other else words.ROOM_FIXED,
    }[response]
    values.update(allowed=False, message=" ".join((reason, check.message, action())))
    return FixedLimitRefusal(**values)


def _assessment_without_walk(
    root: Path,
    *,
    maximum_file_count: int,
    maximum_bytes: int,
    planned_file_count: int,
    planned_bytes: int,
    minimum_free_percent: int,
    proposal_share_percent: int | None,
    limit_sizing: str,
    volume: str,
    volume_kind: str,
) -> RecoveryCapacityAssessment:
    """0.8.62: a check with the recovery limits disabled: only the disk's free space is read (no
    walk: no limit needs the folder's count). The last walk's figures, when there are any, are
    named as the folder's usage; otherwise the message says the folder was not counted."""

    if root.is_symlink() or _is_reparse(root):
        raise RecoveryCapacityError("The recovery location is a link or reparse point.")
    disk = _disk_usage(root)
    with _USAGE_CACHE_LOCK:
        cached = _USAGE_CACHE.get(recovery_root_key(root))
        figures = None if cached is None else (cached.file_count, cached.total_bytes)
    assessment = _assessment(
        current_file_count=0 if figures is None else figures[0],
        current_bytes=0 if figures is None else figures[1],
        disk_total=disk.total,
        disk_free=disk.free,
        mode="disabled",
        maximum_file_count=maximum_file_count,
        maximum_bytes=maximum_bytes,
        planned_file_count=planned_file_count,
        planned_bytes=planned_bytes,
        minimum_free_percent=minimum_free_percent,
        proposal_share_percent=proposal_share_percent,
        limit_sizing=limit_sizing,
        volume=volume,
        volume_kind=volume_kind,
    )
    if figures is not None:
        return assessment
    warning = assessment.message.partition(" Warning: ")[2]
    return replace(
        assessment,
        message="The recovery limits are off, so the recovery folder was not counted."
        + (f" Warning: {warning}" if warning else ""),
    )


@dataclass(frozen=True, slots=True)
class RecoveryLimitReport:
    """One read of the recovery folder and its volume, the limit proposed from it, the limits a
    check would enforce now and the warnings for the saved limits (0.7.88 part A).

    Read-only: nothing is reserved. ``measured`` is False when the folder or the volume could not
    be measured (``proposal`` then says why). ``reused_walk``: the folder's figures come from a
    walk at most ``usage_cache_seconds`` old (plus what writes were allowed since it began).
    """

    root: str | None
    measured: bool
    reused_walk: bool
    walk_age_seconds: float | None
    current_file_count: int | None
    current_bytes: int | None
    disk_total_bytes: int | None
    disk_free_bytes: int | None
    mode: str
    sizing: str
    share_percent: int
    minimum_free_percent: int
    maximum_bytes: int
    maximum_file_count: int
    effective_maximum_bytes: int
    effective_maximum_file_count: int
    limit_source: str
    proposal: RecoveryLimitProposal
    warnings: tuple[RecoveryLimitWarning, ...]


def measure_recovery_limit(
    root: Path | None,
    *,
    mode: RecoveryLimitMode,
    maximum_file_count: int,
    maximum_bytes: int,
    minimum_free_percent: int,
    share_percent: int,
    sizing: str,
    usage_cache_seconds: float = 600.0,
    refresh: bool = False,
) -> RecoveryLimitReport:
    """Measure (or reuse a recent walk), propose and warn (0.7.88 part A; see the class).

    A network or unreadable volume, a folder holding a link, or no folder at all gives no
    proposal, with the reason, instead of an error.
    """

    _validate(
        mode,
        maximum_file_count,
        maximum_bytes,
        0,
        0,
        minimum_free_percent,
        share_percent,
        sizing,
    )
    if isinstance(usage_cache_seconds, bool) or not 0 <= usage_cache_seconds <= 3600:
        raise ValueError("Recovery usage cache duration must be between 0 and 3600 seconds.")
    files: int | None = None
    used: int | None = None
    total: int | None = None
    free: int | None = None
    reused = False
    age: float | None = None
    if root is None:
        proposal = unavailable_recovery_proposal(
            "no_backup_directory",
            "no backup directory is configured (Settings > Backups and recovery > Backups and "
            "Undo > Backup directory).",
            share_percent=share_percent,
            minimum_free_percent=minimum_free_percent,
        )
    else:
        volume = recovery_volume_label(root.absolute())
        kind = recovery_volume_kind(root.absolute())
        where = volume or "the recovery volume"
        try:
            disk = _disk_usage(root)
        except (RecoveryCapacityError, OSError) as exc:
            proposal = unavailable_recovery_proposal(
                "volume_unreadable",
                f"the size of {where} could not be read ({exc}).",
                volume=volume,
                volume_kind=kind,
                share_percent=share_percent,
                minimum_free_percent=minimum_free_percent,
            )
        else:
            total, free = disk.total, disk.free
            try:
                usage = _report_usage(root, usage_cache_seconds, refresh=refresh)
            except (RecoveryCapacityError, OSError) as exc:
                proposal = unavailable_recovery_proposal(
                    "usage_unreadable",
                    f"the recovery folder could not be measured ({exc}).",
                    volume=volume,
                    volume_kind=kind,
                    share_percent=share_percent,
                    minimum_free_percent=minimum_free_percent,
                )
            else:
                files = usage.file_count + usage.reserved_files
                used = usage.total_bytes + usage.reserved_bytes
                reused = usage.reused
                age = round(
                    max(0.0, time.monotonic() - (usage.walk_finished or usage.walk_started)), 3
                )
                proposal = propose_recovery_limit(
                    current_bytes=used,
                    current_file_count=files,
                    disk_total_bytes=total,
                    disk_free_bytes=free,
                    minimum_free_percent=minimum_free_percent,
                    share_percent=share_percent,
                    volume=volume,
                    volume_kind=kind,
                )
    limits = effective_recovery_limits(
        proposal,
        sizing=sizing,
        maximum_bytes=maximum_bytes,
        maximum_file_count=maximum_file_count,
    )
    return RecoveryLimitReport(
        root=None if root is None else str(root),
        measured=files is not None,
        reused_walk=reused,
        walk_age_seconds=age,
        current_file_count=files,
        current_bytes=used,
        disk_total_bytes=total,
        disk_free_bytes=free,
        mode=mode,
        sizing=sizing,
        share_percent=share_percent,
        minimum_free_percent=minimum_free_percent,
        maximum_bytes=maximum_bytes,
        maximum_file_count=maximum_file_count,
        effective_maximum_bytes=limits.maximum_bytes,
        effective_maximum_file_count=limits.maximum_file_count,
        limit_source=limits.bytes_source,
        proposal=proposal,
        warnings=recovery_limit_warnings(
            proposal,
            mode=mode,
            sizing=sizing,
            maximum_bytes=maximum_bytes,
            maximum_file_count=maximum_file_count,
        ),
    )


def _validate(
    mode: str,
    maximum_file_count: int,
    maximum_bytes: int,
    planned_file_count: int,
    planned_bytes: int,
    minimum_free_percent: int,
    proposal_share_percent: int | None = None,
    limit_sizing: str = "manual",
) -> None:
    if mode not in {"disabled", "file_count", "disk_space", "both"}:
        raise ValueError("Unknown recovery capacity limit mode.")
    _positive_int(maximum_file_count, "Maximum recovery file count")
    _positive_int(maximum_bytes, "Maximum recovery bytes")
    _nonnegative_int(planned_file_count, "Planned recovery file count")
    _nonnegative_int(planned_bytes, "Planned recovery bytes")
    if (
        isinstance(minimum_free_percent, bool)
        or not isinstance(minimum_free_percent, int)
        or not 0 <= minimum_free_percent <= 50
    ):
        raise ValueError("Minimum free disk percentage must be between 0 and 50.")
    if proposal_share_percent is not None or limit_sizing != "manual":
        validate_proposal_settings(
            50 if proposal_share_percent is None else proposal_share_percent, limit_sizing
        )


def _assessment(
    *,
    current_file_count: int,
    current_bytes: int,
    disk_total: int,
    disk_free: int,
    mode: str,
    maximum_file_count: int,
    maximum_bytes: int,
    planned_file_count: int,
    planned_bytes: int,
    minimum_free_percent: int,
    proposal_share_percent: int | None = None,
    limit_sizing: str = "manual",
    volume: str = "",
    volume_kind: str = "unknown",
) -> RecoveryCapacityAssessment:
    projected_file_count = current_file_count + planned_file_count
    projected_bytes = current_bytes + planned_bytes
    projected_disk_free_bytes = max(0, disk_free - planned_bytes)
    disk_free_percent = (disk_free / disk_total * 100.0) if disk_total else 0.0
    projected_disk_free_percent = (
        projected_disk_free_bytes / disk_total * 100.0 if disk_total else 0.0
    )
    low_disk_warning = (
        minimum_free_percent > 0 and projected_disk_free_percent < minimum_free_percent
    )
    # 0.7.88 (part A): the limit proposed from these very figures; it is the enforced limit
    # when the saved limits follow it.
    proposal = (
        None
        if proposal_share_percent is None
        else propose_recovery_limit(
            current_bytes=current_bytes,
            current_file_count=current_file_count,
            disk_total_bytes=disk_total,
            disk_free_bytes=disk_free,
            minimum_free_percent=minimum_free_percent,
            share_percent=proposal_share_percent,
            volume=volume,
            volume_kind=volume_kind,
        )
    )
    limits = effective_recovery_limits(
        proposal,
        sizing=limit_sizing,
        maximum_bytes=maximum_bytes,
        maximum_file_count=maximum_file_count,
    )
    if mode in {"file_count", "both"} and projected_file_count > limits.maximum_file_count:
        allowed = False
        message = _file_count_refusal(
            projected_file_count,
            planned_file_count=planned_file_count,
            current_file_count=current_file_count,
            limits=limits,
            proposal=proposal,
        )
    elif mode in {"disk_space", "both"} and projected_bytes > limits.maximum_bytes:
        allowed = False
        message = _disk_space_refusal(
            projected_bytes,
            planned_bytes=planned_bytes,
            current_bytes=current_bytes,
            limits=limits,
            proposal=proposal,
        )
    else:
        allowed = True
        message = (
            f"Recovery usage after this action: {projected_file_count:,} files, "
            f"{_format_bytes(projected_bytes)}."
        )
    if low_disk_warning:
        message += (
            f" Warning: the recovery disk would have {projected_disk_free_percent:.1f}% free "
            f"space, below the configured {minimum_free_percent}% threshold."
        )
    return RecoveryCapacityAssessment(
        current_file_count=current_file_count,
        current_bytes=current_bytes,
        projected_file_count=projected_file_count,
        projected_bytes=projected_bytes,
        disk_total_bytes=disk_total,
        disk_free_bytes=disk_free,
        projected_disk_free_bytes=projected_disk_free_bytes,
        disk_free_percent=disk_free_percent,
        projected_disk_free_percent=projected_disk_free_percent,
        minimum_free_percent=minimum_free_percent,
        low_disk_warning=low_disk_warning,
        allowed=allowed,
        message=message,
        planned_file_count=planned_file_count,
        planned_bytes=planned_bytes,
        maximum_file_count=limits.maximum_file_count,
        maximum_bytes=limits.maximum_bytes,
        limit_source=limits.bytes_source,
        proposal=proposal,
    )


def _disk_space_refusal(
    projected_bytes: int,
    *,
    planned_bytes: int,
    current_bytes: int,
    limits: EffectiveRecoveryLimits,
    proposal: RecoveryLimitProposal | None,
) -> str:
    """0.7.88 (part A): the refusal names the need, the limit and, when higher, the proposal."""

    following = limits.bytes_source == "proposal"
    message = (
        "The recovery disk-space limit would be exceeded "
        f"({_format_bytes(projected_bytes)} projected; "
        f"{_format_bytes(limits.maximum_bytes)} allowed"
        + (", the proposed limit it follows" if following else "")
        + ")."
    )
    if proposal is None:
        return message
    over = projected_bytes - limits.maximum_bytes
    message += (
        f" This action needs {_format_bytes(planned_bytes)} in the recovery folder, which holds "
        f"{_format_bytes(current_bytes)}: {_format_bytes(over)} more than the limit allows."
    )
    return message + " " + _proposal_hint(proposal, limits, projected_bytes)


def _file_count_refusal(
    projected_file_count: int,
    *,
    planned_file_count: int,
    current_file_count: int,
    limits: EffectiveRecoveryLimits,
    proposal: RecoveryLimitProposal | None,
) -> str:
    following = limits.file_count_source == "proposal"
    message = (
        "The recovery file-count limit would be exceeded "
        f"({projected_file_count:,} projected; {limits.maximum_file_count:,} allowed"
        + (", the proposed limit it follows" if following else "")
        + ")."
    )
    if proposal is None:
        return message
    over = projected_file_count - limits.maximum_file_count
    noun = "file" if planned_file_count == 1 else "files"
    message += (
        f" This action adds {planned_file_count:,} {noun} to the {current_file_count:,} in the "
        f"recovery folder: {over:,} more than the limit allows."
    )
    count = proposal.proposed_file_count
    if following or count is None or count <= limits.maximum_file_count:
        return message + " " + _proposal_hint(proposal, limits, None)
    return (
        message
        + f" Proposed file-count limit for this volume: {count:,} ("
        + proposal.file_count_explanation.split(": ", 1)[-1].rstrip(".")
        + "); raise Maximum recovery files in Settings > Backups and "
        "recovery > Recovery space, or let the limits follow the proposal."
    )


def _proposal_hint(
    proposal: RecoveryLimitProposal,
    limits: EffectiveRecoveryLimits,
    projected_bytes: int | None,
) -> str:
    if not proposal.available or proposal.proposed_bytes is None:
        return proposal.explanation
    if limits.bytes_source == "proposal":
        return (
            f"The limit follows the proposal: {proposal.summary}. Free space in the recovery "
            "folder (Retention, Clear all backups), raise the proposal's share or set a "
            "manual limit."
        )
    if proposal.proposed_bytes > limits.maximum_bytes:
        fits = projected_bytes is None or projected_bytes <= proposal.proposed_bytes
        return (
            f"Proposed limit for this volume: {format_limit(proposal.proposed_bytes)} "
            f"({proposal.summary.split('(', 1)[-1]}"
            + ("" if fits else ", still less than this action needs")
            + "; raise Maximum recovery space in Settings > Backups and "
            "recovery > Recovery space, or let the limit follow the proposal."
        )
    return (
        f"The limit proposed for this volume is not higher ({proposal.summary.split(': ', 1)[-1]}"
        "): free space in the recovery folder (Retention, Clear all backups) or move the backup "
        "directory to a larger volume."
    )


def _disk_usage(root: Path) -> _DiskSpace:
    disk_root = _existing_disk_root(root)
    try:
        usage = shutil.disk_usage(disk_root)
    except OSError as exc:
        raise RecoveryCapacityError(
            "Free space for the recovery disk could not be measured."
        ) from exc
    return _DiskSpace(total=usage.total, free=usage.free)


def _existing_disk_root(root: Path) -> Path:
    candidate = root.absolute()
    while not candidate.exists() and candidate.parent != candidate:
        candidate = candidate.parent
    if not candidate.exists():
        raise RecoveryCapacityError("The recovery disk is unavailable.")
    if candidate.is_symlink() or _is_reparse(candidate):
        raise RecoveryCapacityError("The recovery disk path is a link or reparse point.")
    return candidate


@dataclass(frozen=True, slots=True)
class _MeasuredUsage:
    """A walk's figures, whether they were reused, and what was allowed since the walk."""

    file_count: int
    total_bytes: int
    reused: bool
    reserved_files: int = 0
    reserved_bytes: int = 0
    walk_started: float = 0.0
    # 0.7.93 (F1): figures older than the refresh interval (within the hard maximum age) that a
    # check may use only with headroom; and when their walk ended.
    stale: bool = False
    walk_finished: float = 0.0
    # 0.8.63 (T1005 finding 6): the last walk's figures standing in for a walk that failed for no
    # fact about the folder (``_stale_fallback``): always stale, so they answer only with headroom.
    fell_back: bool = False


def _reused(
    cached: _CachedUsage, *, stale: bool = False, fell_back: bool = False
) -> _MeasuredUsage:
    reserved_files, reserved_bytes = cached.reserved()
    return _MeasuredUsage(
        cached.file_count,
        cached.total_bytes,
        True,
        reserved_files,
        reserved_bytes,
        cached.walk_started,
        stale=stale or fell_back,
        walk_finished=cached.walk_finished or cached.walk_started,
        fell_back=fell_back,
    )


def _measured_recovery_usage(
    root: Path,
    cache_seconds: float,
    *,
    refresh: bool = False,
    stale_seconds: float = 0.0,
    background: bool = False,
    not_before: float | None = None,
    journal_mark: Callable[[], tuple[int, ...]] | None = None,
) -> _MeasuredUsage:
    """The recovery folder's usage: a cached walk at most ``cache_seconds`` old (counted from
    the walk's end, 0.7.93 F1), else a walk (one per root at a time: a caller that finds a walk
    in flight waits for its figures). ``stale_seconds`` (0.7.93 F1, ``background_refresh``):
    figures older than ``cache_seconds`` but younger than this are returned ``stale`` (a check
    then needs headroom) and a background walk refreshes them; ``refresh`` always walks.

    0.8.61: the running check's ``cancelled`` (``_check_hooks``) ends the walk, or the wait for
    another caller's walk, with :class:`RecoveryUsageCancelled`; its ``progress`` hears the
    folders walked so far. 0.8.63: a walk started here keeps ``journal_mark`` (taken first)."""

    if root.is_symlink() or _is_reparse(root):
        raise RecoveryCapacityError("The recovery location is a link or reparse point.")
    if cache_seconds <= 0:
        walk_started = time.monotonic()
        phase_timing.count("recovery_walks")
        file_count, total_bytes = _recovery_usage(root)
        return _MeasuredUsage(
            file_count,
            total_bytes,
            False,
            walk_started=walk_started,
            walk_finished=time.monotonic(),
        )
    key = recovery_root_key(root)
    # 0.9.7: the stored figures (the newest count, the room the other programs hold).
    _sync_stored_figures(key, force=refresh)
    if not refresh:
        now = time.monotonic()
        with _USAGE_CACHE_LOCK:
            cached = _USAGE_CACHE.get(key)
            if cached is not None and not cached.stored and 0 <= cached.age(now) < cache_seconds:
                return _reused(cached)
            # 0.9.7: stored figures this program has not counted again are never fresh: they
            # answer only with the headroom, up to the check's maximum age.
            stale = (
                cached is not None
                and (stale_seconds > cache_seconds or (cached.stored and stale_seconds > 0))
                and 0 <= cached.age(now) < stale_seconds
            )
        if stale and cached is not None:
            # 0.7.93 (F1): stale while revalidating: the figures answer (the caller asks for
            # headroom) while a background walk refreshes them.
            start_background_walk(root, journal_mark=journal_mark)
            return _reused(cached, stale=True)
    if background:
        # 0.8.62: a desktop check never walks on its own thread: it waits for the background
        # walk (started now unless one runs), and its Cancel ends only the wait.
        return _awaited_background_walk(root, key, not_before=not_before, journal_mark=journal_mark)
    with _USAGE_CACHE_LOCK:
        in_flight = _WALKS_IN_FLIGHT.get(key)
        before = _USAGE_CACHE.get(key)
        if in_flight is None:
            in_flight = threading.Event()
            _WALKS_IN_FLIGHT[key] = in_flight
            owner = True
        else:
            owner = False
    if not owner:
        # 0.7.93: another caller walks this root now: wait for its figures (the entry its walk
        # stores), with what was reserved since. 0.8.61: in short slices, so a Stop ends the
        # wait and the other walk's folder count is this check's progress.
        phase_timing.count("recovery_walk_waits")
        _wait_for_walk(in_flight, key, *_hooks())
        with _USAGE_CACHE_LOCK:
            cached = _USAGE_CACHE.get(key)
            if cached is not None and cached is not before:
                return _reused(cached)
        return _measured_recovery_usage(root, cache_seconds, refresh=refresh)
    try:
        phase_timing.count("recovery_walks")
        return _walk_and_cache(root, key, journal_mark=journal_mark)
    except RecoveryCapacityError as error:
        fallback = _stale_fallback(key, error)
        if fallback is None:
            raise
        return fallback
    finally:
        with _USAGE_CACHE_LOCK:
            if _WALKS_IN_FLIGHT.get(key) is in_flight:
                del _WALKS_IN_FLIGHT[key]
        in_flight.set()


def _awaited_background_walk(
    root: Path,
    key: str,
    *,
    not_before: float | None = None,
    journal_mark: Callable[[], tuple[int, ...]] | None = None,
) -> _MeasuredUsage:
    """0.8.62: the figures of the background walk of ``root`` (the one in flight, else one
    started now), waited for in short slices: the running check's ``cancelled`` ends the wait
    (:class:`RecoveryUsageCancelled`) while the walk goes on and leaves its figures for the next
    check, and its ``progress`` hears the walk's folders. A walk that ends without figures (it
    failed, or a Settings measurement was cancelled) is followed by one more background walk;
    a failure is raised as the walk raised it (or the last figures answer, when they may).
    Figures of a walk that began at ``not_before`` or later (the check's own refresh, started
    while it judged the old figures) are already fresh enough.

    0.8.63: a walk its own owner stopped (the desktop's start-up count when the window closes or
    a deploy begins) is no failure of this check: the check starts the next walk itself."""

    cancelled, progress = _hooks()
    deadline = time.monotonic() + _BACKGROUND_WAIT_SECONDS
    for _attempt in range(3):
        with _USAGE_CACHE_LOCK:
            before = _USAGE_CACHE.get(key)
            in_flight = _WALKS_IN_FLIGHT.get(key)
        if (
            in_flight is None
            and before is not None
            and not_before is not None
            and before.walk_started >= not_before
        ):
            return _fresh(before)
        if in_flight is None:
            in_flight = _start_background_walk(root, key, journal_mark=journal_mark)
            if in_flight is not None:
                phase_timing.count("recovery_walks")
            else:
                with _USAGE_CACHE_LOCK:  # another caller started one meanwhile
                    in_flight = _WALKS_IN_FLIGHT.get(key)
        if in_flight is not None:
            phase_timing.count("recovery_walk_waits")
            _wait_for_walk(
                in_flight,
                key,
                cancelled,
                progress,
                timeout_seconds=max(0.0, deadline - time.monotonic()),
            )
            if not in_flight.is_set():
                raise RecoveryCapacityError(
                    "The recovery folder is still being measured; try again later.",
                    transient=True,
                )
        with _USAGE_CACHE_LOCK:
            cached = _USAGE_CACHE.get(key)
            failure = _BACKGROUND_FAILURES.get(key)
        if cached is not None and cached is not before:
            return _fresh(cached)
        if failure is not None and failure[0] is in_flight:
            error = failure[1]
            if isinstance(error, RecoveryUsageCancelled):
                continue  # 0.8.63: its owner stopped it; this check walks next
            if not isinstance(error, RecoveryCapacityError):
                raise RecoveryCapacityError(
                    "The recovery folder could not be measured: " + str(error)[:300]
                ) from error
            fallback = _stale_fallback(key, error)
            if fallback is None:
                raise error
            return fallback
    raise RecoveryCapacityError(
        "The recovery folder's measurement ended without figures; try again.", transient=True
    )


def _fresh(cached: _CachedUsage) -> _MeasuredUsage:
    """0.8.62: a walk's figures just waited for: not reused (no second walk decides), with what
    was allowed since that walk began still reserved."""

    reserved_files, reserved_bytes = cached.reserved()
    return _MeasuredUsage(
        cached.file_count,
        cached.total_bytes,
        False,
        reserved_files,
        reserved_bytes,
        cached.walk_started,
        walk_finished=cached.walk_finished or cached.walk_started,
    )


def _wait_for_walk(
    in_flight: threading.Event,
    key: str,
    cancelled: Callable[[], bool] | None,
    progress: Callable[[int], None] | None,
    *,
    timeout_seconds: float = _WALK_WAIT_SECONDS,
) -> None:
    """0.8.61: wait (at most ``timeout_seconds``) for another caller's walk of ``key``,
    looking at ``cancelled`` and reporting that walk's folder count between short slices."""

    deadline = time.monotonic() + timeout_seconds
    # 0.9.7: a check waiting here is said in ``recovery_usage_state`` ("Counting the recovery
    # folder: 12,400 files so far"), so a program that asked another for a preview can show it.
    with _USAGE_CACHE_LOCK:
        _WAITING_CHECKS[key] = _WAITING_CHECKS.get(key, 0) + 1
    try:
        while not in_flight.is_set():
            if cancelled is not None and cancelled():
                raise RecoveryUsageCancelled("The recovery usage measurement was cancelled.")
            if progress is not None:
                with _USAGE_CACHE_LOCK:
                    folders = _WALK_PROGRESS.get(key)
                if folders is not None:
                    progress(folders)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            in_flight.wait(min(_WAIT_POLL_SECONDS, remaining))
    finally:
        with _USAGE_CACHE_LOCK:
            left = _WAITING_CHECKS.get(key, 1) - 1
            if left > 0:
                _WAITING_CHECKS[key] = left
            else:
                _WAITING_CHECKS.pop(key, None)


def _waiting_status(key: str) -> str | None:
    """0.9.7: what a check waiting for a count of ``key`` says (call under the lock); None when
    none waits."""

    if not _WAITING_CHECKS.get(key):
        return None
    files = _WALK_FILES.get(key)
    if files is None:
        return "Counting the recovery folder"
    return f"Counting the recovery folder: {files:,} file{'' if files == 1 else 's'} so far"


def recovery_wait_status(root: Path) -> str | None:
    """0.9.7: "Counting the recovery folder: 12,400 files so far" while a capacity check of this
    program waits for a count of ``root``; None when none waits (no I/O)."""

    key = recovery_root_key(root)
    with _USAGE_CACHE_LOCK:
        return _waiting_status(key)


def start_background_walk(
    root: Path,
    *,
    cancelled: Callable[[], bool] | None = None,
    journal_mark: Callable[[], tuple[int, ...]] | None = None,
    in_child_process: bool = False,
) -> bool:
    """0.7.93 (F1): walk ``root`` on a daemon thread unless a walk of it is in flight (the same
    single flight as a check's walk); a failed walk keeps the old figures and is reported by
    :func:`recovery_usage_state`. True when a walk was started.

    0.8.63: ``cancelled`` stops the walk at its next folder (a walk in a child process is ended):
    a check waiting for it then starts its own. ``journal_mark`` is read before the walk begins
    and kept with its figures. ``in_child_process``: this walk runs in a child process at
    below-normal priority even where walks run in this process (the automation server's start-up
    count)."""

    key = recovery_root_key(root)
    return (
        _start_background_walk(
            root,
            key,
            cancelled=cancelled,
            journal_mark=journal_mark,
            in_child_process=in_child_process,
        )
        is not None
    )


def _start_background_walk(
    root: Path,
    key: str,
    *,
    cancelled: Callable[[], bool] | None = None,
    journal_mark: Callable[[], tuple[int, ...]] | None = None,
    in_child_process: bool = False,
) -> threading.Event | None:
    """The background walk of ``root`` under ``key``: its in-flight event, or None when a walk
    of it is already in flight (0.8.62: a check waits for exactly this event; a failure is
    recorded with it before the event is set). 0.8.63: ``cancelled`` and ``journal_mark`` as in
    :func:`start_background_walk`."""

    with _USAGE_CACHE_LOCK:
        if key in _WALKS_IN_FLIGHT:
            return None
        in_flight = threading.Event()
        _WALKS_IN_FLIGHT[key] = in_flight

    def run() -> None:
        started = time.monotonic()
        _CHILD_WALK_HERE.wanted = in_child_process
        try:
            usage = _walk_and_cache(root, key, cancelled=cancelled, journal_mark=journal_mark)
            report: dict[str, object] = {
                "ok": True,
                "file_count": usage.file_count,
                "total_bytes": usage.total_bytes,
            }
            with _USAGE_CACHE_LOCK:
                _BACKGROUND_FAILURES.pop(key, None)
        except Exception as error:  # the old figures stand; the next check tries again
            report = {"ok": False, "error": f"{type(error).__name__}: {error}"[:500]}
            if isinstance(error, RecoveryUsageCancelled):
                # 0.8.63: stopped by its owner (closing, a drain, a deploy), said in plain words.
                report.update(stopped=True, status=stopped_text(getattr(cancelled, "reason", None)))
            with _USAGE_CACHE_LOCK:
                _BACKGROUND_FAILURES[key] = (in_flight, error)
        finally:
            with _USAGE_CACHE_LOCK:
                if _WALKS_IN_FLIGHT.get(key) is in_flight:
                    del _WALKS_IN_FLIGHT[key]
            in_flight.set()
        report.update(seconds=round(time.monotonic() - started, 3), finished=time.monotonic())
        with _USAGE_CACHE_LOCK:
            _BACKGROUND_WALKS[key] = report

    threading.Thread(target=run, name="mp3-cleaner-recovery-walk", daemon=True).start()
    return in_flight


def warm_recovery_usage(
    root: Path,
    *,
    refresh_seconds: float,
    cancelled: Callable[[], bool] | None = None,
    journal_mark: Callable[[], tuple[int, ...]] | None = None,
    in_child_process: bool = False,
) -> dict[str, object]:
    """0.7.96 part C: start a background walk of ``root`` (F1's single
    flight) when its figures are missing or at least ``refresh_seconds`` old, so the first write
    of a job after an idle hour reads the walk's figures instead of waiting for a whole walk
    (a measured walk took 69.8 s). Nothing is started for a missing folder or a link.
    0.8.63: ``cancelled``, ``journal_mark`` and ``in_child_process`` as in
    :func:`start_background_walk`. 0.9.7: the stored figures are read first, and figures read
    from the store are counted again whatever their age (``reason`` ``stored``)."""

    key = learn_recovery_root(root)  # 0.8.62: any spelling of the folder shares its walk
    # 0.9.7: the stored figures answer while the folder is counted again (always, after a start).
    _sync_stored_figures(key, force=True)
    now = time.monotonic()
    with _USAGE_CACHE_LOCK:
        cached = _USAGE_CACHE.get(key)
        in_flight = key in _WALKS_IN_FLIGHT
    age = None if cached is None else round(cached.age(now), 1)
    if in_flight:
        return {"status": "walk_in_flight", "age_seconds": age}
    if cached is not None and not cached.stored and 0 <= cached.age(now) < refresh_seconds:
        return {"status": "fresh", "age_seconds": age}
    try:
        plain = root.is_dir() and not root.is_symlink() and not _is_reparse(root)
    except OSError:
        plain = False
    if not plain:
        return {"status": "skipped", "age_seconds": age, "reason": "not a plain folder"}
    started = (
        start_background_walk(
            root, cancelled=cancelled, journal_mark=journal_mark, in_child_process=True
        )
        if in_child_process
        else start_background_walk(root, cancelled=cancelled, journal_mark=journal_mark)
    )
    return {
        "status": "started" if started else "walk_in_flight",
        "age_seconds": age,
        "reason": "missing" if cached is None else "stored" if cached.stored else "stale",
    }


def recovery_usage_state(root: Path | None = None) -> list[dict[str, object]]:
    """0.7.93 (F1): what the capacity checks know of each recovery folder (``system.activity``):
    the figures and their age from the walk's end, what was reserved since, whether a walk runs
    now and what the last background walk did."""

    now = time.monotonic()
    wanted = None if root is None else recovery_root_key(root)
    with _USAGE_CACHE_LOCK:
        keys = sorted(
            set(_USAGE_CACHE)
            | set(_WALKS_IN_FLIGHT)
            | set(_BACKGROUND_WALKS)
            | {key for key, count in _WAITING_CHECKS.items() if count}
        )
        states: list[dict[str, object]] = []
        for key in keys:
            if wanted is not None and key != wanted:
                continue
            cached = _USAGE_CACHE.get(key)
            background = dict(_BACKGROUND_WALKS.get(key) or {})
            finished = background.pop("finished", None)
            reserved_files, reserved_bytes = (0, 0) if cached is None else cached.reserved()
            states.append(
                {
                    "root": key,
                    "file_count": None if cached is None else cached.file_count,
                    "total_bytes": None if cached is None else cached.total_bytes,
                    "age_seconds": None if cached is None else round(cached.age(now), 1),
                    "walk_seconds": None
                    if cached is None or not cached.walk_finished
                    else round(cached.walk_finished - cached.walk_started, 1),
                    "reserved_files": reserved_files,
                    "reserved_bytes": reserved_bytes,
                    # 0.9.7: figures read from the stored ones, not counted again here yet;
                    # what the other programs hold since their count (in the reserved figures);
                    # and the checks waiting for a count now, said in plain words.
                    "stored": cached is not None and cached.stored,
                    "other_programs": None
                    if cached is None
                    else {"files": cached.others[0], "bytes": cached.others[1]},
                    "waiting_checks": _WAITING_CHECKS.get(key, 0),
                    "status": _waiting_status(key),
                    "walk_in_flight": key in _WALKS_IN_FLIGHT,
                    # 0.8.63: what a walk in flight has counted so far (None before it reports).
                    "counted_so_far": (
                        None
                        if key not in _WALKS_IN_FLIGHT or key not in _WALK_PROGRESS
                        else {"folders": _WALK_PROGRESS[key], "files": _WALK_FILES.get(key)}
                    ),
                    "last_background_walk": (
                        None
                        if not background
                        else {
                            **background,
                            "ago_seconds": None
                            if not isinstance(finished, float)
                            else round(now - finished, 1),
                        }
                    ),
                }
            )
    return states


def _stale_fallback(key: str, error: RecoveryCapacityError) -> _MeasuredUsage | None:
    """0.7.93: the last walk (at most ``_STALE_FALLBACK_SECONDS`` old) plus what was reserved
    since, when a re-walk failed for no fact about the folder (a network error, an entry it
    could not inspect); None when there is none or the folder itself is refused (a link, a
    non-regular entry, the safety bound).

    0.8.63 (T1005 finding 6): the figures stand in only as stale ones: the walk was asked for
    because they could not answer as they are (too old, or near a limit), so they answer only while
    the write stays the headroom below every limit, and otherwise the check refuses. Before, they
    came back as fresh and let a write near a limit through on figures the check had just called
    too old for it."""

    message = str(error)
    if not (error.transient or "could not be inspected" in message):
        return None
    with _USAGE_CACHE_LOCK:
        cached = _USAGE_CACHE.get(key)
        if cached is None or not 0 <= cached.age(time.monotonic()) < _STALE_FALLBACK_SECONDS:
            return None
        return _reused(cached, fell_back=True)


def _walk_and_cache(
    root: Path,
    key: str,
    *,
    cancelled: Callable[[], bool] | None = None,
    journal_mark: Callable[[], tuple[int, ...]] | None = None,
) -> _MeasuredUsage:
    """Walk ``root`` and keep its figures (``cancelled``: this walk's owner's, else the running
    check's; 0.8.63: the journals' mark is read first and kept with them)."""

    mark = _mark_now(journal_mark)
    walk_started = time.monotonic()
    started_wall = _wall_clock()
    with _USAGE_CACHE_LOCK:
        walk_order = _RESERVATION_ORDER[0]
    file_count, total_bytes = _recovery_usage(root) if cancelled is None else _walk(root, cancelled)
    with _USAGE_CACHE_LOCK:
        previous = _USAGE_CACHE.get(key)
        if previous is not None and not previous.stored and previous.walk_started > walk_started:
            # 0.9.7: a count that began later is here already (another program's, read from
            # the stored figures): it stands, with what was allowed since it began.
            return _fresh(previous)
        # An action allowed while this walk ran may or may not be in its figures: keep it.
        entry = _USAGE_CACHE[key] = _counted_entry(
            previous,
            walk_started=walk_started,
            walk_order=walk_order,
            file_count=file_count,
            total_bytes=total_bytes,
            journal_mark=mark,
            started_wall=started_wall,
        )
        reserved_files, reserved_bytes = entry.reserved()
    _store_figures(key)
    return _MeasuredUsage(
        file_count,
        total_bytes,
        False,
        reserved_files,
        reserved_bytes,
        walk_started,
        walk_finished=entry.walk_finished,
    )


def _report_usage(root: Path, max_age_seconds: float, *, refresh: bool) -> _MeasuredUsage:
    """0.7.88 (part A): a report's usage: a capacity check's cached walk when it is at most
    ``max_age_seconds`` old (with what was reserved since), else a walk of its own that is not
    cached, so a report never changes what a later capacity check reuses."""

    if root.is_symlink() or _is_reparse(root):
        raise RecoveryCapacityError("The recovery location is a link or reparse point.")
    if not refresh and max_age_seconds > 0:
        now = time.monotonic()
        with _USAGE_CACHE_LOCK:
            cached = _USAGE_CACHE.get(recovery_root_key(root))
            if cached is not None and 0 <= cached.age(now) < max_age_seconds:
                return _reused(cached)
    walk_started = time.monotonic()
    file_count, total_bytes = _recovery_usage(root)
    return _MeasuredUsage(
        file_count,
        total_bytes,
        False,
        walk_started=walk_started,
        walk_finished=time.monotonic(),
    )


def _reserve(
    root: Path,
    file_count: int,
    byte_count: int,
    *,
    refuse_unstored: bool = False,
    credit_room: tuple[int | None, int | None] | None = None,
) -> int | None:
    """Reserve an allowed action's files and bytes; 0.8.63: its order (None: nothing reserved).

    0.9.7: the room is stored before this returns (``application/recovery_ledger``), so a
    program that starts later counts it, with more held for the next writes (``_credit``, at
    most ``credit_room``). When the room cannot be stored, the stored figures are marked as not
    counting it; when even that fails, ``refuse_unstored`` (an allowed check: its write has not
    started) gives the room back and raises a transient :class:`RecoveryCapacityError`.

    Review fixes: a program that does not write holds the room in memory only, as in 0.9.6 (no
    store, no take of the lease, no refusal: the window's Rename checks before it hands the
    rename to the server); its ledger stores it, or marks the figures, when it takes writing,
    before its writes are admitted. A program that is closing stores nothing more: its writes'
    room is refused (``refuse_unstored``) or logged, never taken as stored."""

    if file_count == 0 and byte_count == 0:
        return None
    key = recovery_root_key(root)
    ledger = _ledger()
    if ledger is not None:
        _follow_clock()
    with _USAGE_CACHE_LOCK:
        cached = _USAGE_CACHE.get(key)
        if cached is not None:
            _RESERVATION_ORDER[0] += 1
            order = _RESERVATION_ORDER[0]
            cached.reservations.append((order, file_count, byte_count))
            made = _RESERVATION_WALL[order] = _wall_clock()
            added = _OWN_ADDED.get(key)
            if added is not None:
                added[0] += file_count
                added[1] += byte_count
            # 0.9.7: within the room the stored figures already hold for this program.
            covered = ledger is None or _room_is_stored(key, ledger, made)
    if cached is None:
        # 0.9.7: nothing here to count it against: never stored as counted.
        _not_counted(key, required=refuse_unstored)
        return None
    if covered or ledger is None:
        return order
    if not ledger.closing and not ledger.writing():
        _store_figures(key)  # waits in memory until this program takes writing
        return order
    try:
        writes = _credit_writes(key, ledger)
        files, size = _credit(file_count, byte_count, credit_room, writes=writes)
        _store_figures(key, wait=True, credit=(files, size, writes))
    except Exception as error:  # the ledger's: closing, or the database did not answer
        try:
            _not_counted(key, required=refuse_unstored)
        except RecoveryCapacityError:
            release_recovery_reservation(root, order)
            raise RecoveryCapacityError(_unsaved_message(error), transient=True) from error
    return order


def release_recovery_reservation(root: Path, order: int) -> bool:
    """0.8.63: give back the reservation of an allowed check (``on_reserved``'s order) whose
    action has not run: the re-check just before a confirmed write releases its preflight's, so
    the write is not counted twice, and reserves again when it is allowed. True when found."""

    key = recovery_root_key(root)
    with _USAGE_CACHE_LOCK:
        cached = _USAGE_CACHE.get(key)
        if cached is None:
            return False
        kept = [entry for entry in cached.reservations if entry[0] != order]
        found = len(kept) != len(cached.reservations)
        cached.reservations[:] = kept
        if found and not any(entry[0] == order for entry in kept):
            _RESERVATION_WALL.pop(order, None)
    if found:
        # 0.9.7: given back: stored soon (until then the stored room is only larger).
        _store_figures(key)
    return found


def split_recovery_reservation(
    root: Path, order: int, parts: Sequence[tuple[int, int]]
) -> tuple[int, ...]:
    """0.8.63 (T1006 finding 2): replace one allowed reservation by ``parts`` (each ``(files,
    bytes)``, its own order) in one step, so each part can later be given back or kept on its
    own (an Apply that converts first: its tag backups, the converted file's original, the copy a
    put-back conversion leaves). The parts keep the reservation's place among the others (a walk
    that began before it carries them). () when the reservation is no longer there."""

    key = recovery_root_key(root)
    with _USAGE_CACHE_LOCK:
        cached = _USAGE_CACHE.get(key)
        if cached is None:
            return ()
        index = next(
            (place for place, entry in enumerate(cached.reservations) if entry[0] == order), None
        )
        if index is None:
            return ()
        first = cached.reservations[index][0]
        made = _RESERVATION_WALL.get(first)
        orders: list[int] = []
        entries: list[tuple[int, int, int]] = []
        for number, (files, size) in enumerate(parts):
            # The first part keeps the reservation's own order (a walk that began after it
            # dropped it, one that began before keeps it); the others follow it.
            if number:
                _RESERVATION_ORDER[0] += 1
            part_order = first if not number else _RESERVATION_ORDER[0]
            orders.append(part_order)
            entries.append((part_order, files, size))
            if made is not None:
                _RESERVATION_WALL[part_order] = made  # 0.9.7: when the room was first held
        cached.reservations[index : index + 1] = entries
    # 0.9.7: the parts hold what the reservation held (stored soon, should they not add up).
    _store_figures(key)
    return tuple(orders)


def reserve_recovery_space(root: Path, file_count: int, byte_count: int) -> int | None:
    """0.8.63 (T1006 finding 2): count ``file_count`` files and ``byte_count`` bytes as in the
    recovery folder from now on without a check: copies an action is about to leave there however
    the limits stand (a conversion put back moves the converted file to recovery). Its order, or
    None (no figures to count it against)."""

    return _reserve(root, file_count, byte_count)


def recovery_figures_walk(root: Path) -> tuple[float, float, tuple[int, ...] | None] | None:
    """0.8.63: when the walk behind the figures of ``root`` began and ended (``time.monotonic``)
    and the journals' mark it kept; None without figures (no I/O)."""

    with _USAGE_CACHE_LOCK:
        cached = _USAGE_CACHE.get(recovery_root_key(root))
        if cached is None:
            return None
        return cached.walk_started, cached.walk_finished or cached.walk_started, cached.journal_mark


def clear_recovery_usage_cache() -> None:
    """Forget cached tree measurements (after bulk recovery pruning or in tests). 0.8.62: and the
    spellings learned (each is looked up again once).

    0.9.7: the next check reads the stored figures, as after a restart: this program then holds
    room as a new one (``RecoveryLedger.renew_token``), so the room it stored before stays
    counted until a count that began later replaces it."""

    with _USAGE_CACHE_LOCK:
        _USAGE_CACHE.clear()
        _BACKGROUND_FAILURES.clear()
        _RESERVATION_WALL.clear()
        _UNKEPT_AT.clear()
        _STORED_HELD.clear()
        _STORED_SEQ.clear()
        _OWN_AT_UPDATE.clear()
        _OWN_ADDED.clear()
        _CREDIT_HELD.clear()
        _LAST_SYNC.clear()
        _CLOCK_OFFSET[0] = None
    with _ALIAS_LOCK:
        _ROOT_ALIASES.clear()
        _ROOT_IDENTITIES.clear()
        _LEARNED_SPELLINGS.clear()
    ledger = _ledger()
    if ledger is not None:
        ledger.renew_token()


def count_recovery_removal(
    root: Path, file_count: int, byte_count: int, *, started_wall: float
) -> None:
    """0.9.7: BeatNeat removed ``file_count`` files (``byte_count`` bytes) from the recovery
    folder ``root`` in an action that began at ``started_wall`` (``time.time()``): the stored
    count says so when it ended before then (a count that overlapped the removal may hold some
    of them and stays as it is). Only ever lower is stored; this program's own figures stay as
    they are until its next count (higher figures only wait sooner).

    Nothing is lowered for a folder at the root of its drive or share: a network share's own
    recycle bin may keep the removed files inside it."""

    ledger = _ledger()
    if ledger is None or (file_count <= 0 and byte_count <= 0):
        return
    whole = root.absolute()
    if whole.parent == whole:
        return
    ledger.removed(recovery_root_key(root), file_count, byte_count, started_at=started_wall)


def _recovery_usage(root: Path) -> tuple[int, int]:
    # 0.8.61: a check's walk stops on the check's ``cancelled`` (``_check_hooks``).
    return _walk(root, _hooks()[0])


# 0.7.93: a network error while the recovery location is walked is
# retried this many times, after these pauses (seconds), before the walk gives up.
_TRANSIENT_RETRY_DELAYS: tuple[float, ...] = (0.5, 1.0, 2.0)


def _retrying[T](call: Callable[[], T], *, sleep: Callable[[float], None] = time.sleep) -> T:
    """``call()``, retried after a transient network error (``_TRANSIENT_RETRY_DELAYS``)."""

    for delay in _TRANSIENT_RETRY_DELAYS:
        try:
            return call()
        except FileNotFoundError:
            raise
        except OSError as exc:
            if not is_transient_error(exc):
                raise
            sleep(delay)
    return call()


# 0.8.63 (T1005 finding 12): the safety bound of the walk listing on this thread
# (``_count_folder``), and how many entries its listing has charged to it.
_LISTING_BUDGET = threading.local()


def _listed(folder: Path) -> tuple[os.DirEntry[str], ...]:
    """One folder's entries. 0.8.63 (T1005 finding 12): each is charged to the running walk's
    safety bound as it is read, so an oversized folder stops at the bound instead of being read
    whole first; a listing that fails (and is retried) gives back what it charged."""

    budget: _EntryBudget | None = getattr(_LISTING_BUDGET, "budget", None)
    entries: list[os.DirEntry[str]] = []
    try:
        with os.scandir(folder) as listing:
            for entry in listing:
                if budget is not None:
                    budget.take(1)
                    _LISTING_BUDGET.charged += 1
                entries.append(entry)
    except OSError:
        if budget is not None and entries:
            budget.give_back(len(entries))
            _LISTING_BUDGET.charged -= len(entries)
        raise
    return tuple(entries)


def _entry_stat(entry: os.DirEntry[str]) -> os.stat_result:
    return entry.stat(follow_symlinks=False)


# 0.8.34 (part SB): the desktop walks recovery folders in a child process
# (``walk_recovery_folders_in_child_process``, turned on by ``launch_app``).
_CHILD_PROCESS_WALKS = [False]
# 0.8.63: a background walk asked to run in a child process (``in_child_process``), seen by the
# walk on that walk's own thread.
_CHILD_WALK_HERE = threading.local()
# How often (s) a walk in a child process looks at its caller's ``cancelled``.
_CHILD_POLL_SECONDS = 0.25
_CHILD_OUTPUT_LIMIT = 16_384
# Windows: no console window; below-normal priority (the walk waits on the network anyway).
_CREATE_NO_WINDOW = 0x08000000
_BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
RECOVERY_WALK_WORKER_COMMAND: Final = "recovery-walk-worker"


def walk_recovery_folders_in_child_process(enabled: bool = True) -> None:
    """0.8.34 (part SB): walk recovery folders in a child process of this one (the desktop).

    A walk of a large recovery folder (115,000 folders on a network share on production, about
    20 minutes) ran on a thread of the desktop process, beside its GUI thread, for the whole
    session. In a child process it shares nothing with the window's interpreter lock, a Stop or
    a closing window ends it at once (the child is ended), and its figures are exactly the same
    walk's (``recovery-walk-worker`` runs :func:`walk_here`). A child that cannot be started,
    or that ends without an answer, is replaced by the walk in this process, as before."""

    _CHILD_PROCESS_WALKS[0] = enabled


def _walk(root: Path, cancelled: Callable[[], bool] | None) -> tuple[int, int]:
    """Count the files and bytes under the recovery root (in a child process for the desktop,
    0.8.34; see :func:`walk_recovery_folders_in_child_process`).

    0.8.61: the folders listed so far go to the running check's ``progress`` (``_check_hooks``)
    and to :func:`recovery_walk_progress` (a caller waiting for this walk reports them).
    0.8.62: with the files counted so far (:func:`recovery_walk_counts`)."""

    key = recovery_root_key(root)
    progress = _hooks()[1]

    def listed(folders: int, files: int | None = None) -> None:
        with _USAGE_CACHE_LOCK:
            _WALK_PROGRESS[key] = folders
            if files is not None:
                _WALK_FILES[key] = files
        if progress is not None:
            progress(folders)

    try:
        if _CHILD_PROCESS_WALKS[0] or getattr(_CHILD_WALK_HERE, "wanted", False):
            counted = _walk_in_child_process(root, cancelled, counts=listed)
            if counted is not None:
                return counted
        return walk_here(root, cancelled, counts=listed)
    finally:
        with _USAGE_CACHE_LOCK:
            _WALK_PROGRESS.pop(key, None)
            _WALK_FILES.pop(key, None)


def _walk_worker_command(root: Path) -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, RECOVERY_WALK_WORKER_COMMAND, "--root", str(root)]
    return [sys.executable, "-m", "beatneat", RECOVERY_WALK_WORKER_COMMAND, "--root", str(root)]


def _walk_in_child_process(
    root: Path,
    cancelled: Callable[[], bool] | None,
    progress: Callable[[int], None] | None = None,
    *,
    counts: Callable[[int, int | None], None] | None = None,
) -> tuple[int, int] | None:
    """The walk of ``root`` in a child process: its counts, its refusal raised here exactly as
    the walk raises it, :class:`RecoveryUsageCancelled` once ``cancelled()`` is true (the child
    is ended), or None when the child could not run (the caller walks here). 0.8.61: the
    child's progress lines (its error output) go to ``progress``; 0.8.62: their folders and files
    to ``counts``."""

    creation_flags = (
        _CREATE_NO_WINDOW | _BELOW_NORMAL_PRIORITY_CLASS if sys.platform == "win32" else 0
    )
    try:
        # A fixed program and arguments; only the recovery folder is data. Read-only.
        # Pipes, not the null device: a sandboxed host (the UI sweep) may refuse opening it.
        child = subprocess.Popen(  # nosec B603
            _walk_worker_command(root),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            creationflags=creation_flags,
        )
    except (OSError, ValueError):
        return None
    # The child's input stays open while this process waits: it ends itself when the input
    # closes (this process ended without stopping it). Both outputs are drained as they come.
    drained: dict[str, str] = {}

    def drain(name: str, stream: IO[str] | None) -> None:
        if stream is not None:
            with contextlib.suppress(OSError, ValueError):
                drained[name] = stream.read()

    def drain_progress(stream: IO[str] | None) -> None:
        # 0.8.61: "progress <folders>" lines are the walk's progress; the rest is kept.
        # 0.8.62: "progress <folders> <files>".
        if stream is None:
            return
        kept: list[str] = []
        with contextlib.suppress(OSError, ValueError):
            for line in stream:
                counted = _child_counts(line)
                if counted is None:
                    kept.append(line)
                    continue
                with contextlib.suppress(Exception):
                    if progress is not None:
                        progress(counted[0])
                    if counts is not None:
                        counts(*counted)
        drained["err"] = "".join(kept)

    readers = [
        threading.Thread(target=drain, args=("out", child.stdout), daemon=True),
        threading.Thread(target=drain_progress, args=(child.stderr,), daemon=True),
    ]
    for reader in readers:
        reader.start()
    output: str | None = None
    try:
        while True:
            try:
                child.wait(timeout=_CHILD_POLL_SECONDS)
                break
            except subprocess.TimeoutExpired:
                if cancelled is not None and cancelled():
                    raise RecoveryUsageCancelled(
                        "The recovery usage measurement was cancelled."
                    ) from None
        for reader in readers:
            reader.join(timeout=5)
        output = drained.get("out")
    finally:
        if child.poll() is None:
            with contextlib.suppress(OSError):
                child.kill()
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                child.wait(timeout=5)
        for stream in (child.stdin, child.stdout, child.stderr):
            if stream is not None:
                with contextlib.suppress(OSError):
                    stream.close()
    return _child_answer(output, child.returncode)


def _child_progress(line: str) -> int | None:
    """0.8.61: the folder count of a walk worker's progress line, else None."""

    counted = _child_counts(line)
    return None if counted is None else counted[0]


def _child_counts(line: str) -> tuple[int, int | None] | None:
    """0.8.62: ``(folders, files)`` of a walk worker's progress line ("progress 12 340"; files
    None in a line of 0.8.61's form, "progress 12"), else None."""

    if not line.startswith(_CHILD_PROGRESS_PREFIX):
        return None
    values = line[len(_CHILD_PROGRESS_PREFIX) :].split()
    if not 1 <= len(values) <= 2 or not all(value.isdigit() for value in values):
        return None
    return int(values[0]), (int(values[1]) if len(values) == 2 else None)


def _child_answer(output: str | None, returncode: int | None) -> tuple[int, int] | None:
    if returncode not in (0, 1) or not output or len(output) > _CHILD_OUTPUT_LIMIT:
        return None
    try:
        document = json.loads(output)
    except ValueError:
        return None
    if not isinstance(document, dict):
        return None
    if document.get("ok") is True:
        files, size = document.get("file_count"), document.get("total_bytes")
        if isinstance(files, int) and isinstance(size, int) and files >= 0 and size >= 0:
            return files, size
        return None
    message = document.get("error")
    if isinstance(message, str) and message:
        raise RecoveryCapacityError(message, transient=bool(document.get("transient")))
    return None


def recovery_walk_worker(
    root: Path, *, watch_input: bool = False, progress_stream: IO[str] | None = None
) -> tuple[str, int]:
    """``recovery-walk-worker --root R`` (0.8.34): walk ``root`` here and answer in one line of
    JSON, with the exit code (0: counted, 1: refused with the walk's message). ``watch_input``
    (the command): the process ends at once when its input closes, so a walk never outlives the
    desktop that asked for it. 0.8.61: ``progress_stream`` (the command's error output) gets a
    "progress <folders>" line at most every half second, the caller's progress (0.8.62:
    "progress <folders> <files>")."""

    reported = [0.0]

    def report(folders: int, files: int | None) -> None:
        now = time.monotonic()
        if progress_stream is None or now - reported[0] < _CHILD_PROGRESS_SECONDS:
            return
        reported[0] = now
        with contextlib.suppress(OSError, ValueError):
            progress_stream.write(f"{_CHILD_PROGRESS_PREFIX}{folders} {files or 0}\n")
            progress_stream.flush()

    if watch_input:

        def watch() -> None:
            with contextlib.suppress(Exception):
                sys.stdin.read()
            os._exit(3)

        threading.Thread(target=watch, name="recovery-walk-input", daemon=True).start()
    try:
        file_count, total_bytes = (
            walk_here(root, None)
            if progress_stream is None
            else walk_here(root, None, counts=report)
        )
    except RecoveryCapacityError as error:
        document: dict[str, object] = {
            "ok": False,
            "error": str(error),
            "transient": error.transient,
        }
        return json.dumps(document), 1
    return json.dumps({"ok": True, "file_count": file_count, "total_bytes": total_bytes}), 0


def walk_here(
    root: Path,
    cancelled: Callable[[], bool] | None,
    progress: Callable[[int], None] | None = None,
    *,
    counts: Callable[[int, int | None], None] | None = None,
    threads: int | None = None,
) -> tuple[int, int]:
    """Count the files and bytes under the recovery root, in this process (0.8.61: the number
    of folders listed so far goes to ``progress`` after each folder; 0.8.62: with the files
    counted so far to ``counts``).

    0.7.93: an entry or folder that vanishes between its listing and its
    stat is skipped: another writer (six tranche runs writing at once) created and removed its
    backup folder meanwhile (``FileNotFoundError``; on Windows also a folder whose delete is
    pending, which answers "access denied" or ``ERROR_DELETE_PENDING`` until it is gone). A
    transient network error is retried (``_TRANSIENT_RETRY_DELAYS``) and, when it persists,
    raised as a transient ``RecoveryCapacityError`` so the caller waits for the volume instead
    of failing the write. Any other ``OSError`` of an entry that still exists refuses, as
    before.

    0.8.63: the folders below the root are listed on up to ``threads`` lanes at a time
    (:data:`RECOVERY_WALK_THREADS` by default; 1 lists them one after another, as before). Each
    listing waits on the network, so the lanes overlap those waits; the totals are the same
    exact sums in any order, the same refusals apply (the first one found ends the walk), and
    ``progress`` and ``counts`` are called on the caller's thread after each folder. Production's
    recovery folder on the NAS (176,482 folders, warm): 274 s on one lane, about 107 s on 8."""

    if root.is_symlink() or _is_reparse(root):
        raise RecoveryCapacityError("The recovery location is a link or reparse point.")
    if not root.exists():
        return 0, 0
    if not root.is_dir():
        raise RecoveryCapacityError("The recovery location is not a directory.")
    lanes = RECOVERY_WALK_THREADS if threads is None else max(1, int(threads))
    budget = _EntryBudget()
    tally = _WalkTally(progress, counts)
    if cancelled is not None and cancelled():
        raise RecoveryUsageCancelled("The recovery usage measurement was cancelled.")
    first = _count_folder(root, root, budget)
    if first is None:
        return 0, 0  # the root was removed after it was looked at
    tally.add(first)
    if lanes == 1:
        pending = list(first.folders)
        while pending:
            if cancelled is not None and cancelled():
                raise RecoveryUsageCancelled("The recovery usage measurement was cancelled.")
            counted = _count_folder(pending.pop(), root, budget)
            if counted is not None:
                tally.add(counted)
                pending.extend(counted.folders)
        return tally.files, tally.total_bytes
    _walk_on_lanes(first.folders, root, cancelled, tally, budget, lanes)
    return tally.files, tally.total_bytes


@dataclass(slots=True)
class _FolderCount:
    """0.8.63: one listed folder of a walk: its subfolders, and its files and their bytes."""

    folders: list[Path]
    files: int = 0
    total_bytes: int = 0


class _EntryBudget:
    """0.8.63: the walk's safety bound (``_MAX_SCANNED_ENTRIES``), shared by its lanes."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._scanned = 0

    def take(self, count: int) -> None:
        with self._lock:
            self._scanned += count
            over = self._scanned > _MAX_SCANNED_ENTRIES
        if over:
            raise RecoveryCapacityError("The recovery usage scan exceeded its safety bound.")

    def give_back(self, count: int) -> None:
        """A listing that failed part-way gives back what it charged (it is read again)."""

        with self._lock:
            self._scanned = max(0, self._scanned - count)


class _WalkTally:
    """0.8.63: the walk's running totals, kept and reported on the walk's own thread."""

    def __init__(
        self,
        progress: Callable[[int], None] | None,
        counts: Callable[[int, int | None], None] | None,
    ) -> None:
        self._progress = progress
        self._counts = counts
        self.folders = 0
        self.files = 0
        self.total_bytes = 0

    def add(self, counted: _FolderCount) -> None:
        self.folders += 1
        self.files += counted.files
        self.total_bytes += counted.total_bytes
        if self._progress is not None:
            self._progress(self.folders)
        if self._counts is not None:
            self._counts(self.folders, self.files)


def _count_folder(directory: Path, root: Path, budget: _EntryBudget) -> _FolderCount | None:
    """0.8.63: list one folder of the walk (the walk's rules, unchanged since 0.7.93): its
    subfolders, files and bytes; None when it vanished meanwhile. Raises
    :class:`RecoveryCapacityError` for a link, a non-regular entry, an entry that cannot be
    inspected or the safety bound."""

    # 0.8.33: a walk of a large recovery folder runs on a background thread beside the window;
    # between folders it lets the GUI thread take the interpreter lock. 0.8.34 (part SB):
    # ``pause_for_gui`` (a busy GUI thread).
    pause_for_gui()
    try:
        _LISTING_BUDGET.budget = budget
        _LISTING_BUDGET.charged = 0
        try:
            entries = _retrying(partial(_listed, directory))
            # A listing read some other way (a test's, a wrapper's) is charged whole here.
            uncharged = len(entries) - _LISTING_BUDGET.charged
        finally:
            _LISTING_BUDGET.budget = None
        if uncharged > 0:
            budget.take(uncharged)
    except FileNotFoundError:
        return None  # removed after its parent was listed (the root: nothing to count)
    except OSError as exc:
        if directory != root and _vanished(directory, exc):
            return None  # being removed by another writer
        transient = is_transient_error(exc)
        raise RecoveryCapacityError(
            "The recovery location could not be inspected"
            + (
                f": the location is temporarily unavailable ({os_error_text(exc)})."
                if transient
                else "."
            ),
            transient=transient,
        ) from exc
    counted = _FolderCount([])
    for entry in entries:
        # 0.8.33: a long walk lets the desktop's GUI thread take the GIL (it waited up to
        # the switch interval for every Python call it made while a walk ran).
        pause_for_gui()
        try:
            entry_stat = _retrying(partial(_entry_stat, entry))
        except FileNotFoundError:
            continue  # removed after the folder was listed
        except OSError as exc:
            if _vanished(Path(entry.path), exc):
                continue  # being removed by another writer
            transient = is_transient_error(exc)
            raise RecoveryCapacityError(
                "A recovery entry could not be inspected"
                + (
                    f": the location is temporarily unavailable ({os_error_text(exc)})."
                    if transient
                    else "."
                ),
                transient=transient,
            ) from exc
        if entry.is_symlink() or bool(
            getattr(entry_stat, "st_file_attributes", 0) & _REPARSE_POINT
        ):
            raise RecoveryCapacityError("The recovery location contains a link or reparse point.")
        if stat.S_ISDIR(entry_stat.st_mode):
            counted.folders.append(Path(entry.path))
        elif stat.S_ISREG(entry_stat.st_mode):
            counted.files += 1
            counted.total_bytes += entry_stat.st_size
        else:
            raise RecoveryCapacityError("The recovery location contains a non-regular entry.")
    return counted


def _walk_on_lanes(
    folders: list[Path],
    root: Path,
    cancelled: Callable[[], bool] | None,
    tally: _WalkTally,
    budget: _EntryBudget,
    lanes: int,
) -> None:
    """0.8.63: list ``folders`` and everything below them on up to ``lanes`` daemon threads.

    This thread hands out the folders, adds up what each lane counted and looks at ``cancelled``
    between results (at least every ``_WAIT_POLL_SECONDS``). The first refusal or error a lane
    meets ends the walk: it is raised here, every lane stops before its next folder, and a
    listing still under way is left to finish on its daemon thread (its result is dropped).
    Threads start only as there is work for them, and none outlives the walk's last folder."""

    tasks: queue.SimpleQueue[Path | None] = queue.SimpleQueue()
    results: queue.SimpleQueue[tuple[_FolderCount | None, BaseException | None]] = (
        queue.SimpleQueue()
    )
    ended = threading.Event()

    def lane() -> None:
        while True:
            folder = tasks.get()
            if folder is None or ended.is_set():
                return
            try:
                results.put((_count_folder(folder, root, budget), None))
            except BaseException as error:  # raised on the walk's own thread
                results.put((None, error))

    started: list[threading.Thread] = []
    outstanding = 0
    for folder in folders:
        tasks.put(folder)
        outstanding += 1
    try:
        while outstanding:
            while len(started) < min(lanes, outstanding):
                thread = threading.Thread(
                    target=lane,
                    name=f"mp3-cleaner-recovery-walk-lane-{len(started) + 1}",
                    daemon=True,
                )
                started.append(thread)
                thread.start()
            try:
                counted, error = results.get(timeout=_WAIT_POLL_SECONDS)
            except queue.Empty:
                if cancelled is not None and cancelled():
                    raise RecoveryUsageCancelled(
                        "The recovery usage measurement was cancelled."
                    ) from None
                continue
            outstanding -= 1
            if error is not None:
                raise error
            if cancelled is not None and cancelled():
                raise RecoveryUsageCancelled("The recovery usage measurement was cancelled.")
            if counted is None:
                continue
            tally.add(counted)
            for folder in counted.folders:
                tasks.put(folder)
            outstanding += len(counted.folders)
    finally:
        ended.set()
        for _thread in started:
            tasks.put(None)


# ERROR_DELETE_PENDING: the entry is being deleted (Windows).
_DELETE_PENDING_WINERROR = 303


def _vanished(path: Path, error: OSError) -> bool:
    """0.7.93: the entry ``error`` was raised for is being (or has been) removed by another
    writer: a pending delete, or an entry no longer there when looked at again."""

    if getattr(error, "winerror", None) == _DELETE_PENDING_WINERROR:
        return True
    if not isinstance(error, PermissionError | NotADirectoryError):
        return False
    for _attempt in range(3):
        if not os.path.lexists(path):
            return True
        time.sleep(0.05)
    return not os.path.lexists(path)


def _is_reparse(path: Path) -> bool:
    try:
        value = path.stat(follow_symlinks=False)
    except OSError:
        return False
    return bool(getattr(value, "st_file_attributes", 0) & _REPARSE_POINT)


def _positive_int(value: int, label: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{label} must be a positive integer.")


def _nonnegative_int(value: int, label: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{label} must be a non-negative integer.")


def _format_bytes(value: int) -> str:
    return format_bytes(value)
