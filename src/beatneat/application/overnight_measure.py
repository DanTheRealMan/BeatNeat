"""When the overnight measurement of mood, tempo and key runs (0.8.64).

The overnight scan measures mood, tempo and key for tracks that still need them.

* ``overnight_measure``: ``off`` (the default of a new installation: it reads every file and keeps
  the processor busy for hours) or ``nightly``;
* ``overnight_measure_start`` and ``overnight_measure_end``: the local window, whole or half hours
  (02:00 to 06:30 by default); an end at or before the start ends the next morning;
* ``overnight_measure_tempo_key`` and ``overnight_measure_mood``: what is measured. Mood needs
  the optional mood models. Tempo and key measure the supported files in the nightly scope;
  the BPM and key field policies govern the tag suggestions.

**What happens.** At the window's start the process that holds the database writer (the
desktop or the automation server) continues the paused overnight runs, or starts new ones over
the Library tracks without a current measurement (``unmeasured_only``): tempo and key and mood
together, sharing the share's read lanes (``automation/tempo_key_batch.shared_read_processes``;
measured, the two together finish about a quarter sooner than one after the other). At the
window's end it pauses them at their next safe boundary, asking again at each look until a pause
is accepted; the next window continues them. A kind turned off inside the window is paused the
same way and continued when it is turned on again in the window (turning off the last kind does
not end the window); once the user continues it while it is off, it is theirs (the window's end
leaves it running, night after night while the kind stays off). A window the computer missed
(asleep, the program closed) is never made up in the day: the next window starts. A run the user
continued in the day is left running.

**The user's Pause waits for the user** (0.8.64 review T1013d): a run the user
paused (``stop_reason`` ``paused``), or one whose program ended before it reached the user's
Pause (interrupted, keeping ``pause_origin`` ``user``), is never continued by the schedule, at
this window or any later one, whichever writer sees it: only the user's own Continue carries it
on (Home and Activity say "Paused by you; Continue to let the nightly window carry on").

**Who paused a run is the run's to say** (0.8.64 review, T1013c): the schedule's Pause names its
reason, which the run keeps (``automation/runs``: ``pause_origin`` while asked, then the stop
reason ``schedule_window`` or ``schedule_disabled``), so the schedule continues only its own
pauses, a writer's way out and ended programs, never the user's Pause, and a Pause or Continue
refused or not yet reached is decided again from the run at the next look. T1013d: each Pause
and Continue names the segment it saw (and a Continue the stop reason), so one of a run that
moved on since (the user paused and continued it) is refused; a turned-off kind whose refused
Pause finds its run on a later segment is the user's (``off``: ``continued``).

**Changing hands.** When the writer changes inside a window (Take over writing, or the window
that held it closes and the server takes it back), the new writer continues at once the runs the
old one paused on its way out (``stop_reason`` ``drain`` or ``closing``, or interrupted); outside
the window they wait for the next one. The runs carry the schedule's name
(``automation/runs.SCHEDULED_BY``), so a server's restart pass never continues one in the day.

**State.** ``overnight-measure-state.json`` in the data folder (written atomically, shared by the
desktop and the server): the window last started, the writer that last acted in it, whether its
end was handled, the kinds whose pause it still has to ask for (``closing``) and the segment it
asked it for (``asked``), the kinds whose run waits for the user's Continue (``held``, as last
seen), the kinds turned off in it (``off``: ``paused`` when it was turned off, or ``continued``
by the user since), each kind's run and the window it was last started or continued in, and each
kind's last finished run (Home's suggestions to review).

This module only decides (:func:`plan`); ``automation/overnight_measure_operations`` acts.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Final, Literal

STATE_FILE_NAME: Final = "overnight-measure-state.json"
STATE_FORMAT: Final = "mp3-cleaner-overnight-measure-state-v1"
MAXIMUM_STATE_BYTES: Final = 65_536
DEFAULT_START: Final = "02:00"
DEFAULT_END: Final = "06:30"
# The measurement operations, in the order they run.
OPERATIONS: Final[Mapping[str, str]] = {
    "tempo_key": "library.tempo_key.batch.measure",
    "mood": "library.mood.batch.measure",
}
ORDER: Final = ("tempo_key", "mood")
ACTIVE: Final = frozenset({"queued", "running"})
RESUMABLE: Final = frozenset({"paused", "interrupted"})
# The schedule's name in the runs it starts (``automation/runs.SCHEDULED_BY``).
SCHEDULE_NAME: Final = "overnight_measure"
# The stop reason of the user's Pause; a drain's (``drain``) and a closing desktop's (``closing``)
# are a writer's way out.
USER_PAUSE: Final = "paused"
# T1013d: who asked a Pause of the user's (``automation/runs.USER_PAUSE_ORIGIN``), and what Home
# and Activity say of a run that waits for the user's Continue.
USER_ORIGIN: Final = "user"
USER_PAUSE_NOTE: Final = "Paused by you; Continue to let the nightly window carry on"
# 0.8.64 review (T1013c): the schedule's own Pauses, asked with this origin and kept as the run's
# stop reason (``automation/runs``): at its window's end, and for a kind turned off in it.
WINDOW_PAUSE: Final = "schedule_window"
OFF_PAUSE: Final = "schedule_disabled"
SCHEDULE_PAUSES: Final = frozenset({WINDOW_PAUSE, OFF_PAUSE})
type Kind = Literal["tempo_key", "mood"]
type Action = Literal["continue", "start", "pause"]


def clock_minutes(value: str) -> int:
    """'02:30' -> 150; a value that is not a whole or half hour raises ``ValueError``."""

    hour, _, minute = value.partition(":")
    if not (hour.isdigit() and minute in {"00", "30"} and 0 <= int(hour) <= 23):
        raise ValueError("Choose a whole or half hour such as 02:00 or 06:30.")
    return int(hour) * 60 + int(minute)


@dataclass(frozen=True, slots=True)
class OvernightSettings:
    """The window and what is measured in it (local wall-clock times)."""

    enabled: bool = False
    start: str = DEFAULT_START
    end: str = DEFAULT_END
    kinds: tuple[Kind, ...] = ("tempo_key", "mood")

    @classmethod
    def of(cls, settings: Any, *, mood_available: bool) -> OvernightSettings:
        wanted: list[Kind] = []
        if bool(getattr(settings, "overnight_measure_tempo_key", True)):
            wanted.append("tempo_key")
        if mood_available and bool(getattr(settings, "overnight_measure_mood", True)):
            wanted.append("mood")
        return cls(
            enabled=str(getattr(settings, "overnight_measure", "off")) == "nightly",
            start=str(getattr(settings, "overnight_measure_start", DEFAULT_START)),
            end=str(getattr(settings, "overnight_measure_end", DEFAULT_END)),
            kinds=tuple(wanted),
        )

    @property
    def active(self) -> bool:
        return self.enabled and bool(self.kinds) and self.length > timedelta(0)

    @property
    def length(self) -> timedelta:
        try:
            start, end = clock_minutes(self.start), clock_minutes(self.end)
        except ValueError:
            return timedelta(0)
        if start == end:
            return timedelta(0)
        return timedelta(minutes=(end - start) % (24 * 60))

    def _at(self, day: datetime, value: str) -> datetime:
        minutes = clock_minutes(value)
        return day.replace(hour=minutes // 60, minute=minutes % 60, second=0, microsecond=0)

    def window_containing(self, now: datetime) -> datetime | None:
        """The start of the window ``now`` is in (local, ``now``'s time zone), else None."""

        if self.length <= timedelta(0):
            return None
        for days in (0, 1):
            start = self._at(now - timedelta(days=days), self.start)
            if start <= now < start + self.length:
                return start
        return None

    def next_start(self, now: datetime) -> datetime | None:
        """The first window start after ``now``."""

        if self.length <= timedelta(0):
            return None
        start = self._at(now, self.start)
        return start if start > now else start + timedelta(days=1)

    def end_of(self, start: datetime) -> datetime:
        return start + self.length

    def window_of_submission(self, submitted_at: str, now: datetime) -> str | None:
        """Recover a lost start marker using the run's timestamp in the writer's zone."""
        try:
            moment = datetime.fromisoformat(submitted_at)
            if moment.tzinfo is not None:
                moment = moment.astimezone(now.tzinfo)
        except (ValueError, OverflowError):
            return None
        start = self.window_containing(moment)
        return None if start is None else _key(start)


@dataclass(frozen=True, slots=True)
class RunView:
    """What the schedule needs to know of one tracked run."""

    run_id: str
    status: str
    stop_reason: str | None = None
    # A Pause or Cancel asked for that the run has not reached yet.
    control: str | None = None
    # Who asked that Pause (``automation/runs.pause_origin_of``; None with a Pause: the user).
    origin: str | None = None
    # When a paused run paused (ISO time; None: not known).
    paused_at: str | None = None
    # T1013d: its segment (each Continue starts the next; None: not known). The schedule's Pause
    # and Continue name the one they saw.
    segment: int | None = None
    # Older run summaries can omit the count. A known zero must leave Home's pass intact.
    measured: int | None = None

    @property
    def active(self) -> bool:
        return self.status in ACTIVE

    @property
    def held_for_user(self) -> bool:
        """Paused by the user, or interrupted holding the user's Pause it never reached: the
        user's to continue, never the schedule's."""

        if self.status == "paused":
            return self.stop_reason == USER_PAUSE
        return self.status == "interrupted" and (
            self.origin == USER_ORIGIN or (self.control == "pause" and self.origin is None)
        )


@dataclass(frozen=True, slots=True)
class Step:
    action: Action
    kind: Kind
    run_id: str | None = None
    # A Pause's reason, kept on the run (:data:`WINDOW_PAUSE` or :data:`OFF_PAUSE`); not part of
    # the step's identity.
    origin: str | None = field(default=None, compare=False)
    # T1013d: the segment the schedule saw (None: not known) and, for a Continue, the stop reason
    # it saw: the run must still be there for the step to apply.
    segment: int | None = field(default=None, compare=False)
    expected: str | None = field(default=None, compare=False)


@dataclass(frozen=True, slots=True)
class Plan:
    """One decision: the steps to take now, why, and the state to record after them."""

    steps: tuple[Step, ...]
    reason: str
    state: dict[str, Any]
    window: datetime | None = None
    next_start: datetime | None = None
    changed: bool = field(default=False)


def _key(moment: datetime) -> str:
    """A window as the state names it: its local date and time, without the offset (a window
    keeps its identity when the offset changes)."""

    return moment.replace(tzinfo=None).isoformat(timespec="minutes")


def plan(
    settings: OvernightSettings,
    state: Mapping[str, Any],
    runs: Mapping[str, RunView | None],
    now: datetime,
    *,
    writer: str,
) -> Plan:
    """What the writer process does now (see the module). ``state`` is the stored state,
    ``runs`` each tracked kind's run (None: none, or it no longer exists)."""

    recorded: dict[str, Any] = {
        "window": state.get("window"),
        "writer": state.get("writer"),
        "ended": state.get("ended"),
        "held": [kind for kind in state.get("held") or () if kind in ORDER],
        # The kinds whose pause the schedule asks for until one is accepted (the window's end,
        # a kind turned off inside it).
        "closing": [kind for kind in state.get("closing") or () if kind in ORDER],
        # T1013d: the segment each of them was asked to pause in.
        "asked": {
            kind: segment
            for kind, segment in dict(state.get("asked") or {}).items()
            if kind in (state.get("closing") or ()) and type(segment) is int
        },
        # The kinds turned off inside the window: ``paused`` (the schedule paused tonight's run
        # of it) or ``continued`` (the user continued it since: theirs).
        "off": {
            kind: how
            for kind, how in dict(state.get("off") or {}).items()
            if kind in ORDER and how in {"paused", "continued"}
        },
        "runs": {
            kind: run_id
            for kind, run_id in dict(state.get("runs") or {}).items()
            if kind in ORDER and isinstance(run_id, str)
        },
        "started": {
            kind: window
            for kind, window in dict(state.get("started") or {}).items()
            if kind in ORDER and isinstance(window, str)
        },
        # Each kind's last finished pass (Home's suggestions to review come from it).
        "completed": {
            kind: run_id
            for kind, run_id in dict(state.get("completed") or {}).items()
            if kind in ORDER and isinstance(run_id, str)
        },
    }
    for kind, run in runs.items():
        if run is not None and run.status == "completed" and run.measured != 0 and kind in ORDER:
            recorded["completed"] = {**recorded["completed"], kind: run.run_id}
    following = settings.next_start(now) if settings.active else None
    # The window is the clock's, whatever is measured in it (T1013c): turning off the last kind
    # inside it pauses that kind's run like any kind turned off, and does not end the window.
    current = settings.window_containing(now) if settings.enabled else None
    if current is None:
        return _outside(settings, recorded, runs, following)
    window = _key(current)
    reason = "watching"
    if recorded["window"] != window:
        # A run the user continued while its kind was off stays theirs while the kind stays off
        # and the run lives, night after night (``off`` is kept for it).
        kept = {
            kind: how
            for kind, how in recorded["off"].items()
            if kind not in settings.kinds and _lives(runs.get(kind))
        }
        recorded.update(window=window, writer=writer, ended=None, held=[], closing=[], off=kept)
        reason = "window_start"
    elif recorded["writer"] != writer:
        recorded["writer"] = writer
        reason = "handover"
    steps: list[Step] = []
    changed = reason != "watching"
    running = False
    held: list[str] = []
    # A kind turned on again stops being paused for being off.
    closing = [kind for kind in recorded["closing"] if kind not in settings.kinds]
    if closing != recorded["closing"]:
        recorded["closing"], changed = closing, True
    changed = _moved_on(recorded, runs) or changed
    for kind in settings.kinds:
        run = runs.get(kind)
        turned_on = kind in recorded["off"]
        if turned_on:
            # Turned on again: tonight's run of it is the schedule's again.
            recorded["off"] = {
                other: how for other, how in recorded["off"].items() if other != kind
            }
            changed = True
        if run is not None and run.active:
            running = True
            if turned_on and recorded["started"].get(kind) != window:
                recorded["started"] = {**recorded["started"], kind: window}
            continue
        if run is not None and run.status in RESUMABLE:
            if run.held_for_user:
                # The user paused it (T1013d ruling: whenever that was, a window before or
                # this one): it waits for their own Continue, whichever writer sees it.
                held.append(kind)
                continue
            # The schedule's own pause (the window's end, the kind turned off), a writer's way
            # out (a drain, a closing window) or a program that ended: continued. Who paused
            # it is the run's to say, so a Continue refused or not yet seen is asked again at
            # the next look; it names the segment and stop reason seen (T1013d).
            recorded["started"] = {**recorded["started"], kind: window}
            steps.append(
                Step("continue", kind, run.run_id, segment=run.segment, expected=run.stop_reason)
            )
            changed = True
            continue
        if recorded["started"].get(kind) == window:
            # Tonight's run of this kind finished (or there was nothing to measure).
            continue
        recorded["started"] = {**recorded["started"], kind: window}
        steps.append(Step("start", kind))
        changed = True
    if held != recorded["held"]:
        recorded["held"], changed = held, True
    for kind in ORDER:
        run = runs.get(kind)
        if kind in settings.kinds or run is None or not run.active:
            continue
        if recorded["started"].get(kind) == window:
            # Turned off inside the window: tonight's run of it pauses, once (no longer tonight's
            # run, so a Continue of the user's afterwards is left running). One with a Pause or
            # Cancel asked already (the user's, a writer's way out) is not asked: that Pause
            # stays whoever's it is.
            recorded["started"] = {
                other: started for other, started in recorded["started"].items() if other != kind
            }
            recorded["off"] = {**recorded["off"], kind: "paused"}
            if run.control is None:
                recorded["closing"] = [*recorded["closing"], kind]
            changed = True
        elif (
            recorded["off"].get(kind) == "paused"
            and run.control is None
            and kind not in recorded["closing"]
        ):
            # Running again after its pause with no Pause pending: the user continued it. It is
            # theirs now; the window's end leaves it running.
            recorded["off"] = {**recorded["off"], kind: "continued"}
            changed = True
    pauses = _pauses(recorded, runs, window_end=False)
    changed = _asked(recorded, pauses) or changed
    steps.extend(pauses)
    if not steps and not running:
        reason = "held" if held else "done_tonight"
    return Plan(tuple(steps), reason, recorded, current, following, changed=changed)


def _lives(run: RunView | None) -> bool:
    return run is not None and (run.active or run.status in RESUMABLE)


def _moved_on(recorded: dict[str, Any], runs: Mapping[str, RunView | None]) -> bool:
    """T1013d: a kind whose Pause the schedule still asks for (``closing``) but whose run went
    on to another segment since it was asked, with no Pause or Cancel pending: the user paused
    and continued it meanwhile, so it is theirs (no longer asked; a kind turned off is
    ``continued``). Whether anything changed."""

    changed = False
    for kind in list(recorded["closing"]):
        run = runs.get(kind)
        asked = recorded["asked"].get(kind)
        if (
            run is None
            or not run.active
            or run.control is not None
            or asked is None
            or run.segment is None
            or run.segment == asked
        ):
            continue
        recorded["closing"] = [other for other in recorded["closing"] if other != kind]
        recorded["asked"] = {
            other: segment for other, segment in recorded["asked"].items() if other != kind
        }
        if recorded["off"].get(kind) == "paused":
            recorded["off"] = {**recorded["off"], kind: "continued"}
        changed = True
    return changed


def _asked(recorded: dict[str, Any], pauses: Sequence[Step]) -> bool:
    """Record the Pauses asked now (``closing``) and the segment of each; whether that
    changed what was recorded."""

    closing = [step.kind for step in pauses]
    asked = {step.kind: step.segment for step in pauses if step.segment is not None}
    changed = bool(closing != recorded["closing"] or asked != recorded["asked"])
    recorded["closing"], recorded["asked"] = closing, asked
    return changed


def _pauses(
    recorded: Mapping[str, Any], runs: Mapping[str, RunView | None], *, window_end: bool
) -> list[Step]:
    """A Pause for each kind in ``closing`` whose run still has to be asked: queued or
    running, with no Pause or Cancel asked for yet (one paused, finished or asked is done
    with). It names its reason: the kind turned off (:data:`OFF_PAUSE`), else the window's end
    (:data:`WINDOW_PAUSE`)."""

    steps: list[Step] = []
    for kind in ORDER:
        run = runs.get(kind)
        if kind in recorded["closing"] and run is not None and run.active and run.control is None:
            off = not window_end or recorded["off"].get(kind) == "paused"
            steps.append(
                Step(
                    "pause",
                    kind,
                    run.run_id,
                    origin=OFF_PAUSE if off else WINDOW_PAUSE,
                    segment=run.segment,
                )
            )
    return steps


def _outside(
    settings: OvernightSettings,
    recorded: dict[str, Any],
    runs: Mapping[str, RunView | None],
    following: datetime | None,
) -> Plan:
    window = recorded["window"]
    reason = "waiting" if settings.active else "off"
    if window is None:
        return Plan((), reason, recorded, None, following)
    changed = _moved_on(recorded, runs)
    if recorded["ended"] != window:
        # The window's end (or the schedule turned off inside it): pause what it runs, and the
        # Pauses it still had to ask (a turned-off kind's refused one), except a run the user
        # continued while its kind was off (theirs). Asked again at each look until a pause is
        # accepted (the look records it); a run the user continues afterwards is left running.
        recorded["ended"] = window
        for kind in ORDER:
            run = runs.get(kind)
            if (
                recorded["off"].get(kind) == "paused"
                and kind not in recorded["closing"]
                and run is not None
                and run.active
                and run.control is None
            ):
                # T1013d: running again after its accepted pause, with nothing pending: the
                # user continued it before this look. Theirs, as inside the window.
                recorded["off"] = {**recorded["off"], kind: "continued"}
        recorded["closing"] = [
            kind
            for kind in ORDER
            if kind in recorded["closing"]
            or (
                (run := runs.get(kind)) is not None
                and run.active
                and recorded["off"].get(kind) != "continued"
            )
        ]
        reason, changed = "window_end", True
    pauses = _pauses(recorded, runs, window_end=True)
    changed = _asked(recorded, pauses) or changed
    return Plan(tuple(pauses), reason, recorded, None, following, changed=changed)


def tracked_runs(state: Mapping[str, Any]) -> dict[str, str]:
    runs = state.get("runs")
    if not isinstance(runs, Mapping):
        return {}
    return {kind: run for kind, run in runs.items() if kind in ORDER and isinstance(run, str)}


class OvernightStateStore:
    """Atomic schedule state. A broken file yields no IDs. The writer checks saved runs too."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def load(self) -> dict[str, Any]:
        with self._lock:
            try:
                if self.path.stat().st_size > MAXIMUM_STATE_BYTES:
                    return {}
                document = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {}
        if not isinstance(document, dict) or document.get("format") != STATE_FORMAT:
            return {}
        return document

    def save(self, values: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            document = {**dict(values), "format": STATE_FORMAT}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            staging = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
            staging.write_text(json.dumps(document, sort_keys=True), encoding="utf-8")
            os.replace(staging, self.path)
            return document


def describe(settings: OvernightSettings) -> str:
    """The schedule in words ("Nightly 02:00 to 06:30", "Off")."""

    if not settings.enabled:
        return "Off"
    if settings.length <= timedelta(0):
        return "Off: the start and end times are the same"
    return f"Nightly {settings.start} to {settings.end}"


def kind_names(kinds: Sequence[str]) -> str:
    """'Mood, tempo and key', 'Tempo and key', 'Mood'."""

    if "tempo_key" in kinds and "mood" in kinds:
        return "Mood, tempo and key"
    if "tempo_key" in kinds:
        return "Tempo and key"
    if "mood" in kinds:
        return "Mood"
    return "Mood, tempo and key"


__all__ = [
    "ACTIVE",
    "DEFAULT_END",
    "DEFAULT_START",
    "OFF_PAUSE",
    "OPERATIONS",
    "ORDER",
    "RESUMABLE",
    "SCHEDULE_NAME",
    "SCHEDULE_PAUSES",
    "STATE_FILE_NAME",
    "USER_ORIGIN",
    "USER_PAUSE",
    "USER_PAUSE_NOTE",
    "WINDOW_PAUSE",
    "OvernightSettings",
    "OvernightStateStore",
    "Plan",
    "RunView",
    "Step",
    "clock_minutes",
    "describe",
    "kind_names",
    "plan",
    "tracked_runs",
]
