"""Lifecycle decisions shared by the local status menu and its short commands.

Only the local adapter can vouch for an observation. A listener on the right TCP
port, a process number or a missed status reply alone proves nothing about ownership.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from typing import TYPE_CHECKING, Any, Literal, Protocol

from beatneat import __version__

if TYPE_CHECKING:
    from beatneat.application.tray_health import HealthFacts

type JobCommand = Literal["pause_job", "continue_job", "cancel_job"]
JOB_COMMANDS: tuple[JobCommand, ...] = ("pause_job", "continue_job", "cancel_job")


@dataclass(frozen=True, slots=True)
class Job:
    """One displayed segment. It never carries an operation, path or arguments."""

    run_id: str
    segment: int
    paused: bool
    pausable: bool
    resumable: bool
    unit: str
    writes: bool

    def permits(self, action: Command) -> bool:
        return (
            action == "cancel_job"
            or (action == "pause_job" and not self.paused and self.pausable)
            or (action == "continue_job" and self.paused and self.resumable)
        )


@dataclass(frozen=True, slots=True)
class Waiting:
    """Plain queue preview without arguments or an identity that can be controlled."""

    name: str
    total: int | None
    unit: str


@dataclass(frozen=True, slots=True)
class Work:
    running: int = 0
    waiting: int = 0
    paused: int = 0
    job: str = ""
    done: int | None = None
    total: int | None = None
    eta_seconds: int | None = None
    control: Job | None = None
    upcoming: tuple[Waiting, ...] = ()


Writer = Literal["server", "window", "another", "unknown"]


@dataclass(frozen=True, slots=True)
class Snapshot:
    sequence: int = 0
    starting: str = ""
    writer: Writer = "unknown"
    writing: bool = False
    attention: bool = False
    stopping: bool = False
    update: bool = False
    work: Work = Work()
    review_port: int | None = None

    @property
    def busy(self) -> bool:
        return self.writing or bool(self.work.running or self.work.waiting)

    def public(self) -> dict[str, Any]:
        """Keep local run identities out of command output and the original protocol."""
        document = asdict(self)
        del document["work"]["control"]
        del document["work"]["upcoming"]
        return document


type Origin = Literal["menu", "terminal", "desktop", "scheduler"]
type Command = (
    JobCommand | Literal["start", "stop", "pause_stop", "restart", "pause_restart", "keep"]
)
type State = Literal[
    "occupied",
    "unreachable",
    "down",
    "starting",
    "stopped",
    "attention",
    "update",
    "stopping",
    "working",
    "ready",
]


@dataclass(frozen=True, slots=True)
class Instance:
    pid: int
    birth: int
    generation: str
    installation: str
    port: int
    origin: Origin
    version: str = __version__


@dataclass(frozen=True, slots=True)
class Observation:
    instance: Instance
    status: Snapshot
    stop_id: str = ""
    exiting: bool = False
    since: int | None = None


@dataclass(frozen=True, slots=True)
class PanelFacts:
    """Numbers only, from the verified server's data folder."""

    backup_time: int | None
    database_bytes: int | None
    free_bytes: int | None
    space_level: int = 0


@dataclass(frozen=True, slots=True)
class View:
    state: State
    observation: Observation | None = None
    facts: PanelFacts | None = None
    health: HealthFacts | None = None
    newer_library: bool = False

    @property
    def can_start(self) -> bool:
        return self.state in {"down", "stopped"}

    @property
    def can_stop(self) -> bool:
        observed = self.observation
        return bool(
            observed is not None
            and observed.instance.origin in {"menu", "terminal", "desktop"}
            and not observed.status.starting
            and not observed.status.update
            and not observed.status.stopping
            and not observed.exiting
        )

    @property
    def can_restart(self) -> bool:
        return (
            self.can_stop
            and self.observation is not None
            and self.observation.instance.origin == "menu"
        )

    @property
    def can_cancel(self) -> bool:
        observed = self.observation
        return bool(
            observed is not None
            and observed.stop_id
            and observed.status.stopping
            and not observed.status.update
            and not observed.exiting
        )

    def permits(self, command: Command) -> bool:
        if command in JOB_COMMANDS:
            seen = self.observation
            if (
                seen is None
                or seen.exiting
                or seen.stop_id
                or self.state not in {"working", "ready"}
            ):
                return False
            status = seen.status
            work = status.work
            job = work.control
            return bool(
                status.writer == "server"
                and not status.stopping
                and not status.update
                and not status.starting
                and not status.attention
                and job
                and job.permits(command)
                and (work.running == 0 and work.paused == 1 if job.paused else work.running == 1)
            )
        if command == "start":
            return self.can_start
        if command == "keep":
            return self.can_cancel
        if command in {"restart", "pause_restart"}:
            return self.can_restart
        return command in {"stop", "pause_stop"} and self.can_stop


def present(reply: Observation) -> View:
    status = reply.status
    if status.attention:
        return View("attention", reply)
    if status.update:
        return View("update", reply)
    if status.starting:
        return View("starting", reply)
    if status.stopping or reply.exiting:
        return View("stopping", reply)
    return View("working" if status.busy else "ready", reply)


class LocalServer(Protocol):
    def read(self) -> Observation | None:
        """Only a missing endpoint returns None. Untrusted or slow peers raise OSError."""
        ...

    def panel_facts(self, target: Observation) -> PanelFacts | None: ...
    def read_health(
        self, target: Observation, *, folders: bool
    ) -> tuple[Observation, HealthFacts | None]: ...
    def command(self, command: Command, target: Observation) -> Observation: ...
    def exited(self, instance: Instance) -> bool: ...
    def port_free(self) -> bool: ...
    def launch(self) -> None:
        """Recheck under a per-account start lock, then use the guarded server entry."""
        ...


class StartWaitsError(OSError):
    """The server can't start until the person has done something. The text says what."""


class ServiceControl:
    """Used from one worker at a time. Never retry an action on an unknown outcome."""

    def __init__(
        self,
        server: LocalServer,
        clock: Callable[[], float] = time.monotonic,
        *,
        newer_library: Callable[[], bool] = lambda: False,
    ) -> None:
        self._server = server
        self._newer_library = newer_library
        self._clock = clock
        self._last: Observation | None = None
        self._restart: tuple[Instance, str] | None = None
        self._launch_until: float | None = None
        self._down = False

    def _remember(self, reply: Observation) -> View:
        if self._restart is not None and (
            (reply.instance, reply.stop_id) != self._restart
            or reply.status.update
            or not reply.status.stopping
        ):
            self._restart = None
        self._last = reply
        self._down = False
        self._launch_until = None
        return present(reply)

    def _launch(self) -> View:
        self._restart = None
        self._server.launch()
        self._launch_until = self._clock() + 60
        return View("starting")

    def refresh(self) -> View:
        try:
            reply = self._server.read()
            if reply is not None:
                return self._remember(reply)
            if self._last is not None:
                if not self._server.exited(self._last.instance):
                    return View("unreachable")
                self._down = not self._last.status.stopping
                self._last = None
            if self._launch_until is not None:
                if self._clock() < self._launch_until:
                    return View("starting")
                self._launch_until = None
                self._down = True
            if not self._server.port_free():
                self._restart = None
                return View("occupied")
            if self._restart is not None:
                return self._launch()
            return View("down" if self._down else "stopped", newer_library=self._newer_library())
        except OSError:
            return View("unreachable")

    def with_panel_facts(self, view: View) -> View:
        """A slow storage read cannot carry information across a server replacement."""
        target = view.observation
        if target is None or target.status.starting or target.status.stopping or target.exiting:
            return view
        try:
            facts = self._server.panel_facts(target)
        except (OSError, ValueError):
            facts = None
        current = self.refresh()
        if current.observation is None or current.observation.instance != target.instance:
            return current
        return replace(current, facts=facts)

    def read_health(self, view: View, *, folders: bool) -> View:
        """One targeted read, never a request to start or stop anything."""
        target = view.observation
        try:
            if target is None:
                # refresh() may owe a launch after a previous Restart. This read
                # must never perform it or take over that decision.
                target = self._server.read()
                if target is None:
                    return View(view.state)
            if target.status.starting or target.status.stopping or target.exiting:
                return present(target)
            reply, facts = self._server.read_health(target, folders=folders)
        except (OSError, ValueError):
            return View("unreachable")
        if reply.instance != target.instance:
            return View("unreachable")
        current = self._remember(reply)
        if reply.status.starting or reply.status.stopping or reply.exiting:
            return current
        return replace(current, health=facts)

    def perform(self, command: Command, choice: View) -> View:
        if not choice.permits(command):
            raise ValueError("That choice is no longer available. Check the server again.")
        current = self.refresh()
        if not current.permits(command):
            raise ValueError("The server changed. Check its status and choose again.")
        if command == "start":
            return self._launch()
        observed, prior = current.observation, choice.observation
        if (
            observed is None
            or prior is None
            or observed.instance != prior.instance
            or observed.stop_id != prior.stop_id
            or (
                command in JOB_COMMANDS
                and observed.status.work.control != prior.status.work.control
            )
            or (observed.status.busy and not prior.status.busy)
        ):
            raise ValueError("The server or its work changed. Choose again.")
        result = self._server.command(command, observed)
        if result.instance != observed.instance:
            raise ValueError("The previous server is no longer answering.")
        if command in {"restart", "pause_restart"} and result.stop_id:
            self._restart = (result.instance, result.stop_id)
        return self._remember(result)
