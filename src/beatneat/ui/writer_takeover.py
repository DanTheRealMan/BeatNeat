"""Take over the database writer lease from the automation API server (0.7.80).

A desktop window opened beside a running automation server is read-only (``ui/desktop_writer.py``):
the server holds the database writer lease and the desktop takes it only on demand, after the
server has stopped. Until now the window became writable only after the server was stopped or
drained outside the app (``beatneat automation drain``). "Take over writing…" (the top bar's
Read-only chip and the read-only banner) does that step from the window:

1. ``takeover_route``: only an automation API server on this computer can be drained from here
   (``system.drain`` over HTTP, ``automation/drain_client.py``). Another desktop window and the
   automation MCP server have no drain route the window can use, and a holder on another computer
   is out of reach: the window explains how that holder is stopped and asks nothing of it.
2. ``check_server`` (a background ``TaskRunner``, never the GUI thread): the server and its
   full-access token are found as ``beatneat automation drain`` finds them (the published
   connection file ``automation-api.json``, ``resolve_target``). The connection file's process
   and the answering server's process must be the lease holder's, so a connection file left by
   an earlier server never drains another one. ``GET /v1/status/busy`` says what the server is
   doing (``ServerActivity``: the operations in flight, the last one that finished, how many
   finished since it started). A status that cannot be read asks nothing.
3. A confirmation that names the holder, what it is running now and what finished recently, and
   what a drain means for the clients that write through the server: new writes are refused at
   once, a batch already running finishes first, and the server exits and stays stopped until it
   is started again. A client's ledger batch runs as separate operations (approve, Full Auto,
   verify), and a drain between two of them leaves the batch half done (recoverable), so the
   default ("Wait until idle, then take over") asks for the drain only once the server has run no
   operation for ``IDLE_SECONDS``; "Drain now" asks at once. Cancel asks nothing.
4. ``take_over_from_server`` (the background task again): the idle wait polls the status (at most
   ``IDLE_CAP_SECONDS``, then it gives up having asked nothing; "Drain now" and "Stop" end it), then
   ``DrainClient.drain(exit_when_drained=True)`` and ``wait`` until the server has exited (at most
   ``TAKEOVER_WAIT_SECONDS``, the command's default ``--wait``).
5. Once it has exited, the window takes the lease through ``DesktopWriter.check_change``, as a
   change made after the holder stopped does: startup recovery runs first in its own thread,
   every change is refused meanwhile, then the window accepts changes.

Every other ending leaves the window read-only and says why: no connection file, the connection
file of another server, no token, a server that does not answer, a refused request (the token is
never shown), a server that never became idle, a drain that has not ended in time or a wait the
user stopped (after the drain request the server keeps draining and exits when its running batch
has finished; the next change made here then takes the lease), or another process taking the
lease first.

After those two (a drain that has not ended in time, a stopped wait), the "Still read-only" notice
offers "Let the server continue (cancel the drain)": ``cancel_server_drain`` (a background
``TaskRunner`` too) checks the connection file and the answering server against the same lease
holder, as the take-over does, then sends ``DrainClient.cancel()`` and reports the server's
answer: cancelled (it accepts writes again), not draining, or refused because it has already
started exiting (the next change made here then takes the lease). The window cancels a drain only
on that click.

0.8.20: the drained server is started again when this window closes
(``restart_drained_server_on_close``, ``automation/server_restart.py``). The server's connection
file, read before the drain, names how it was started (its ``restart`` block); an outcome after
the drain request carries it as ``DrainedServer``, and the window's writer-lease controller
starts it at close.
"""

from __future__ import annotations

import json
import math
import socket
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal, Protocol

from beatneat.automation.activity import WRITE_EFFECTS
from beatneat.automation.drain_client import (
    DrainClient,
    DrainClientError,
    DrainExitStarted,
    DrainTarget,
    resolve_target,
)
from beatneat.automation.server_restart import RestartCommand
from beatneat.config import UserSettings
from beatneat.db.writer_lease import LeaseHolder
from beatneat.ui.desktop_writer import DESKTOP_WRITER_KIND

# The kinds ``cli._start_writer_lease`` gives the servers' leases.
API_SERVER_KIND: Final = "automation API server"
MCP_SERVER_KIND: Final = "automation MCP server"
TAKEOVER_WAIT_SECONDS: Final = 3600.0
# The idle wait before the drain request: no operation in flight and none finished for this long,
# checked every IDLE_POLL_SECONDS, given up (nothing asked) after IDLE_CAP_SECONDS.
IDLE_SECONDS: Final = 120.0
IDLE_CAP_SECONDS: Final = 1800.0
IDLE_POLL_SECONDS: Final = 5.0
# The confirmation warns about operations that finished within this long.
RECENT_ACTIVITY_SECONDS: Final = 300.0
# After the server has exited: how long the window retries a lease that process still holds.
LEASE_RETRY_SECONDS: Final = 30.0
LEASE_RETRY_INTERVAL_SECONDS: Final = 1.0
DRAIN_REASON: Final = "desktop app: Take over writing"
STOPPED_HINT: Final = (
    "The server keeps draining: new writes stay refused, and it exits when its running batch has "
    "finished; the next change made here after that takes the lease. To let it accept writes "
    "again instead, run: beatneat automation drain --cancel"
)
_NOTHING_ASKED: Final = "Nothing was asked of the server; this window stays read-only."
_TOKEN_SOURCES: Final = {
    "argument": "the command line",
    "environment": "BEATNEAT_API_TOKEN",
    "token_file": "the published token file",  # nosec B105 - where it came from, not a token
    "credential_store": "the credential store",
}

TakeoverResult = Literal[
    "taken",
    "no_connection",
    "wrong_server",
    "no_token",
    "unreachable",
    "refused",
    "not_idle",
    "timeout",
    "stopped",
    "held_by_other",
]
# Where a take-over is: reading the server's status, waiting for it to be idle, draining (from
# the drain request to the server's exit), taking the lease.
TakeoverStage = Literal["checking", "waiting_for_idle", "draining", "taking_lease"]
TAKEOVER_STAGES: Final[tuple[TakeoverStage, ...]] = (
    "checking",
    "waiting_for_idle",
    "draining",
    "taking_lease",
)
CancelDrainResult = Literal[
    "cancelled",
    "not_draining",
    "exiting",
    "not_read_only",
    "no_connection",
    "wrong_server",
    "no_token",
    "unreachable",
    "refused",
]
# Why the window could not ask the lease holder's server anything (shared by both requests).
NotReachedResult = Literal["no_connection", "wrong_server", "no_token", "unreachable", "refused"]
CANCEL_DRAIN_TEXT: Final = "Let the server continue (cancel the drain)"
_CANCEL_TITLES: Final[dict[str, str]] = {
    "cancelled": "The server accepts writes again",
    "not_draining": "The server was not draining",
    "exiting": "The server is already exiting",
    "not_read_only": "No drain to cancel",
}


def _effects_of_the_catalog() -> Mapping[str, str]:
    from beatneat.automation.service import capability_effects

    return capability_effects()


def _utc_now() -> datetime:
    return datetime.now(UTC)


class TakeoverWriter(Protocol):
    """What the take-over uses of ``DesktopWriter``."""

    @property
    def state(self) -> str: ...

    @property
    def holder_record(self) -> LeaseHolder | None: ...

    def check_change(self) -> str | None: ...


class DrainClientLike(Protocol):
    """What the take-over uses of ``DrainClient``."""

    def busy(self) -> dict[str, Any] | None: ...

    def drain(self, *, exit_when_drained: bool, reason: str | None = None) -> dict[str, Any]: ...

    def cancel(self) -> dict[str, Any]: ...

    def wait(
        self,
        *,
        exit_when_drained: bool,
        wait_seconds: float,
        progress: Callable[[str], None] = ...,
    ) -> str: ...


class DrainClientFactory(Protocol):
    def __call__(
        self,
        target: DrainTarget,
        *,
        sleep: Callable[[float], None],
        clock: Callable[[], float],
    ) -> DrainClientLike: ...


@dataclass(frozen=True, slots=True)
class DrainAccess:
    """How the window reaches the server (tests replace the client with a fake transport)."""

    resolve: Callable[..., DrainTarget] = resolve_target
    client: DrainClientFactory = DrainClient
    wait_seconds: float = TAKEOVER_WAIT_SECONDS
    idle_seconds: float = IDLE_SECONDS
    idle_cap_seconds: float = IDLE_CAP_SECONDS
    idle_poll_seconds: float = IDLE_POLL_SECONDS
    lease_retry_seconds: float = LEASE_RETRY_SECONDS
    lease_retry_interval: float = LEASE_RETRY_INTERVAL_SECONDS
    # Which catalog operations write (the server's last finished operation carries no flag).
    effects: Callable[[], Mapping[str, str]] = field(default=_effects_of_the_catalog)
    # The wall clock the server's timestamps are compared with (the server runs on this computer).
    now: Callable[[], datetime] = field(default=_utc_now)
    # 0.8.20: whether this window starts the drained server again when it closes
    # (``restart_drained_server_on_close``); the confirmation says which.
    restart_on_close: bool = True

    def with_settings(self, settings: UserSettings) -> DrainAccess:
        """This access with the saved waits (0.7.80): the idle time before the drain
        (``desktop_takeover_idle_seconds``) and the wait for the exit
        (``desktop_takeover_wait_minutes``). The idle cap stays ``IDLE_CAP_SECONDS``. And
        (0.8.20) whether the drained server is started again at close."""

        return replace(
            self,
            wait_seconds=60.0 * settings.desktop_takeover_wait_minutes,
            idle_seconds=float(settings.desktop_takeover_idle_seconds),
            restart_on_close=settings.restart_drained_server_on_close == "restart",
        )


class TakeoverCancellation:
    """Stops the window's waits ("Stop", the window closing) or ends the idle wait ("Drain now").

    It never cancels a drain the server was asked for.
    """

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._event = threading.Event()
        self._drain_now = threading.Event()
        self._clock = clock

    def request_cancel(self) -> None:
        self._event.set()

    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def request_drain_now(self) -> None:
        """The user chose to drain without waiting for the server to be idle."""

        self._drain_now.set()

    def drain_now_requested(self) -> bool:
        return self._drain_now.is_set()

    def sleep(self, seconds: float) -> None:
        self._event.wait(max(0.0, seconds))

    def clock(self) -> float:
        """The client's clock: past every deadline once cancelled, so ``wait`` returns at once."""

        return math.inf if self._event.is_set() else self._clock()


@dataclass(frozen=True, slots=True)
class TakeoverRoute:
    """Whether this window can ask the lease holder to drain, and what it says."""

    holder: LeaseHolder | None
    available: bool
    title: str
    message: str


@dataclass(frozen=True, slots=True)
class DrainedServer:
    """The automation API server a take-over asked to drain (0.8.20): what the window
    needs to start it again when it closes."""

    holder: LeaseHolder
    target: DrainTarget
    # The server's connection file as it was before the drain (``automation-api.json``).
    published: Mapping[str, Any] | None
    # Its recorded command line (``None``: the server published none, an older version).
    command: RestartCommand | None

    @classmethod
    def from_check(cls, check: ServerCheck) -> DrainedServer:
        return cls(
            check.holder,
            check.target,
            check.published,
            RestartCommand.from_connection(check.published),
        )


@dataclass(frozen=True, slots=True)
class TakeoverOutcome:
    result: TakeoverResult
    message: str
    # The server this take-over asked to drain and left draining (a timeout, a stopped wait):
    # the window's notice offers to cancel its drain (``cancel_server_drain``).
    left_draining: LeaseHolder | None = None
    # 0.8.20: the server this take-over drained (taken, a timeout or a stopped wait
    # after the drain request): the window starts it again when it closes.
    drained: DrainedServer | None = None

    @property
    def taken(self) -> bool:
        return self.result == "taken"


@dataclass(frozen=True, slots=True)
class OperationSeen:
    """An operation the server reported: running (``at`` = start) or finished (``at`` = end)."""

    operation: str
    writes: bool | None  # None: not a catalog operation (its effect is unknown)
    at: datetime | None

    def kind(self) -> str:
        if self.writes is None:
            return "an operation"
        return "a write" if self.writes else "a read"


@dataclass(frozen=True, slots=True)
class ServerActivity:
    """What ``GET /v1/status/busy`` said the server was doing (0.7.54 fields only)."""

    running: tuple[OperationSeen, ...]
    last_finished: OperationSeen | None
    completed_since_start: int
    started_at: datetime | None  # the server process's start

    @classmethod
    def from_document(
        cls, document: Mapping[str, Any], *, effects: Mapping[str, str]
    ) -> ServerActivity:
        running: list[OperationSeen] = []
        background = 0
        for item in document.get("operations") or []:
            if not isinstance(item, Mapping):
                continue
            if item.get("background") is True:
                # 0.9.7: background work (the BPM, key and mood tag read) is no reason to wait:
                # the drain pauses it at its next chunk and the new writer continues it.
                background += 1
                continue
            writes = item.get("writes")
            running.append(
                OperationSeen(
                    str(item.get("operation") or "an operation"),
                    bool(writes) if isinstance(writes, bool) else None,
                    _timestamp(item.get("started_at")),
                )
            )
        if not running and int(document.get("in_flight") or 0) > background:
            running.append(OperationSeen("an operation", None, None))
        last = document.get("last_finished")
        finished = None
        if isinstance(last, Mapping):
            name = str(last.get("operation") or "an operation")
            effect = effects.get(name)
            finished = OperationSeen(
                name,
                None if effect is None else effect in WRITE_EFFECTS,
                _timestamp(last.get("finished_at")),
            )
        process = document.get("process")
        started = _timestamp(process.get("started_at")) if isinstance(process, Mapping) else None
        completed = document.get("completed_since_start")
        return cls(
            tuple(running),
            finished,
            int(completed) if isinstance(completed, int) else 0,
            started,
        )

    @property
    def busy(self) -> bool:
        return bool(self.running)

    def idle_seconds(self, now: datetime) -> float | None:
        """How long no operation has run (``None`` while one runs); 0 when that is unknown."""

        if self.running:
            return None
        last = self.last_finished
        since = last.at if last is not None else self.started_at
        if since is None:
            return 0.0
        return max(0.0, (now - since).total_seconds())

    def recent(self, now: datetime, *, window: float = RECENT_ACTIVITY_SECONDS) -> bool:
        """An operation runs now or finished within ``window`` seconds (the confirmation warns)."""

        idle = self.idle_seconds(now)
        return idle is None or idle < window

    def lines(self, now: datetime) -> list[str]:
        """What the server is doing, named (operation, time, how long ago)."""

        lines = []
        for item in self.running:
            verb = "Writing now" if item.writes else "Running now"
            lines.append(f"{verb}: {item.operation}{_since(item.at, now, 'started')}.")
        last = self.last_finished
        if last is not None:
            lines.append(
                f"Last finished: {last.operation} ({last.kind()}){_since(last.at, now, 'at')}."
            )
        else:
            lines.append(
                "No operation has finished since the server started"
                + (_since(self.started_at, now, "at") if self.started_at else "")
                + "."
            )
        if self.completed_since_start:
            lines.append(f"{self.completed_since_start} operation(s) finished since it started.")
        return lines

    def summary(self, now: datetime) -> str:
        return " ".join(self.lines(now)[:2])


@dataclass(frozen=True, slots=True)
class ServerCheck:
    """The lease holder's server, found and identified, and what it was doing."""

    holder: LeaseHolder
    target: DrainTarget
    activity: ServerActivity
    observed_at: datetime
    # 0.8.20: its connection file as read (its ``restart`` block says how it was
    # started).
    published: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class CancelDrainOutcome:
    """The server's answer to "Let the server continue", or why it was not asked."""

    result: CancelDrainResult
    message: str

    @property
    def cancelled(self) -> bool:
        return self.result == "cancelled"

    @property
    def title(self) -> str:
        return _CANCEL_TITLES.get(self.result, "Drain not cancelled")

    @property
    def warning(self) -> bool:
        """The drain may still run although the user asked to cancel it."""

        return self.result not in _CANCEL_TITLES


@dataclass(frozen=True, slots=True)
class _Reached:
    """The lease holder's server, checked: its client, URL, token source, target and status."""

    client: DrainClientLike
    where: str
    source: str
    target: DrainTarget
    status: dict[str, Any]  # what GET /v1/status/busy answered
    published: dict[str, Any] | None = None  # the connection file as read


@dataclass(frozen=True, slots=True)
class _NotReached:
    result: NotReachedResult
    message: str


def takeover_route(
    holder: LeaseHolder | None,
    *,
    host: str | None = None,
    wait_seconds: float = TAKEOVER_WAIT_SECONDS,
    restart_on_close: bool = True,
) -> TakeoverRoute:
    """The drain route to ``holder``, or why there is none (nothing is asked of it then)."""

    unavailable = "Take over writing is not available"
    if holder is None or holder.process_id is None:
        return TakeoverRoute(
            holder,
            False,
            unavailable,
            "This window could not read which process holds the database writer lease, so it "
            "asks nothing of any process. When that process stops, the next change made here "
            "takes the lease (startup recovery runs first).",
        )
    name = holder.describe()
    after = (
        "After it stops, the next change made here takes the lease (startup recovery runs first)."
    )
    if holder.kind == DESKTOP_WRITER_KIND:
        message = (
            f"{name} holds the database writer lease: another BeatNeat window. A desktop "
            "window cannot be drained, so this window asks nothing of it. Close that window "
            "(it releases the lease when it closes). " + after
        )
    elif holder.kind == MCP_SERVER_KIND:
        message = (
            f"{name} holds the database writer lease: the automation MCP server. This "
            f"window can drain only the automation API server, so it asks nothing of the "
            f"MCP server; the client that started it stops it (or drains it over MCP). "
        ) + after
    elif holder.kind != API_SERVER_KIND:
        message = (
            f"{name} holds the database writer lease. This window can drain only the automation "
            "API server, so it asks nothing of this process. " + after
        )
    elif holder.host != (socket.gethostname() if host is None else host):
        message = (
            f"{name} holds the database writer lease, but it runs on another computer "
            f"({holder.host}); this window drains only an automation API server on this "
            "computer, so it asks nothing of it. Drain it where it runs (beatneat automation "
            "drain). " + after
        )
    else:
        return TakeoverRoute(
            holder,
            True,
            "Take over writing from the automation API server?",
            confirmation_text(holder, wait_seconds=wait_seconds, restart_on_close=restart_on_close),
        )
    return TakeoverRoute(holder, False, unavailable, message)


def confirmation_text(
    holder: LeaseHolder,
    *,
    wait_seconds: float = TAKEOVER_WAIT_SECONDS,
    restart_on_close: bool = True,
) -> str:
    """What the confirmation says: the holder, the drain, the server staying stopped (and,
    0.8.20, started again when this window closes, ``restart_drained_server_on_close``)."""

    stopped = (
        "It stays stopped while this window writes, and this window starts it again when it "
        "closes (Settings: After a take-over, on close)."
        if restart_on_close
        else "It stays stopped until it is started again (beatneat automation api)."
    )
    return (
        f"{holder.describe()} holds the database writer lease, so this window is read-only.\n\n"
        "Taking over asks that server to drain and exit:\n"
        "• it refuses new writes at once: the clients that write through it (scheduled "
        "drivers, other sessions) are refused from now on;\n"
        "• a batch it is already running finishes first, which can take many minutes;\n"
        f"• then the server exits and releases the lease. {stopped}\n\n"
        "This window then takes the lease and runs startup recovery first (changes are refused "
        "until it has finished), then accepts changes. If the server has not exited within "
        f"{_minutes(wait_seconds)}, this window stays read-only and says so."
    )


def idle_choice_text(
    access: DrainAccess, *, wait: str = "Wait until idle", now: str = "Drain now"
) -> str:
    """How the two ways to take over differ (the confirmation; 0.9.7: the question at a click
    names its own buttons, ``wait`` and ``now``)."""

    return (
        f"{wait} (recommended): this window asks for the drain only after the server has "
        f"run no operation for {_duration(access.idle_seconds)}. A client's ledger batch runs as "
        "separate operations (approve, Full Auto, verify); waiting keeps a batch from being cut "
        f"between them. It waits at most {_minutes(access.idle_cap_seconds)} and then asks "
        f"nothing. {now} asks at once: a batch between two of its steps is left half done "
        "(recoverable)."
    )


def check_server(
    holder: LeaseHolder,
    *,
    connection_file: Path,
    cancellation: TakeoverCancellation,
    access: DrainAccess | None = None,
) -> ServerCheck | TakeoverOutcome:
    """Find and identify the server holding the lease and read what it is doing (asks nothing).

    Runs on a background thread. Every failure is a ``TakeoverOutcome`` that leaves the window
    read-only (fail closed: no status, no drain).
    """

    access = DrainAccess() if access is None else access
    reached = _reach_server(
        holder,
        connection_file=connection_file,
        access=access,
        sleep=cancellation.sleep,
        clock=cancellation.clock,
        progress=lambda _message: None,
        by_hand="Drain it where it runs (beatneat automation drain)",
    )
    if isinstance(reached, _NotReached):
        return TakeoverOutcome(reached.result, reached.message)
    return ServerCheck(
        holder,
        reached.target,
        ServerActivity.from_document(reached.status, effects=access.effects()),
        access.now(),
        reached.published,
    )


def take_over_from_server(
    writer: TakeoverWriter,
    check: ServerCheck,
    *,
    cancellation: TakeoverCancellation,
    progress: Callable[[TakeoverStage, str], None] = lambda _stage, _message: None,
    access: DrainAccess | None = None,
    wait_for_idle: bool = True,
) -> TakeoverOutcome:
    """Wait for idle (unless told not to), drain, wait for the exit, take the lease (the module).

    Runs on a background thread: every step may wait for the network or the server.
    """

    access = DrainAccess() if access is None else access
    holder = check.holder
    target = check.target
    where = target.url
    client = access.client(target, sleep=cancellation.sleep, clock=cancellation.clock)
    if wait_for_idle:
        not_idle = _wait_until_idle(client, check, cancellation, progress, access)
        if not_idle is not None:
            return not_idle
    if cancellation.is_cancelled():
        return TakeoverOutcome(
            "stopped", f"Stopped before the server was asked to drain. {_NOTHING_ASKED}"
        )
    progress("draining", "asking the automation API server to drain")
    try:
        response = client.drain(exit_when_drained=True, reason=DRAIN_REASON)
    except DrainClientError as exc:
        return TakeoverOutcome("refused", _refusal(where, _source(target), exc, _NOTHING_ASKED))
    except (OSError, ValueError) as exc:
        return TakeoverOutcome(
            "unreachable",
            f"The drain request to {where} failed ({type(exc).__name__}); the server may not "
            "have received it. This window stays read-only; Take over writing… asks again.",
        )
    try:
        ended = client.wait(
            exit_when_drained=True,
            wait_seconds=access.wait_seconds,
            progress=lambda message: progress("draining", message),
        )
    except DrainClientError as exc:
        return TakeoverOutcome(
            "refused",
            _refusal(where, _source(target), exc, f"This window stays read-only. {STOPPED_HINT}"),
        )
    drained = DrainedServer.from_check(check)
    if ended != "exited":
        if cancellation.is_cancelled():
            return TakeoverOutcome(
                "stopped",
                f"Stopped waiting for the automation API server; this window stays read-only. "
                f"{STOPPED_HINT}",
                left_draining=holder,
                drained=drained,
            )
        return TakeoverOutcome(
            "timeout",
            f"The automation API server at {where} has not exited within "
            f"{_minutes(access.wait_seconds)}; this window stays read-only. {STOPPED_HINT}",
            left_draining=holder,
            drained=drained,
        )
    progress("taking_lease", "the server has exited; taking the database writer lease")
    writer_response = response.get("writer") if isinstance(response, dict) else None
    reservation = (
        writer_response.get("restart_reservation") if isinstance(writer_response, dict) else None
    )
    outcome = _take_lease(
        writer,
        holder,
        cancellation,
        access,
        reservation=reservation if isinstance(reservation, str) else None,
    )
    if outcome.result in {"taken", "stopped"}:
        # Another process that took the lease first writes now: its server is not ours to start.
        return replace(outcome, drained=drained)
    return outcome


def _wait_until_idle(
    client: DrainClientLike,
    check: ServerCheck,
    cancellation: TakeoverCancellation,
    progress: Callable[[TakeoverStage, str], None],
    access: DrainAccess,
) -> TakeoverOutcome | None:
    """Poll the status until no operation has run for ``idle_seconds``; ``None`` to drain now.

    Nothing has been asked of the server when this returns an outcome (stopped, not idle in
    time, the status unreadable or another process answering).
    """

    deadline = cancellation.clock() + max(0.0, access.idle_cap_seconds)
    effects = access.effects()
    while True:
        if cancellation.is_cancelled():
            return TakeoverOutcome(
                "stopped",
                "Stopped while waiting for the automation API server to be idle. " + _NOTHING_ASKED,
            )
        if cancellation.drain_now_requested():
            progress("waiting_for_idle", "draining now (your choice), without waiting for idle")
            return None
        status = _read_status(client, check.holder, check.target)
        if isinstance(status, TakeoverOutcome):
            return status
        now = access.now()
        activity = ServerActivity.from_document(status, effects=effects)
        idle = activity.idle_seconds(now)
        if idle is not None and idle >= access.idle_seconds:
            progress("waiting_for_idle", f"the server has been idle for {_duration(idle)}")
            return None
        if cancellation.clock() >= deadline:
            return TakeoverOutcome(
                "not_idle",
                "The automation API server did not stay idle for "
                f"{_duration(access.idle_seconds)} within {_minutes(access.idle_cap_seconds)}. "
                f"{activity.summary(now)} {_NOTHING_ASKED} Take over writing… asks again; its "
                "Drain now does not wait.",
            )
        state = (
            "an operation is running"
            if idle is None
            else f"idle for {_duration(idle)} of {_duration(access.idle_seconds)}"
        )
        progress(
            "waiting_for_idle",
            f"waiting for the server to be idle ({state}). {activity.summary(now)}",
        )
        _pause(cancellation, access.idle_poll_seconds)


def _pause(cancellation: TakeoverCancellation, seconds: float) -> None:
    """Sleep up to ``seconds``, waking for "Stop" or "Drain now" within a quarter second."""

    remaining = max(0.0, seconds)
    while remaining > 0 and not cancellation.is_cancelled():
        if cancellation.drain_now_requested():
            return
        step = min(0.25, remaining)
        cancellation.sleep(step)
        remaining -= step


def _read_status(
    client: DrainClientLike, holder: LeaseHolder, target: DrainTarget
) -> dict[str, Any] | TakeoverOutcome:
    """The idle wait's ``GET /v1/status/busy`` from the holder's own process, or why not.

    Fail closed: every answer but the holder's status ends the wait with nothing asked.
    """

    where = target.url
    try:
        document = client.busy()
    except DrainClientError as exc:
        return TakeoverOutcome("refused", _refusal(where, _source(target), exc, _NOTHING_ASKED))
    if document is None:
        return TakeoverOutcome(
            "unreachable",
            f"The automation API server at {where} did not answer (it may be starting, stopping "
            f"or listening elsewhere). {_NOTHING_ASKED}",
        )
    server_pid = _process_id(document)
    if server_pid != holder.process_id:
        return TakeoverOutcome(
            "wrong_server",
            f"The server at {where} is process {server_pid or 'unknown'}, but process "
            f"{holder.process_id} holds the database writer lease. {_NOTHING_ASKED}",
        )
    return document


def _take_lease(
    writer: TakeoverWriter,
    holder: LeaseHolder,
    cancellation: TakeoverCancellation,
    access: DrainAccess,
    *,
    reservation: str | None = None,
) -> TakeoverOutcome:
    """Take the lease the exited server released, retrying while that process still holds it."""

    deadline = time.monotonic() + max(0.0, access.lease_retry_seconds)
    while True:
        if cancellation.is_cancelled():
            return TakeoverOutcome(
                "stopped",
                "The automation API server has exited; this window stopped before it took the "
                "database writer lease. The next change made here takes it.",
            )
        take_exact = getattr(writer, "check_takeover", None)
        refusal = (
            take_exact(holder.holder, reservation)
            if reservation is not None and callable(take_exact)
            else writer.check_change()
        )
        if writer.state != "read_only":
            # Taken: startup recovery runs (or has already run); the window follows the writer.
            return TakeoverOutcome(
                "taken",
                "The automation API server has exited and this window took the database writer "
                "lease; startup recovery runs first, then the window accepts changes. The server "
                "stays stopped while this window writes"
                + (
                    "; this window starts it again when it closes."
                    if access.restart_on_close
                    else " and until it is started again."
                ),
            )
        current = writer.holder_record
        if current is not None and current.holder != holder.holder:
            return TakeoverOutcome(
                "held_by_other",
                f"The automation API server has exited, but {current.describe()} took the "
                "database writer lease first; this window stays read-only.",
            )
        if time.monotonic() >= deadline:
            if current is not None:
                # ``wait`` saw no answer before it learned the server's process: still running.
                return TakeoverOutcome(
                    "held_by_other",
                    f"The automation API server stopped answering, but its process "
                    f"({current.describe()}) still holds the database writer lease; this window "
                    f"stays read-only. {STOPPED_HINT}",
                )
            return TakeoverOutcome(
                "held_by_other",
                "The automation API server has exited, but this window could not take the "
                f"database writer lease ({refusal or 'the database did not answer'}); it stays "
                "read-only. The next change made here tries again.",
            )
        cancellation.sleep(access.lease_retry_interval)


def cancel_server_drain(
    writer: TakeoverWriter,
    holder: LeaseHolder,
    *,
    connection_file: Path,
    progress: Callable[[str], None] = lambda _message: None,
    access: DrainAccess | None = None,
) -> CancelDrainOutcome:
    """Ask the server a take-over left draining to accept writes again (the module).

    Only on the user's click in the "Still read-only" notice; runs on a background thread. The
    connection file and the answering server must still be ``holder``'s process, as for the drain.
    """

    access = DrainAccess() if access is None else access
    if writer.state != "read_only":
        return CancelDrainOutcome(
            "not_read_only",
            "This window holds the database writer lease now (the server has exited), so there "
            "is no drain to cancel; nothing was asked of any server.",
        )
    current = writer.holder_record
    if current is not None and current.holder != holder.holder:
        return CancelDrainOutcome(
            "wrong_server",
            f"{current.describe()} holds the database writer lease now, not the server this "
            f"window asked to drain ({holder.describe()}). {_NOTHING_ASKED}",
        )
    reached = _reach_server(
        holder,
        connection_file=connection_file,
        access=access,
        sleep=time.sleep,
        clock=time.monotonic,
        progress=progress,
        by_hand="Cancel its drain where it runs (beatneat automation drain --cancel)",
    )
    exited = (
        " If it has exited, the next change made here takes the database writer lease (startup "
        "recovery runs first)."
    )
    if isinstance(reached, _NotReached):
        extra = exited if reached.result == "unreachable" else ""
        return CancelDrainOutcome(reached.result, reached.message + extra)
    where = reached.where
    progress("asking the automation API server to cancel its drain")
    try:
        document = reached.client.cancel()
    except DrainClientError as exc:
        if isinstance(exc, DrainExitStarted):
            return CancelDrainOutcome(
                "exiting",
                f"The automation API server at {where} has already started exiting (its running "
                "batch had finished), so its drain can no longer be cancelled. Once it has "
                "exited, the next change made here takes the database writer lease (startup "
                "recovery runs first); the server stays stopped until it is started again "
                "(beatneat automation api).",
            )
        return CancelDrainOutcome(
            "refused",
            _refusal(
                where,
                reached.source,
                exc,
                "Its drain was not cancelled; this window stays read-only.",
            ),
        )
    except (OSError, ValueError) as exc:
        return CancelDrainOutcome(
            "unreachable",
            f"The cancel request to {where} failed ({type(exc).__name__}); the server may not "
            "have received it and may still be draining. This window stays read-only." + exited,
        )
    if document.get("cancelled"):
        return CancelDrainOutcome(
            "cancelled",
            f"The automation API server at {where} cancelled its drain and accepts writes again "
            "(the clients that write through it are no longer refused). This window stays "
            "read-only; Take over writing… asks the server to drain again.",
        )
    return CancelDrainOutcome(
        "not_draining",
        f"The automation API server at {where} was not draining (its drain had already been "
        "cancelled), so it accepts writes. This window stays read-only.",
    )


def _reach_server(
    holder: LeaseHolder,
    *,
    connection_file: Path,
    access: DrainAccess,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
    progress: Callable[[str], None],
    by_hand: str,
) -> _Reached | _NotReached:
    """The lease holder's server, found and checked before any request that changes something.

    The connection file's process and the answering server's process must be ``holder``'s, so a
    connection file left by an earlier server never reaches another one. Only ``busy`` is sent.
    ``by_hand`` says how to do it where the server runs when there is no connection file.
    """

    published = _published_server(connection_file)
    if published is None:
        return _NotReached(
            "no_connection",
            f"The automation API server's connection file ({connection_file}) was not found or "
            "could not be read, so this window cannot tell where the server listens. "
            f"{_NOTHING_ASKED} {by_hand}; a server publishes that file when its token file is "
            "enabled.",
        )
    published_pid = published.get("pid")
    if isinstance(published_pid, int) and published_pid != holder.process_id:
        return _NotReached(
            "wrong_server",
            f"The connection file ({connection_file}) belongs to server process {published_pid}, "
            f"but process {holder.process_id} holds the database writer lease (the file is from "
            f"an earlier or another server). {_NOTHING_ASKED}",
        )
    try:
        target = access.resolve(connection_file=connection_file)
    except DrainClientError:
        return _NotReached(
            "no_token",
            "No full-access API token was found for the server (BEATNEAT_API_TOKEN, the "
            f"token file the server publishes, or the credential store). {_NOTHING_ASKED}",
        )
    where = target.url
    source = _TOKEN_SOURCES.get(target.token_source, target.token_source)
    client = access.client(target, sleep=sleep, clock=clock)
    progress(f"checking the automation API server at {where}")
    try:
        document = client.busy()
    except DrainClientError as exc:
        return _NotReached("refused", _refusal(where, source, exc, _NOTHING_ASKED))
    if document is None:
        return _NotReached(
            "unreachable",
            f"The automation API server at {where} did not answer (it may be starting, stopping "
            f"or listening elsewhere). {_NOTHING_ASKED}",
        )
    server_pid = _process_id(document)
    if server_pid != holder.process_id:
        return _NotReached(
            "wrong_server",
            f"The server at {where} is process {server_pid or 'unknown'}, but process "
            f"{holder.process_id} holds the database writer lease. {_NOTHING_ASKED}",
        )
    return _Reached(client, where, source, target, document, published)


def _refusal(where: str, source: str, exc: DrainClientError, state: str) -> str:
    # ``DrainClientError`` carries the HTTP status and the server's detail, never the token.
    status = getattr(exc.__cause__, "code", None)
    token = (
        f" The token (from {source}; it is never shown) was not accepted."
        if status in {401, 403}
        else ""
    )
    return f"The automation API server at {where} refused the request ({exc}).{token} {state}"


def _source(target: DrainTarget) -> str:
    return _TOKEN_SOURCES.get(target.token_source, target.token_source)


def _published_server(connection_file: Path) -> dict[str, Any] | None:
    try:
        document = json.loads(connection_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return document if isinstance(document, dict) else None


def _process_id(document: Mapping[str, Any]) -> int | None:
    process = document.get("process")
    if isinstance(process, Mapping) and isinstance(process.get("pid"), int):
        return int(process["pid"])
    return None


def _timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return stamp if stamp.tzinfo is not None else stamp.replace(tzinfo=UTC)


def _since(stamp: datetime | None, now: datetime, word: str) -> str:
    """`` started 12:03:10, 2 min 5 s ago`` (local time), or nothing when the time is unknown."""

    if stamp is None:
        return ""
    clock = stamp.astimezone().strftime("%H:%M:%S")
    return f" {word} {clock}, {_duration(max(0.0, (now - stamp).total_seconds()))} ago"


def _duration(seconds: float) -> str:
    whole = int(seconds)
    if whole < 60:
        return f"{whole} s"
    minutes, rest = divmod(whole, 60)
    if minutes < 60:
        return f"{minutes} min" + (f" {rest} s" if rest else "")
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h" + (f" {minutes} min" if minutes else "")


def _minutes(seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    return f"{minutes} minute" + ("" if minutes == 1 else "s")
