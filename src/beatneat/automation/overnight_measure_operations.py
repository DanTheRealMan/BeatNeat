"""Carry out the overnight measurement's decisions in the process that writes (0.8.64).

``application/overnight_measure`` decides; this module looks up the tracked runs, Continues,
starts or Pauses them through the shared operation runs (a Pause names why the schedule asks it,
which the run keeps: ``schedule_window`` or ``schedule_disabled``), and keeps the schedule's
state. Whichever
process holds the database writer acts: the automation server from its monitor
(``AutomationService.start_update_scheduler``), the desktop from its own monitor
(``ui/app.start_overnight_measure``). A process that may not write does nothing.

0.8.64 review (T1013d): each look first takes for interrupted a tracked run whose owner no
longer owns it and whose work has settled (``OperationRunManager.reconcile_stale_runs``,
``automation/run_owners``). It follows interrupted runs and failed measurements to the new run
that continued them. A Pause names the segment the look saw and a Continue the segment and
stop reason, so a run that moved on since is refused (``automation/runs``).

T1013e: only the holder of the writer lease changes anything. The look takes a writer permit
(``automation/writer_permit``: the lease held and its row naming this acquisition), and every
change it makes (a run marked interrupted, a Pause, a Continue, a start) is fenced: its own
transaction first takes the write lock and finds the lease row still naming the permit's
acquisition, else it changes nothing (``OperationRunManager.fenced``). A desktop that lost the
lease changes nothing. T1013f: that includes the state file: it is saved inside a fenced
transaction (``OperationRunManager.while_writer``), never after a change was refused so, and a
start that was refused is not counted as tonight's (the next look asks again).

Each run is an ordinary ``library.tempo_key.batch.measure`` or ``library.mood.batch.measure``
over ``{"library": true, "unmeasured_only": true}``: Activity lists it with Pause, Continue and
Cancel like any measurement, it reads the files and saves database checkpoints only, and a tag
changes only through the separately previewed and confirmed writes. Its arguments name the
schedule (``automation/runs.SCHEDULED_BY``), so a restarted server leaves it paused for the
schedule instead of continuing it in the day.
"""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable, Mapping
from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING, Any, Final

from beatneat.application.overnight_measure import (
    ACTIVE,
    OPERATIONS,
    SCHEDULE_NAME,
    STATE_FILE_NAME,
    WINDOW_PAUSE,
    OvernightSettings,
    OvernightStateStore,
    RunView,
    Step,
    plan,
    tracked_runs,
)
from beatneat.automation.runs import NotWriterError
from beatneat.automation.writer_permit import WriterPermit
from beatneat.db.operation_run_repository import OperationRunRepository

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

POLL_SECONDS: Final = 60.0
SCOPE: Final[dict[str, object]] = {"library": True, "unmeasured_only": True}
# Several kinds can be settled in one look (a kind with nothing to measure moves to the next).
_MAX_PASSES: Final = 4


def mood_available() -> bool:
    """Whether the optional mood add-on is installed (its packages; the models are checked by
    the measurement itself)."""

    from beatneat.audio.mood_signal import mood_addon_available

    return mood_addon_available()


def overnight_settings(service: AutomationService) -> OvernightSettings:
    return OvernightSettings.of(service._settings(), mood_available=mood_available())


def state_store(service: AutomationService) -> OvernightStateStore:
    return OvernightStateStore(service.paths.data_dir / STATE_FILE_NAME)


# How many runs an interrupted run is followed through to the one that continues it.
_MAX_FOLLOW: Final = 8


def _view(service: AutomationService, run_id: str) -> RunView | None:
    """View the last run in the recorded continuation chain."""

    runs = service.operation_runs
    for _ in range(_MAX_FOLLOW):
        following = runs.successor(run_id)
        if following is None:
            break
        run_id = following
    try:
        # Measurement results contain summary counts. Individual tracks stay in their pages.
        document = runs.document(run_id, items_limit=0, include_result=True)
    except (KeyError, LookupError, ValueError):
        return None
    status = str(document.get("status") or "")
    reason = document.get("interrupted_reason") if status == "interrupted" else None
    stop_reason = document.get("stop_reason")
    control = document.get("control")
    origin = document.get("pause_origin")
    paused_at = document.get("paused_at")
    segment = document.get("segment")
    result = document.get("result")
    measured = result.get("measured") if isinstance(result, dict) else None
    return RunView(
        run_id,
        status,
        str(reason or stop_reason) if (reason or stop_reason) else None,
        str(control) if control else None,
        str(origin) if origin else None,
        str(paused_at) if paused_at else None,
        segment=segment if type(segment) is int else None,
        measured=measured if type(measured) is int else None,
    )


def run_views(service: AutomationService, state: Mapping[str, Any]) -> dict[str, RunView | None]:
    return {kind: _view(service, run_id) for kind, run_id in tracked_runs(state).items()}


def may_write(service: AutomationService) -> bool:
    """A server acts while it accepts writes; a desktop while its writer gate allows."""

    if service.writer_readiness is not None:
        return service._writes_accepted_for_runs()
    return service.derived_writes_gate is not None and service.derived_writes_allowed()


def _nothing_to_measure(service: AutomationService, kind: str) -> bool:
    from beatneat.automation.mood_batch import MoodBatchOperations
    from beatneat.automation.tempo_key_batch import TempoKeyBatchOperations, TempoKeyScope

    scope = TempoKeyScope.model_validate(SCOPE)
    operations = (
        MoodBatchOperations(service) if kind == "mood" else TempoKeyBatchOperations(service)
    )
    counts = operations.plan_nightly(scope)
    return int(counts.get("potential_count") or 0) == 0


class _LeaseLost(Exception):
    """T1013f: a change of the look's was refused because the lease is no longer this
    process's: the look ends there and saves nothing."""

    def __init__(self, entry: dict[str, Any]) -> None:
        super().__init__(entry.get("message"))
        self.entry = entry


def _act(
    service: AutomationService,
    step: Step,
    record: dict[str, Any],
    transport: str,
    before: Mapping[str, Any],
) -> dict[str, Any]:
    runs = dict(record.get("runs") or {})
    entry: dict[str, Any] = {"action": step.action, "kind": step.kind}
    try:
        # T1013d: the segment (and for a Continue the stop reason) the look saw, so a run that
        # moved on since is refused.
        seen: dict[str, Any] = {} if step.segment is None else {"segment": step.segment}
        if step.action == "pause" and step.run_id:
            # The run keeps why the schedule paused it (its stop reason), so only the schedule's
            # own pauses are continued by it.
            service.operation_runs.pause(step.run_id, origin=step.origin or WINDOW_PAUSE, **seen)
        elif step.action == "continue" and step.run_id:
            if seen:
                seen["stop_reasons"] = (step.expected,)
            document = service.operation_runs.resume(step.run_id, **seen)
            # Continuing an interrupted run can create a successor.
            runs[step.kind] = str(document.get("run_id") or step.run_id)
        elif step.action == "start":
            if _nothing_to_measure(service, step.kind):
                entry["outcome"] = "nothing_to_measure"
                return entry
            document = service.submit_operation_run(
                OPERATIONS[step.kind],
                {"scope": dict(SCOPE)},
                transport=transport,
                scheduled_by=SCHEDULE_NAME,
            )
            if document.get("run_id"):
                runs[step.kind] = str(document["run_id"])
        entry["outcome"] = "done"
    except ValueError as error:
        # A run another process continued or paused first, one that finished meanwhile, or a
        # measurement that cannot start (the add-on or FFmpeg missing): said, never raised.
        entry["outcome"] = "refused"
        entry["message"] = str(error)[:300]
        if step.action == "start":
            # T1013f: a start that was refused is not tonight's start: the next look asks again.
            started = {
                kind: window
                for kind, window in dict(record.get("started") or {}).items()
                if kind != step.kind
            }
            earlier = (before.get("started") or {}).get(step.kind)
            if earlier is not None:
                started[step.kind] = earlier
            record["started"] = started
        if isinstance(error, NotWriterError):
            # T1013f: the lease is another process's: the look saves nothing after this.
            raise _LeaseLost(entry) from error
    record["runs"] = runs
    return entry


def tick(
    service: AutomationService,
    *,
    now: datetime | None = None,
    transport: str = "schedule",
) -> dict[str, Any]:
    """Decide once and act (see the module). Returns what was decided and done."""

    if not may_write(service):
        return {"status": "not_writer"}
    # T1013e: the lease must be this process's in the database too, not only in its cached flag.
    permit = WriterPermit.admit(service)
    if permit is None:
        return {"status": "not_writer"}
    # T1013f: every change of the look's is checked against this acquisition (its permit).
    with service.operation_runs.fenced(permit):
        return _look(service, now=now, transport=transport)


def _recover_starts(
    service: AutomationService, settings: OvernightSettings, state: dict[str, Any], now: datetime
) -> bool:
    """A run can commit before the schedule can save its ID. Honor its controls before
    starting work in the window. Leave manual runs and other schedules alone.
    """
    if not settings.active or settings.window_containing(now) is None:
        return False
    tracked = tracked_runs(state)
    started = dict(state.get("started") or {})
    recovered = False
    with service.session_factory() as session:
        repository = OperationRunRepository(session.connection())
        for kind in settings.kinds:
            recent = repository.newer_scheduled_run(
                OPERATIONS[kind], SCHEDULE_NAME, tracked=tracked.get(kind)
            )
            if recent is None:
                continue
            # A finished or cancelled start also counts for its original window.
            run_id, submitted_at = recent
            tracked[kind] = run_id
            recovered = True
            window = settings.window_of_submission(submitted_at, now)
            if window is not None:
                started[kind] = window
    if recovered:
        state.update(runs=tracked, started=started)
    return recovered


def _look(service: AutomationService, *, now: datetime | None, transport: str) -> dict[str, Any]:
    store = state_store(service)
    moment = now or datetime.now().astimezone()
    writer = service.operation_runs.owner
    settings = overnight_settings(service)
    done: list[dict[str, Any]] = []
    reason = "waiting"
    state = store.load()
    recovered = _recover_starts(service, settings, state, moment)
    # T1013d: a tracked run whose program no longer runs it is interrupted first, so the plan
    # sees it as it is (and continues it, unless it keeps the user's Pause).
    service.operation_runs.reconcile_stale_runs(tuple(tracked_runs(state).values()))
    for _ in range(_MAX_PASSES):
        views = run_views(service, state)
        tracked = tracked_runs(state)
        moved = {
            kind: view.run_id
            for kind, view in views.items()
            if view is not None and view.run_id != tracked.get(kind)
        }
        if moved:
            # Follow the recorded successor after the user continues a saved run.
            state = {**state, "runs": {**tracked, **moved}}
        decision = plan(settings, state, views, moment, writer=writer)
        reason = decision.reason
        record = dict(decision.state)
        acted: list[dict[str, Any]] = []
        try:
            for step in decision.steps:
                acted.append(_act(service, step, record, transport, state))
        except _LeaseLost as lost:
            # T1013f: another process holds the lease now: its look decides; nothing is saved.
            done.extend([*acted, lost.entry])
            return {"status": "not_writer", "steps": done}
        done.extend(acted)
        # A Pause that was accepted is done with; a refused one is asked again next look.
        accepted = {
            item["kind"]
            for item in acted
            if item["action"] == "pause" and item.get("outcome") == "done"
        }
        if accepted:
            record["closing"] = [
                kind for kind in record.get("closing") or () if kind not in accepted
            ]
        if recovered or record != {key: state.get(key) for key in record} or acted or moved:
            values = record | {
                "last_reason": reason,
                "last_at": moment.isoformat(timespec="seconds"),
                "last_steps": acted[-4:] if acted else state.get("last_steps", []),
            }
            try:
                # T1013f: saved inside a fenced transaction, holding the write lock, so only
                # while this process holds the lease (a former writer never overwrites the
                # state the writer keeps).
                state = service.operation_runs.while_writer(partial(store.save, values))
                recovered = False
            except NotWriterError:
                return {"status": "not_writer", "steps": done}
        # Settle the next kind at once when this one had nothing to measure.
        if not any(item.get("outcome") == "nothing_to_measure" for item in acted):
            break
    return {"status": reason, "steps": done}


def active_overnight_runs(service: AutomationService) -> list[str]:
    """The tracked runs that are queued or running now."""

    state = state_store(service).load()
    return [
        view.run_id
        for view in run_views(service, state).values()
        if view is not None and view.status in ACTIVE
    ]


class OvernightMeasureMonitor:
    """Look once a minute on a daemon thread; ``paused`` (a draining server, a desktop that
    does not hold the writer or is closing) skips a look."""

    def __init__(
        self,
        *,
        tick: Callable[[], Mapping[str, Any] | None],
        paused: Callable[[], bool] = lambda: False,
        poll_seconds: float = POLL_SECONDS,
        first_delay_seconds: float = 0.0,
        report: Callable[[str], None] | None = None,
        thread_name: str = "mp3-cleaner-overnight-measure",
        label: str = "overnight measurement",
    ) -> None:
        """0.9.7: ``label`` names the look in its reports (the background playlist tag read,
        ``automation/playlist_tag_catch_up``, looks with this monitor too)."""

        self._label = label
        self._tick = tick
        self._paused = paused
        self._poll = max(1.0, float(poll_seconds))
        self._first_delay = max(0.0, float(first_delay_seconds))
        self._report = report
        self._thread_name = thread_name
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.ticks = 0
        self.last_outcome: str | None = None

    @property
    def running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive() and not self._stop.is_set()

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, name=self._thread_name, daemon=True)
        self._thread.start()

    def stop(self, *, timeout: float = 5.0) -> bool:
        self._stop.set()
        thread = self._thread
        if thread is None or thread is threading.current_thread():
            return True
        thread.join(max(0.0, timeout))
        return not thread.is_alive()

    def step(self) -> Mapping[str, Any] | None:
        if self._stop.is_set():
            return None
        try:
            if self._paused():
                return None
            outcome = self._tick()
        except Exception as error:  # never let the thread die silently
            self.last_outcome = f"error [{type(error).__name__}]"
            self._say(f"{self._label} look failed [{type(error).__name__}]")
            return None
        self.ticks += 1
        if outcome is not None:
            self.last_outcome = str(outcome.get("status"))
            steps = [item for item in outcome.get("steps") or () if isinstance(item, Mapping)]
            if steps:
                words = ", ".join(f"{item.get('action')} {item.get('kind')}" for item in steps)
                self._say(f"{self._label}: {words}")
        return outcome

    def status(self) -> dict[str, Any]:
        return {"running": self.running, "ticks": self.ticks, "last_outcome": self.last_outcome}

    def _loop(self) -> None:
        if self._first_delay > 0 and self._stop.wait(self._first_delay):
            return
        while not self._stop.is_set():
            self.step()
            if self._stop.wait(self._poll):
                return

    def _say(self, message: str) -> None:
        if self._report is not None:
            with contextlib.suppress(Exception):
                self._report(message)


__all__ = [
    "POLL_SECONDS",
    "SCOPE",
    "OvernightMeasureMonitor",
    "active_overnight_runs",
    "may_write",
    "mood_available",
    "overnight_settings",
    "run_views",
    "state_store",
    "tick",
]
