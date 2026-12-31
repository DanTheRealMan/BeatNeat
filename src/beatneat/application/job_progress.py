"""Progress against a long job's whole scope, and the estimated time left (0.8.22, 0.8.61).

Every long-running operation or tool has Start, Pause, Continue and Cancel (never "Restart"),
and shows "X of Y files done · N%" against its whole scope with an estimated time left from its
measured rate. This module is the one model the desktop jobs (``ui/window_jobs.py``), Home's
Running and next, the activity strip and the server's operation runs (``automation/runs.py``)
share. It is Qt-free and has no database.

* **The scope is counted first.** ``ScopeProgress.start`` takes the total (``None`` while it is
  still being counted: the line says "Counting… 12,400 files so far"), and ``advance`` moves the
  done count (a later total replaces a first estimate).
* **The line** (0.8.61) is "54,321 of 147,907 files done · 37%", in the job's
  own plain unit (files, groups, tracks, albums). The percentage is done ÷ total, never 100%
  before the last item is done.
* **The time left** uses up to eight recent intervals of measured work. Until three
  intervals are available, the active rate is the starting estimate. Smoothing averages
  the new estimate and the previous one counted down; an estimate more than half off is
  replaced, so an early guess never lingers. "Working out the time" lasts at most ten seconds.
  The first estimate usually needs about 3% of
  the scope or 20 items of the job's measured work are done (``ETA_MIN_FRACTION``,
  ``ETA_MIN_ITEMS``). **Paused time is left out**: ``pause`` stops the clock and ``resume``
  starts it again, so after Pause and Continue the rate goes on from the work done so far, never
  from zero. A run that continues where an earlier one paused, without knowing the earlier
  segments' time, measures its own pace (``baseline``: the items already done when it started do
  not count as fast work); with it, it estimates over the whole run (below).
* **Segments** (0.8.x unreleased, ruling ds). After Continue, the genre repair showed about 2 h
  for about 80,000 files left; it really took about 11 h: the second segment's clock was set
  against the whole run's done count, and the files the first segment wrote, which the second
  skips in seconds, counted as its pace. A continued run that knows the earlier segments' active
  time (``start(..., carried_seconds=...)``) now estimates over the whole run: (the earlier
  segments' active seconds + its own) ÷ the fraction of the whole scope done x the fraction left,
  the time between segments left out. Its done count never falls below what the earlier segments
  reached (``floor``), so an operation that goes over its finished items again neither moves the
  line back nor counts them as fast work.
* **Unknown earlier time** (0.8.x unreleased). A genre repair continued over five segments showed
  14 s right after a restart, then climbed by a second every second: its first segment had
  recorded no active time, and its clock was set against the whole run's done count. A segment
  that continues work of unknown duration (``start(..., done=N)`` without ``carried_seconds``, or
  ``rebase`` once a server run's first count arrives) estimates from its own pace: elapsed in
  this segment ÷ (done - done at its start) x what is left, and shows nothing until a few steps
  (``ETA_MIN_STEPS``, a batch each for a batched writer) have completed. **Every estimate has a
  floor**: never less than what is left ÷ the fastest pace seen this segment (``fastest_pace``,
  measured between completed steps, so a start-up or a re-walk of finished items is not a pace).
* **The words** (``progress_text``, ``time_left_text``, ``job_line``, ``run_line``): "54,321 of
  147,907 files done · 37%", "about 1 h 20 min left · done around 15:40".
  A paused job says "Paused" and what is left.
"""

from __future__ import annotations

import math
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Final

from beatneat.work_wait import WaitWatch

# 0.8.61: the time left shows once this fraction of the scope (about 3%) or
# this many items are done. Until then it says "Working out the time".
ETA_MIN_FRACTION: Final = 0.03
ETA_MIN_ITEMS: Final = 20
ESTIMATING_TEXT: Final = "Working out the time"
# The weight of a new estimate in the smoothed ETA (the rest is the previous one, counted down).
ETA_SMOOTHING: Final = 0.3
# A smoothed estimate further than this share from the new one is replaced, not blended.
ETA_SNAP: Final = 0.5
# A new estimate is blended in at most once per active second.
ETA_UPDATE_SECONDS: Final = 1.0
# 0.8.x (unreleased): a segment continuing work of unknown duration shows its estimate once this
# many steps (increases of the done count: a batch each for a batched writer) have completed.
ETA_MIN_STEPS: Final = 3
# The pace between completed steps is measured over at least this many active seconds (steps
# closer together are counted as one), for the estimate's floor.
PACE_MIN_WINDOW_SECONDS: Final = 1.0
QUIET_SECONDS: Final = 15
ESTIMATE_GRACE: Final = 10


@dataclass(frozen=True, slots=True)
class ProgressSnapshot:
    """Time and evidence for one display refresh. Reading never counts as news."""

    elapsed: int
    quiet: int
    waiting: str
    waited: int
    current: str
    retry_in: int | None = None

    @property
    def silent(self) -> bool:
        return not self.waiting and self.quiet >= QUIET_SECONDS

    @property
    def estimating(self) -> bool:
        return not self.waiting and self.elapsed < ESTIMATE_GRACE

    def detail(self) -> str:
        if self.waiting:
            note = f"{self.waiting} · {duration_text(self.waited)} waiting"
            return note if self.retry_in is None else f"{note}. Next try in {self.retry_in} s."
        if self.silent:
            return f"No news for {duration_text(self.quiet)}."
        return f"{duration_text(self.elapsed)} elapsed"


def duration_text(seconds: int) -> str:
    """Use the same nearest minute as the time-left estimate."""
    if seconds < 60:
        return "1 second" if seconds == 1 else f"{seconds} seconds"
    hours, minutes = divmod(round(seconds / 60), 60)
    if not hours:
        return f"{minutes} min"
    return f"{hours} h {minutes} min" if minutes else f"{hours} h"


def percent_of(done: int, total: int | None, *, live: bool = False) -> int | None:
    """Whole percent of ``total`` done (99 at most until every item is done); None: no total."""

    if total is None or total <= 0:
        return None
    if done >= total:
        return 99 if live else 100
    return max(0, min(99, math.floor(100 * done / total + 0.5)))


def plex_detail(message: str, done: int, total: int) -> str:
    """Keep the full service trace in the log. Display the live count and ETA only once."""
    marker = f" · {done:,}/{total:,} · ETA "
    return message.partition(marker)[0].removesuffix(" · ETA calculating")


def progress_text(done: int, total: int | None, unit: str = "files", *, live: bool = False) -> str:
    """ "54,321 of 147,907 files done · 37%", or "Counting… 12,400 files so far" while the scope
    is still being counted (0.8.61)."""

    if total is None:
        return f"Counting… {max(0, done):,} {unit} so far"
    percent = percent_of(done, total, live=live) or 0
    return f"{max(0, done):,} of {max(0, total):,} {unit} done · {percent}%"


def duration_left_text(seconds: float) -> str:
    """ "about 1 h 20 min left", "about 12 min left", "less than a minute left"."""

    if seconds < 60:
        return "less than a minute left"
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"about {minutes} min left"
    hours, minutes = divmod(minutes, 60)
    if minutes == 0:
        return f"about {hours} h left"
    return f"about {hours} h {minutes} min left"


def eta_text(seconds: float | None, *, now: datetime | None = None) -> str:
    """ "about 1 h 20 min left · done around 15:40" (local time; a weekday when not today)."""

    if seconds is None:
        return ""
    current = datetime.now().astimezone() if now is None else now
    finish = current + timedelta(seconds=max(0.0, seconds))
    clock = finish.strftime("%H:%M")
    if finish.date() != current.date():
        clock = f"{finish.strftime('%a')} {clock}"
    return f"{duration_left_text(seconds)} · done around {clock}"


def time_left_text(
    seconds: float | None, *, now: datetime | None = None, clock: bool = True
) -> str:
    """0.8.61: the time left of a running job with a counted scope: ``eta_text`` (without the
    local finish time when ``clock`` is False), or "Working out the time" until a pace is known."""

    if seconds is None:
        return ESTIMATING_TEXT
    return eta_text(seconds, now=now) if clock else duration_left_text(max(0.0, seconds))


def _count(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return max(0, int(value))


def run_line(
    done: object,
    total: object,
    *,
    unit: str = "items",
    eta_seconds: object = None,
    running: bool = True,
    live: bool | None = None,
    now: datetime | None = None,
    clock: bool = True,
) -> str:
    """0.8.61: the line of a job known only by its counts (a server run's document): "524 of
    845 files done · 62% · about 8 min left", "Counting… 12 files so far" while it counts, ""
    without counts. Only a running job shows time left or "Working out the time".
    ``clock``: with the local finish time."""

    count = _count(done)
    scope = _count(total)
    if scope is not None and scope <= 0:
        scope = None
    if count is None and scope is None:
        return ""
    if scope is None:
        return progress_text(count or 0, None, unit) if running else ""
    parts = [progress_text(count or 0, scope, unit, live=running if live is None else live)]
    if running and (count or 0) < scope:
        seconds = (
            float(eta_seconds)
            if isinstance(eta_seconds, int | float) and not isinstance(eta_seconds, bool)
            else None
        )
        parts.append(time_left_text(seconds, now=now, clock=clock))
    return " · ".join(parts)


@dataclass(slots=True)
class ScopeProgress:
    """One job's progress against its whole scope, with a smoothed ETA (see the module)."""

    clock: Callable[[], float] = time.monotonic
    total: int | None = None
    done: int = 0
    baseline: int = 0
    started: bool = False
    # 0.8.x (unreleased): the active seconds of the run's earlier segments, and the done count
    # they reached (never undercut by this segment's own count).
    carried_seconds: float = 0.0
    floor: int = 0
    # 0.8.x (unreleased): the fastest pace (items per active second) between two completed steps
    # of this segment (None until two steps), and how many steps it has completed.
    fastest_pace: float | None = None
    steps: int = 0
    mixed_stages: bool = False
    require_steady_pace: bool = False
    _last_stall: float | None = None
    _own_pace: bool = False
    _step_at: float | None = None
    _step_done: int = 0
    _active_before: float = 0.0
    _resumed_at: float | None = None
    _smoothed: float | None = None
    _smoothed_at: float = 0.0
    # A bounded window of completed intervals. Polling and a burst of callbacks
    # within one second must not give a batch more weight.
    _recent: deque[tuple[float, int]] = field(default_factory=lambda: deque(maxlen=8))
    _last_news: float = 0.0
    _waiting_at: float | None = None
    _waited: float = 0.0
    _reason: str = ""
    current: str = ""
    waits: WaitWatch = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        self.waits = WaitWatch(self.clock)

    # ---- the clock -------------------------------------------------------------------------
    def start(
        self, total: int | None, *, done: int = 0, carried_seconds: float | None = None
    ) -> None:
        """The work starts: ``total`` items (None while still counting), ``done`` already done.

        Without ``carried_seconds`` the items already done are a continued run's earlier work of
        unknown duration, which does not count towards its pace (``baseline``). With it (the
        active seconds the earlier segments took for those items) the estimate covers the whole
        run (see the module). Either way the done count never falls below ``done``.
        """

        self.total = None if total is None else max(0, int(total))
        self.started = True
        self._active_before = 0.0
        self._resumed_at = self.clock()
        self.waits = WaitWatch(self.clock)
        self._last_stall = None
        self._last_news = self._resumed_at
        self._waiting_at = None
        self._waited = 0.0
        self._reason = self.current = ""
        self.rebase(done, carried_seconds=carried_seconds)

    def rebase(self, done: int, *, carried_seconds: float | None = None) -> None:
        """What this segment builds on, once it is known, its clock running on (0.8.x
        unreleased): ``done`` items the earlier segments did, in ``carried_seconds`` of their
        active time (None: unknown, so this segment measures its own pace). A server run's clock
        starts with its segment; what it builds on is known at its first count."""

        self.done = max(0, int(done))
        self.floor = self.done
        if carried_seconds is None:
            self.baseline = self.done
            self.carried_seconds = 0.0
        else:
            self.baseline = 0
            self.carried_seconds = max(0.0, float(carried_seconds))
        # Earlier work of unknown duration: wait for a few steps of this segment's own.
        self._own_pace = carried_seconds is None and self.done > 0
        self.fastest_pace = None
        self.steps = 0
        self._step_at = None
        self._step_done = self.done
        self._smoothed = None
        self._recent.clear()

    def reset(self) -> None:
        self.total = None
        self.done = 0
        self.baseline = 0
        self.carried_seconds = 0.0
        self.floor = 0
        self.started = False
        self.fastest_pace = None
        self.steps = 0
        self.mixed_stages = False
        self._own_pace = False
        self._step_at = None
        self._step_done = 0
        self._active_before = 0.0
        self._resumed_at = None
        self._smoothed = None
        self._recent.clear()
        self._reason = self.current = ""
        self._waiting_at = None
        self._waited = 0.0

    def report(self, current: str = "") -> None:
        """A worker reported activity, possibly before a count is available."""
        self._last_news = self.clock()
        self.current = current[:500]

    def wait(self, reason: str | None) -> None:
        """Time waiting separately. Repeated polls of the same wait keep its start."""
        if (reason or "") == self._reason:
            return
        now = self.clock()
        if self._waiting_at is not None:
            self._waited += now - self._waiting_at
        if self._resumed_at is not None:
            self._active_before = self.active_seconds()
            self._resumed_at = now
        self._last_news = now
        self._reason = reason or ""
        self._waiting_at = now if reason else None

    def snapshot(self) -> ProgressSnapshot:
        now = self.clock()
        waited = 0 if self._waiting_at is None else max(0, int(now - self._waiting_at))
        observed = self.waits.current
        if observed and not self._reason:
            return ProgressSnapshot(
                int(self.active_seconds() + self._waited),
                max(0, int(now - self._last_news)),
                observed.reason,
                max(0, int(now - observed.since)),
                self.current,
                None if observed.retry is None else max(0, math.ceil(observed.retry - now)),
            )
        return ProgressSnapshot(
            int(self.active_seconds() + self._waited) + waited,
            max(0, int(now - self._last_news)),
            self._reason,
            waited,
            self.current,
        )

    @property
    def paused(self) -> bool:
        return self.started and self._resumed_at is None

    def pause(self) -> None:
        """Stop the clock: the paused time is left out of the estimate."""

        if self._resumed_at is not None:
            self._active_before = self.active_seconds()
            self._resumed_at = None

    def resume(self) -> None:
        """Start the clock again; the estimate is recomputed from the active time alone."""

        if self.started and self._resumed_at is None:
            self._resumed_at = self.clock()
            self._last_news = self._resumed_at
            self._smoothed = None

    def active_seconds(self) -> float:
        """Seconds of work so far in this segment, paused time left out."""

        end = self.clock() if self._waiting_at is None else self._waiting_at
        running = 0.0 if self._resumed_at is None else max(0.0, end - self._resumed_at)
        return self._active_before + running

    def elapsed_seconds(self) -> float:
        """Seconds of work of the whole run: the earlier segments' and this one's."""

        return self.carried_seconds + self.active_seconds()

    # ---- progress --------------------------------------------------------------------------
    def set_total(self, total: int | None) -> None:
        self.total = None if total is None else max(0, int(total))
        if self.total is not None and self.baseline > self.total:
            self.baseline = 0
        if self.total is not None and self.floor > self.total:
            self.floor = 0

    def advance(self, done: int, total: int | None = None) -> None:
        """``done`` items are done (and, when given, the scope is ``total``)."""

        if not self.started:
            self.start(total)
        if total is not None:
            if self.total is None and total >= self.done:
                self.floor = max(self.floor, self.done)
                done = max(self.done, done)
            if self.total != total:
                self._last_news = self.clock()
            self.set_total(total)
        # 0.8.x (unreleased): never below what earlier segments reached.
        before = self.done
        self.done = max(0, int(done), self.floor)
        if self.done != before:
            self._last_news = self.clock()
        if self.done < self.baseline:
            self.baseline = self.done
        if self.done > before:
            self._step(self.done)
        elif self.done < before:
            # The count went back (a new total): pace is measured from here.
            self._step_at = None
            self._step_done = self.done
            self._recent.clear()
            self._smoothed = None

    def _step(self, done: int) -> None:
        """A completed step: its pace since the last one (over ``PACE_MIN_WINDOW_SECONDS`` at
        least) may be the fastest of this segment. The first step only marks where the pace is
        measured from: what came before it (a start-up, a re-walk of finished items, a batch's
        reading) is not a pace."""

        if self._last_stall != self.waits.last_stall:
            self._last_stall = self.waits.last_stall
            self._recent.clear()
            self._step_at = None
            self._smoothed = self.fastest_pace = None
            self.steps = 0
        self.steps += 1
        now = self.active_seconds()
        if self._step_at is None:
            self._step_at = now
            self._step_done = done
            return
        window = now - self._step_at
        if window < PACE_MIN_WINDOW_SECONDS:
            return
        pace = (done - self._step_done) / window
        if window > 60:
            # Sparse samples (e.g. restored checkpoints minutes apart) cannot
            # describe the recent rate. Keep the established pace as a fallback.
            self._recent.clear()
        else:
            self._recent.append((window, done - self._step_done))
        if pace > 0 and (self.fastest_pace is None or pace > self.fastest_pace):
            self.fastest_pace = pace
        self._step_at = now
        self._step_done = done

    def least_seconds(self) -> float:
        """The floor of every estimate: what is left ÷ the fastest pace seen this segment (0
        until a pace is known)."""

        if self.fastest_pace is None or self.fastest_pace <= 0 or self.total is None:
            return 0.0
        return max(0, self.total - self.done) / self.fastest_pace

    @property
    def percent(self) -> int | None:
        return percent_of(self.done, self.total)

    def fraction(self) -> float | None:
        """The fraction of this run's own share of the scope that is done (its pace)."""

        if self.total is None or self.total <= 0:
            return None
        remaining_at_start = self.total - self.baseline
        if remaining_at_start <= 0:
            return 1.0
        return max(0.0, min(1.0, (self.done - self.baseline) / remaining_at_start))

    def eta_seconds(self) -> float | None:
        """Seconds left: active elapsed ÷ fraction done x fraction left (what is left ÷ the
        measured rate), smoothed, and never less than ``least_seconds``. Return None
        until about 3% of the scope or 20 items of this run's measured work are done (and,
        continuing work of unknown duration, ``ETA_MIN_STEPS`` steps), or while paused or
        counting."""

        fraction = self.fraction()
        if fraction is None or self.paused or not self.started:
            return None
        if self._reason or self.waits.current or self.snapshot().silent:
            return None
        if self.total is not None and self.done >= self.total:
            return 0.0
        if self._last_stall != self.waits.last_stall:
            return None
        if self._last_stall is not None and (not self._recent or self.steps < ETA_MIN_STEPS):
            return None
        if self.mixed_stages or (
            self._step_at is not None and self.active_seconds() - self._step_at >= 10
        ):
            return None
        elapsed = self.elapsed_seconds()
        if self.done <= self.baseline or fraction <= 0.0 or elapsed <= 0.0:
            return None
        if fraction < ETA_MIN_FRACTION and self.done - self.baseline < ETA_MIN_ITEMS:
            return None
        if self._own_pace and self.steps < ETA_MIN_STEPS:
            return None
        least = self.least_seconds()
        raw = max(elapsed / fraction * (1.0 - fraction), least)
        if self.require_steady_pace and self.total is not None:
            # A tool can spend its first batch counting earlier work. Use only completed
            # intervals after startup, and withdraw the estimate on a change of pace.
            recent = list(self._recent)[-3:]
            rates = [n / seconds for seconds, n in recent]
            if len(rates) < 3 or max(rates) > 2 * min(rates):
                self._smoothed = None
                return None
            seconds = sum(duration for duration, _ in recent)
            items = sum(n for _, n in recent)
            raw = max((self.total - self.done) * seconds / items, least)
        elif (len(self._recent) >= 3 or self._last_stall is not None) and self.total is not None:
            # Prefer the latest completed intervals, even when earlier items
            # were much slower. Do not let an old stall dominate for a minute.
            seconds = 0.0
            items = 0
            for duration, count in reversed(self._recent):
                seconds += duration
                items += count
                if seconds >= 5:
                    break
            raw = max((self.total - self.done) * seconds / items, least)
        if self._smoothed is None:
            self._smoothed = raw
            self._smoothed_at = elapsed
            return max(0.0, raw)
        since = max(0.0, elapsed - self._smoothed_at)
        counted_down = max(0.0, self._smoothed - since)
        if since < (3.0 if len(self._recent) >= 3 else ETA_UPDATE_SECONDS):
            # Asked again within a second (several surfaces show it): the last estimate,
            # counted down, so the smoothing does not depend on how often it is read.
            return max(counted_down, least)
        if counted_down <= 0.0 or abs(raw - counted_down) > ETA_SNAP * raw:
            # Far off (an early guess, or the work changed pace): the new estimate stands.
            self._smoothed = raw
        else:
            self._smoothed = ETA_SMOOTHING * raw + (1.0 - ETA_SMOOTHING) * counted_down
        self._smoothed_at = elapsed
        return max(0.0, self._smoothed, least)

    def text(self, unit: str = "files", *, live: bool = False) -> str:
        return progress_text(self.done, self.total, unit, live=live)


def job_line(
    progress: ScopeProgress | None,
    *,
    unit: str = "files",
    state: str = "running",
    now: datetime | None = None,
) -> str:
    """The progress line a job shows: "54,321 of 147,907 files done · 37% · about 1 h 20 min
    left · done around 15:40", "Paused · … · 93,586 files left", "Pausing at the next safe point ·
    …", "Cancelling at the next safe point · …". 0.8.61: there is no Stop; a job's internal
    states "stopping" and "stopped" (a Pause that ends its work at a safe point and keeps it for
    Continue) read as pausing and paused."""

    if progress is None or not progress.started:
        return ""
    parts: list[str] = []
    word = STATE_WORDS.get(state)
    if word:
        parts.append(word)
    live = progress.snapshot()
    if live.waiting and progress.total is not None:
        parts.append(f"{progress.done:,} of {progress.total:,} {unit} done")
    else:
        parts.append(progress_text(progress.done, progress.total, unit, live=state != "finished"))
    if state in {"paused", "stopped"} and progress.total is not None:
        left = max(0, progress.total - progress.done)
        if left:
            parts.append(f"{left:,} {unit} left")
    elif (
        state in {"running", "stopping", "pausing", "cancelling"}
        and not live.waiting
        and progress.total is not None
        and progress.done < progress.total
    ):
        eta = progress.eta_seconds()
        if eta is not None or live.estimating:
            parts.append(time_left_text(eta, now=now))
    if state in {"running", "stopping", "pausing", "cancelling"}:
        parts.extend(part for part in (live.current, live.detail()) if part)
    return " · ".join(parts)


# 0.8.61: the words for a job's state on its line.
STATE_WORDS: Final = {
    "paused": "Paused",
    "stopped": "Paused",
    "pausing": "Pausing at the next safe point",
    "stopping": "Pausing at the next safe point",
    "cancelling": "Cancelling at the next safe point",
}


__all__ = [
    "ESTIMATING_TEXT",
    "ETA_MIN_FRACTION",
    "ETA_MIN_ITEMS",
    "ETA_MIN_STEPS",
    "ETA_SMOOTHING",
    "ETA_SNAP",
    "ETA_UPDATE_SECONDS",
    "PACE_MIN_WINDOW_SECONDS",
    "STATE_WORDS",
    "ScopeProgress",
    "duration_left_text",
    "eta_text",
    "job_line",
    "percent_of",
    "progress_text",
    "run_line",
    "time_left_text",
]
