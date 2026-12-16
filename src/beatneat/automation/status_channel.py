"""The status icon's private channel. Only local OS peers can use it.

The client belongs in the small status process. Keep the database, run manager,
credential store and the service itself out of its imports. The server still owns
all stop decisions, including rechecking the target and the installation.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, replace
from typing import TYPE_CHECKING, Any, Literal, cast
from uuid import uuid4

from beatneat import __version__
from beatneat.application.local_peer import Channel, Peer, exchange, require_peer, this_process
from beatneat.application.run_names import RUN_KINDS, UNKNOWN_RUN
from beatneat.application.service_control import (
    JOB_COMMANDS,
    Command,
    Instance,
    Job,
    Observation,
    Origin,
    PanelFacts,
    Snapshot,
    Waiting,
    Work,
    present,
)
from beatneat.application.startup_progress import StartupStep
from beatneat.automation.local_status import LocalStatus

if TYPE_CHECKING:
    from beatneat.application.tray_health import HealthFacts
    from beatneat.automation.local_stop import LocalStopController
    from beatneat.automation.service import AutomationService

type Request = Command | Literal["read"]
_ALLOWED = ("read", "stop", "pause_stop", "restart", "pause_restart", "keep", *JOB_COMMANDS)
# Version one ignores stop_id on reads and refuses unknown top-level keys. An
# offer here keeps both the first read and the first reply usable by old peers.
_OFFER = "panel/2"
_NAMES = frozenset(("", UNKNOWN_RUN.name, *(kind.name for kind in RUN_KINDS.values())))
_STEPS = ("", *(step.value for step in StartupStep))


def _require(ok: bool) -> None:
    if not ok:
        raise ValueError("This request no longer matches the local server.")


def _loads(data: bytes) -> dict[str, Any]:
    try:
        result = json.loads(data)
    except (RecursionError, UnicodeError) as error:
        raise ValueError("Invalid local message.") from error
    if not isinstance(result, dict):
        raise ValueError("Invalid local message.")
    return result


def _dump(data: dict[str, Any]) -> bytes:
    return json.dumps(data, separators=(",", ":")).encode()


def _hex(value: object, length: int = 32) -> bool:
    return (
        isinstance(value, str) and len(value) == length and bool(re.fullmatch("[a-f0-9]+", value))
    )


def _integer(value: object, maximum: int = (1 << 64) - 1) -> bool:
    return type(value) is int and 0 <= value <= maximum


def _identity(raw: object) -> Instance:
    if not isinstance(raw, dict):
        raise ValueError("Unknown server.")
    try:
        instance = Instance(**raw)
    except TypeError as error:
        raise ValueError("Unknown server.") from error
    _require(
        _integer(instance.pid, 0xFFFFFFFF)
        and instance.pid > 0
        and _integer(instance.birth)
        and instance.birth > 0
        and _hex(instance.generation)
        and _hex(instance.installation, 64)
        and _integer(instance.port, 65535)
        and instance.port > 0
        and instance.origin in ("menu", "terminal", "desktop", "scheduler")
        and instance.version == __version__
        and "version" in raw
    )
    return instance


def _status(raw: object) -> Snapshot:
    if not isinstance(raw, dict):
        raise ValueError("No server state.")
    try:
        work = Work(control=None, upcoming=(), **raw.pop("work"))
        status = Snapshot(work=work, **raw)
    except (KeyError, TypeError) as error:
        raise ValueError("Invalid server state.") from error
    _require(
        _integer(status.sequence)
        and status.sequence > 0
        and status.writer in ("server", "window", "another", "unknown")
        and status.starting in _STEPS
        and all(
            type(value) is bool
            for value in (status.writing, status.attention, status.update, status.stopping)
        )
        and (
            status.review_port is None
            or (_integer(status.review_port, 65535) and status.review_port > 0)
        )
        and isinstance(work.job, str)
        and work.job in _NAMES
        and all(_integer(value) for value in (work.running, work.waiting, work.paused))
        and all(
            value is None or _integer(value) for value in (work.done, work.total, work.eta_seconds)
        )
    )
    return status


def _job(raw: object, work: Work) -> Job:
    if not isinstance(raw, dict):
        raise ValueError("Invalid job.")
    try:
        job = Job(**raw)
    except TypeError as error:
        raise ValueError("Invalid job.") from error
    _require(
        _hex(job.run_id)
        and _integer(job.segment)
        and job.segment > 0
        and all(
            type(flag) is bool for flag in (job.paused, job.pausable, job.resumable, job.writes)
        )
        and (not job.pausable or not job.paused)
        and (not job.resumable or job.paused)
        and (work.running == 0 and work.paused == 1 if job.paused else work.running == 1)
        and any(
            (work.job, job.unit, job.writes) == (kind.name, kind.unit, kind.writes)
            for kind in RUN_KINDS.values()
        )
    )
    return job


def _target(job: Job) -> dict[str, object]:
    return {"run_id": job.run_id, "segment": job.segment, "paused": job.paused}


def _waiting(raw: object) -> Waiting:
    if not isinstance(raw, dict):
        raise ValueError("Invalid waiting job.")
    try:
        item = Waiting(**raw)
    except TypeError as error:
        raise ValueError("Invalid waiting job.") from error
    _require(
        (item.total is None or _integer(item.total))
        and any(
            (item.name, item.unit) == (kind.name, kind.unit)
            for kind in (UNKNOWN_RUN, *RUN_KINDS.values())
        )
    )
    return item


def _callback(peer: Peer) -> str:
    # A subscriber can never supply a pathname or another process's address.
    return f"changes-{peer.pid}-{peer.birth}"


class Host:
    """Published before library preparation. Attach controls only once startup is complete."""

    def __init__(
        self, installation: str, port: int, origin: Origin, *, check: Callable[[], None]
    ) -> None:
        process = this_process()
        self.instance = Instance(
            process.pid, process.birth, uuid4().hex, installation, port, origin
        )
        self.status = LocalStatus()
        self._since = int(time.time())
        self.stop: LocalStopController | None = None
        self._check = check
        self._stop_id = ""
        self.changed = threading.Event()
        self._lock = threading.Lock()
        self._subscribers: dict[Peer, int] = {}

    @property
    def subscribed(self) -> bool:
        with self._lock:
            return bool(self._subscribers)

    @contextmanager
    def publishing(self) -> Iterator[None]:
        """No status sampling at idle. A stalled icon cannot delay a write or a stop."""
        closing = threading.Event()

        def publish() -> None:
            while self.changed.wait():
                if closing.is_set():
                    return
                self.changed.clear()
                if not self.subscribed:
                    continue
                if closing.wait(0.4):
                    return
                self.changed.clear()
                sequence = self.status.snapshot().sequence
                with self._lock:
                    recipients = [
                        peer for peer, last in self._subscribers.items() if last < sequence
                    ]
                hint = _dump({"generation": self.instance.generation, "sequence": sequence})
                for peer in recipients:
                    if closing.is_set():
                        return
                    try:
                        sent = exchange(_callback(peer), hint) == (peer, b"seen")
                    except (OSError, ValueError):
                        sent = False
                    with self._lock:
                        if self._subscribers.get(peer, sequence) < sequence:
                            if sent:
                                self._subscribers[peer] = sequence
                            else:
                                del self._subscribers[peer]

        worker = threading.Thread(target=publish, daemon=True, name="status-publisher")
        worker.start()
        try:
            yield
        finally:
            closing.set()
            self.changed.set()
            worker.join(timeout=0.5)

    def attach(self, service: AutomationService, *, review_port: int | None = None) -> None:
        from beatneat.automation.local_stop import LocalStopController

        if service.writer_readiness is None:
            raise ValueError("The server cannot stop yet.")
        self.stop = LocalStopController(service.writer_readiness, service.operation_runs)
        service.activity.status_changed = self.changed
        self.status.attach(service, review_port=review_port)
        self.changed.set()

    def observe(self) -> Observation:
        status = self.status.snapshot()
        return Observation(
            self.instance,
            status,
            self._stop_id,
            status.stopping and not (self.stop is not None and self.stop.cancellable),
        )

    def respond(self, peer: Peer, data: bytes) -> bytes:
        require_peer(peer)
        request = _loads(data)
        subscribe = request.pop("subscribe", False)
        command = request.get("command")
        if not isinstance(command, str):
            raise ValueError("Invalid local command.")
        health = None
        if "health" in request:
            health = request.pop("health")
            _require(
                command == "read"
                and type(health) is bool
                and request.get("target") is not None
                and request.get("stop_id") == _OFFER
            )
        target = None
        if command in JOB_COMMANDS:
            protocol = request.pop("protocol", None)
            target = request.pop("job", None)
            _require(_integer(protocol) and protocol == 2 and isinstance(target, dict))
        _require(
            request.keys()
            == {
                "installation",
                "port",
                "version",
                "request",
                "command",
                "target",
                "busy",
                "stop_id",
            }
        )
        _require(
            command in _ALLOWED
            and request["version"] == __version__
            and request["installation"] == self.instance.installation
            and _integer(request["port"], 65535)
            and request["port"] == self.instance.port
            and _hex(request["request"])
            and type(request["busy"]) is bool
            and type(subscribe) is bool
            and (not subscribe or command == "read")
        )
        extra: dict[str, object] = {}
        if command == "read" and request["target"] is not None:
            # Older readers send no target and must keep exactly the old reply.
            _require(_identity(request["target"]) == self.instance and not subscribe)
            snapshot = self.status.snapshot()
            if self.stop is not None and not snapshot.stopping:
                if health is not None:
                    if not snapshot.starting:
                        summary = self.status.health_facts(folders=health)
                        extra["health"] = asdict(summary) if summary else None
                else:
                    facts = self.status.panel_facts()
                    extra["facts"] = asdict(facts) if facts else None
        elif command != "read":
            observed = self.observe()
            _require(
                _identity(request["target"]) == self.instance
                and request["stop_id"] == observed.stop_id
                and (request["busy"] or not observed.status.busy)
                and present(observed).permits(cast(Command, command))
            )
            if self.stop is None:
                raise ValueError("The server cannot stop yet.")
            self._check()
            if command in JOB_COMMANDS:
                job = observed.status.work.control
                if job is None or not isinstance(target, dict):
                    raise ValueError("The job has changed.")
                _require(
                    target == _target(job)
                    and type(target["paused"]) is bool
                    and _integer(target["segment"])
                )
                try:
                    self.status.control(command, job)
                except Exception as error:
                    # A lost lease or failed claim must leave the private listener alive.
                    # No database error or job argument crosses the channel.
                    raise ValueError("The job could not be changed. Check its status.") from error
            elif command == "keep":
                self.stop.keep_running()
                self._stop_id = ""
            else:
                self.stop.request(
                    restart=command.endswith("restart"), pause=command.startswith("pause_")
                )
                self._stop_id = uuid4().hex
            self.changed.set()
        current = self.observe()
        if subscribe:
            with self._lock:
                if peer in self._subscribers or len(self._subscribers) < 8:
                    self._subscribers[peer] = current.status.sequence
        if (command == "read" and request["stop_id"] == _OFFER) or command in JOB_COMMANDS:
            shown = current.status.work.control
            extra.update(protocol=2, since=self._since, job=asdict(shown) if shown else None)
            extra["upcoming"] = [asdict(item) for item in current.status.work.upcoming]
        return _dump(
            {
                "request": request["request"],
                "instance": asdict(current.instance),
                "status": current.status.public(),
                "exiting": current.exiting,
                "stop_id": current.stop_id,
                **extra,
            }
        )


class Client:
    """One exchange at a time. No retry after a lost reply to a command."""

    def __init__(self, installation: str, port: int, *, channel: str | None = None) -> None:
        self.installation = installation
        self.port = port
        self.channel = channel or f"server-{port}"
        self._last: Observation | None = None
        self._listening = False
        self._hint: tuple[str, int] = ("", 0)

    def changed(self, peer: Peer, data: bytes) -> bool:
        require_peer(peer)
        last = self._last
        if last is None:
            raise ValueError("No verified server.")
        update = _loads(data)
        _require(
            (peer.pid, peer.birth) == (last.instance.pid, last.instance.birth)
            and update.keys() == {"generation", "sequence"}
            and update["generation"] == last.instance.generation
            and _integer(update["sequence"])
            and update["sequence"] > last.status.sequence
            and (self._hint[0] != update["generation"] or update["sequence"] > self._hint[1])
        )
        self._hint = (update["generation"], update["sequence"])
        return True

    @contextmanager
    def listening(self, refresh: Callable[[], None]) -> Iterator[None]:
        """A change is a hint to request a fresh observation, never a command."""

        def receive(peer: Peer, data: bytes) -> bytes:
            if self.changed(peer, data):
                refresh()
            return b"seen"

        with Channel(_callback(this_process()), receive):
            self._listening = True
            try:
                yield
            finally:
                self._listening = False

    def request(self, command: Request, target: Observation | None = None) -> bytes:
        extra: dict[str, object] = {}
        if command in JOB_COMMANDS:
            if target is None or target.status.work.control is None:
                raise ValueError("No job selected.")
            extra.update(protocol=2, job=_target(target.status.work.control))
        return _dump(
            {
                "installation": self.installation,
                "port": self.port,
                "version": __version__,
                "command": command,
                "request": uuid4().hex,
                "target": asdict(target.instance) if target else None,
                "busy": target.status.busy if target else False,
                "stop_id": _OFFER if command == "read" else target.stop_id if target else "",
                **extra,
                **(
                    {"subscribe": True}
                    if self._listening and command == "read" and not target
                    else {}
                ),
            }
        )

    def decode(self, peer: Peer, data: bytes, request: bytes) -> Observation:
        require_peer(peer)
        raw = _loads(data)
        sent = _loads(request)
        since = job = None
        upcoming: tuple[Waiting, ...] = ()
        if "protocol" in raw:
            protocol = raw.pop("protocol")
            _require(
                _integer(protocol)
                and protocol == 2
                and (sent["stop_id"] == _OFFER or sent["command"] in JOB_COMMANDS)
                and "job" in raw
            )
            since = raw.pop("since", None)
            _require(_integer(since, 253402214399) and since > 0)
            job = raw.pop("job")
            names = raw.pop("upcoming", [])
            if not isinstance(names, list) or len(names) > 2:
                raise ValueError("Invalid queue.")
            upcoming = tuple(_waiting(item) for item in names)
        _require(raw.keys() == {"instance", "status", "exiting", "stop_id", "request"})
        _require(raw["request"] == sent["request"])
        instance = _identity(raw["instance"])
        _require(
            instance.installation == self.installation
            and instance.port == self.port
            and instance.pid == peer.pid
            and instance.birth == peer.birth
            and type(raw["exiting"]) is bool
            and (raw["stop_id"] == "" or _hex(raw["stop_id"]))
        )
        status = _status(raw["status"])
        if job is not None or upcoming:
            _require(len(upcoming) <= status.work.waiting)
            choice = _job(job, status.work) if job is not None else None
            status = replace(status, work=replace(status.work, control=choice, upcoming=upcoming))
        last = self._last
        if last is not None and last.instance == instance:
            _require(status.sequence >= last.status.sequence)
            if since is None and sent["command"] != "read":
                since = last.since
        self._last = Observation(instance, status, raw["stop_id"], raw["exiting"], since)
        return self._last

    def read(self) -> Observation | None:
        request = self.request("read")
        try:
            peer, reply = exchange(self.channel, request)
        except FileNotFoundError:
            return None
        try:
            return self.decode(peer, reply, request)
        except ValueError as error:
            raise PermissionError("Cannot verify the local server.") from error

    def panel_facts(self, target: Observation) -> PanelFacts | None:
        request = self.request("read", target)
        peer, reply = exchange(self.channel, request)
        raw = _loads(reply)
        facts = raw.pop("facts", None)
        observed = self.decode(peer, _dump(raw), request)
        _require(observed.instance == target.instance)
        if facts is None:
            return None
        if not isinstance(facts, dict):
            raise ValueError("Invalid storage summary.")
        try:
            result = PanelFacts(**facts)
        except TypeError as error:
            raise ValueError("Invalid storage summary.") from error
        _require(
            (result.backup_time is None or _integer(result.backup_time, 253402214399))
            and _integer(result.space_level, 2)
            and all(
                value is None or _integer(value)
                for value in (result.free_bytes, result.database_bytes)
            )
        )
        return result

    def read_health(
        self, target: Observation, *, folders: bool
    ) -> tuple[Observation, HealthFacts | None]:
        from beatneat.application.tray_health import decode_facts

        request = _dump({**_loads(self.request("read", target)), "health": folders})
        peer, reply = exchange(self.channel, request)
        raw = _loads(reply)
        facts = raw.pop("health", None)
        observed = self.decode(peer, _dump(raw), request)
        _require(observed.instance == target.instance)
        return observed, decode_facts(facts, folders=folders) if facts is not None else None

    def command(self, command: Command, target: Observation) -> Observation:
        request = self.request(command, target)
        peer, reply = exchange(self.channel, request)
        observed = self.decode(peer, reply, request)
        _require(observed.instance == target.instance)
        return observed
