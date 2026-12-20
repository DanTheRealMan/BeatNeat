"""One plugin's WebAssembly engine: wasmtime, the component model and WASI 0.2.

The plugin is a component of the plugin world (``assets/plugins/wit/plugin.wit``): :meth:`call`
hands it one frame through ``handle(frame)``, and its ``host(frame)`` calls reach the ``host``
callback. The engine enforces what WebAssembly can enforce by itself:

* the WASI 0.2 imports a Python component needs exist with an empty context (no arguments,
  environment, folders or sockets; standard input empty, standard output and error discarded);
* **one memory budget in all**: before compiling, the engine counts what the component creates
  when it is instantiated (``plugin_host/component``: its memories, tables and instances) and
  sets the store's limits to exactly that, each memory getting an equal part of ``memory_mb``
  (a component of one memory, as a Python plugin is, gets all of it). A component it cannot
  count gets :data:`MAX_MEMORIES` equal parts; one that creates more memories, tables or
  instances than allowed is refused. Each table holds at most :data:`MAX_TABLE_ELEMENTS`;
* every call runs under an epoch deadline: a timer moves the engine's epoch on when
  ``seconds`` pass, and the plugin traps at its next check, however tight its loop;
* every call into the plugin runs on a worker thread that the engine waits for only until the
  deadline and :data:`JOIN_GRACE_SECONDS`. A plugin waiting inside a WASI function (a clock it
  sleeps on), which the epoch cannot interrupt, is abandoned there: the call fails as a timeout,
  the instance is dropped, and anything the abandoned thread asks the host later is refused
  without reaching it. The app also stops the whole plugin-host process after a timeout.

A trap, the deadline or the memory cap raises :class:`EngineFailure` and marks the instance
broken; :meth:`start` makes a fresh one. Standard library and wasmtime only: the plugin-host
child process runs this file inside the operating system's sandbox.
"""

from __future__ import annotations

import importlib
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from types import ModuleType
from typing import Any, Final

if __package__:
    from beatneat.plugin_host import component as component_format
else:  # run as a file inside the sandbox
    import component as component_format  # type: ignore[no-redef,import-not-found]

MAX_FRAME_BYTES: Final = 1024 * 1024
MAX_HOST_CALLS_PER_CALL: Final = 10_000
FAILURE_KINDS: Final = frozenset({"timeout", "memory", "trap", "protocol", "start", "crash"})
# What one plugin's store may create: the counts its component needs, never more than these.
MAX_MEMORIES: Final = 16
MAX_TABLES: Final = 64
MAX_INSTANCES: Final = 1_000
MAX_TABLE_ELEMENTS: Final = 1_000_000
# How long past its deadline the engine waits for a call's thread before abandoning it.
JOIN_GRACE_SECONDS: Final = 0.5
_MIB: Final = 1024 * 1024
_TOO_MANY: Final = '{"type":"refused","reason":"Too many requests in one call."}'
_NOT_TEXT: Final = '{"type":"refused","reason":"A frame is text."}'
_ABANDONED: Final = '{"type":"refused","reason":"The call ran out of time."}'

INVALID_COMPONENT: Final = "The plugin is not a valid WebAssembly component."
NOT_STARTED: Final = "The plugin could not be started."
NO_HANDLE: Final = "The plugin's component exports no handle function."
TRAPPED: Final = "The plugin stopped with an error."
NOT_TEXT: Final = "The plugin's answer is not text."
OVERSIZED: Final = "A frame is larger than 1 MiB."
TOO_MANY_RESOURCES: Final = (
    "The plugin's component creates more memories, tables or instances than a plugin may."
)


def timeout_reason(seconds: float) -> str:
    return f"The plugin ran longer than its {seconds:g} s for one batch and was stopped."


def memory_reason(memory_mb: int) -> str:
    return f"The plugin needed more than its {memory_mb} MB of memory and was stopped."


def known_reasons(seconds: float, memory_mb: int) -> frozenset[str]:
    """Every reason the engine gives, for a host that must not repeat anything else."""

    return frozenset(
        {
            INVALID_COMPONENT,
            NOT_STARTED,
            NO_HANDLE,
            TRAPPED,
            NOT_TEXT,
            OVERSIZED,
            TOO_MANY_RESOURCES,
            timeout_reason(seconds),
            memory_reason(memory_mb),
        }
    )


class EngineFailure(Exception):
    """One call failed: ``kind`` is one of :data:`FAILURE_KINDS`, ``reason`` plain words."""

    def __init__(self, kind: str, reason: str) -> None:
        super().__init__(reason)
        self.kind = kind
        self.reason = reason


def load_wasmtime() -> ModuleType | None:
    """wasmtime with its component API, or ``None`` when it is not installed."""

    try:
        module = importlib.import_module("wasmtime")
        importlib.import_module("wasmtime.component")
    except ImportError:
        return None
    return module


@dataclass(frozen=True, slots=True)
class StoreBudget:
    """The limits of one plugin's store: what its component creates, never more."""

    memory_bytes: int
    memories: int
    tables: int
    instances: int
    table_elements: int = MAX_TABLE_ELEMENTS


def store_budget(component: bytes, memory_mb: int) -> StoreBudget:
    """The store limits for ``component`` under a budget of ``memory_mb`` in all."""

    try:
        counted = component_format.resources(component)
    except component_format.ComponentFormatError as exc:
        raise EngineFailure("start", INVALID_COMPONENT) from exc
    memories = MAX_MEMORIES if counted.memories is None else counted.memories
    tables = MAX_TABLES if counted.tables is None else counted.tables
    instances = MAX_INSTANCES if counted.instances is None else counted.instances
    if memories > MAX_MEMORIES or tables > MAX_TABLES or instances > MAX_INSTANCES:
        raise EngineFailure("start", TOO_MANY_RESOURCES)
    total = max(1, int(memory_mb)) * _MIB
    return StoreBudget(
        memory_bytes=total // max(1, memories),
        memories=memories,
        tables=tables,
        instances=instances,
    )


class Engine:
    """One compiled component and, once started, one instance of it.

    ``seconds`` is what is left of the first batch's deadline. Compiling cannot be interrupted,
    so a compile that takes longer fails the batch as a timeout once it ends (and the app stops
    a plugin-host process still compiling at the deadline)."""

    def __init__(
        self,
        wasmtime: ModuleType,
        component: bytes,
        *,
        batch_seconds: float,
        memory_mb: int,
        host: Callable[[str], str],
        seconds: float | None = None,
    ) -> None:
        started = time.monotonic()
        self._wasmtime: Any = wasmtime
        self._api: Any = importlib.import_module("wasmtime.component")
        self.batch_seconds = float(batch_seconds)
        self.memory_mb = int(memory_mb)
        self._host_answer = host
        self.budget = store_budget(bytes(component), self.memory_mb)
        config = self._wasmtime.Config()
        config.epoch_interruption = True
        config.wasm_component_model = True
        self._engine = self._wasmtime.Engine(config)
        try:
            self._component = self._api.Component(self._engine, bytes(component))
        except self._wasmtime.WasmtimeError as exc:
            raise EngineFailure("start", INVALID_COMPONENT) from exc
        if seconds is not None and time.monotonic() - started > seconds:
            raise EngineFailure("timeout", timeout_reason(self.batch_seconds))
        self._linker = self._api.Linker(self._engine)
        self._linker.add_wasip2()
        with self._linker.root() as root:
            root.add_func("host", self._host)
        self._store: Any = None
        self._handle: Any = None
        self.broken = True
        self._timed_out = False
        self._host_calls = 0
        self._worker: threading.Thread | None = None

    # -- the instance -----------------------------------------------------------------------

    def start(self, seconds: float | None = None) -> None:
        """A fresh store and instance (the old one, if any, is dropped), within ``seconds``
        (the batch's time left; the whole batch limit when ``None``)."""

        store = self._wasmtime.Store(self._engine)
        store.set_wasi(self._wasmtime.WasiConfig())
        budget = self.budget
        store.set_limits(
            memory_size=budget.memory_bytes,
            table_elements=budget.table_elements,
            instances=budget.instances,
            tables=budget.tables,
            memories=budget.memories,
        )
        self._store = store
        self._handle = None
        self.broken = True
        try:
            instance = self._guarded(
                lambda: self._linker.instantiate(store, self._component),
                self.batch_seconds if seconds is None else seconds,
            )
        except EngineFailure as failure:
            if failure.kind != "trap":
                raise
            raise EngineFailure("start", NOT_STARTED) from failure
        handle = instance.get_func(store, "handle")
        if handle is None:
            raise EngineFailure("start", NO_HANDLE)
        self._handle = handle
        self.broken = False

    def call(self, frame: str, seconds: float | None = None) -> str:
        """The plugin's answer to ``frame`` (a JSON frame the host wrote), within ``seconds``
        (the batch's time left; the whole batch limit when ``None``)."""

        if self._handle is None or self.broken:
            raise EngineFailure("start", NOT_STARTED)
        handle = self._handle
        store = self._store

        def run() -> Any:
            answer = handle(store, frame)
            handle.post_return(store)
            return answer

        answer = self._guarded(run, self.batch_seconds if seconds is None else seconds)
        if not isinstance(answer, str):
            self.broken = True
            raise EngineFailure("protocol", NOT_TEXT)
        return answer

    def close(self) -> None:
        self.broken = True
        self._worker = None
        self._handle = None
        self._store = None

    # -- the guards -------------------------------------------------------------------------

    def _host(self, _store: object, frame: object) -> str:
        """``host(frame)``: the host answers; a host fault never reaches the plugin. A call the
        engine abandoned at its deadline reaches the host no more."""

        if threading.current_thread() is not self._worker:
            return _ABANDONED
        self._host_calls += 1
        if self._host_calls > MAX_HOST_CALLS_PER_CALL:
            return _TOO_MANY
        if not isinstance(frame, str):
            return _NOT_TEXT
        return self._host_answer(frame)

    def _expire(self) -> None:
        self._timed_out = True
        self._engine.increment_epoch()

    def _guarded(self, call: Callable[[], Any], seconds: float) -> Any:
        """``call`` on a worker thread under the epoch deadline; the engine waits for it only
        until the deadline and the join grace, then abandons it (a timeout)."""

        store = self._store
        store.set_epoch_deadline(1)
        self._timed_out = False
        self._host_calls = 0
        if seconds <= 0:
            self.broken = True
            raise EngineFailure("timeout", timeout_reason(self.batch_seconds))
        outcome: dict[str, Any] = {}

        def run() -> None:
            try:
                outcome["value"] = call()
            except BaseException as exc:  # handed to the waiting thread
                outcome["error"] = exc

        worker = threading.Thread(target=run, name="plugin-call", daemon=True)
        timer = threading.Timer(max(0.001, seconds), self._expire)
        timer.daemon = True
        self._worker = worker
        timer.start()
        worker.start()
        try:
            worker.join(seconds + JOIN_GRACE_SECONDS)
        finally:
            timer.cancel()
        if worker.is_alive():
            # Waiting in the host (a WASI clock), out of the epoch's reach: abandoned.
            self.close()
            raise EngineFailure("timeout", timeout_reason(self.batch_seconds))
        self._worker = None
        error = outcome.get("error")
        if isinstance(error, self._wasmtime.WasmtimeError):
            self.broken = True
            kind, reason = self._failure(str(error))
            raise EngineFailure(kind, reason) from error
        if error is not None:
            self.broken = True
            raise error
        return outcome.get("value")

    def _failure(self, message: str) -> tuple[str, str]:
        text = message.casefold()
        if self._timed_out or "interrupt" in text:
            return "timeout", timeout_reason(self.batch_seconds)
        if (
            "memory" in text and any(word in text for word in ("limit", "exceed", "grow"))
        ) or "resource limit exceeded" in text:
            return "memory", memory_reason(self.memory_mb)
        return "trap", TRAPPED


__all__ = [
    "FAILURE_KINDS",
    "JOIN_GRACE_SECONDS",
    "MAX_FRAME_BYTES",
    "MAX_HOST_CALLS_PER_CALL",
    "MAX_INSTANCES",
    "MAX_MEMORIES",
    "MAX_TABLES",
    "MAX_TABLE_ELEMENTS",
    "TOO_MANY_RESOURCES",
    "Engine",
    "EngineFailure",
    "StoreBudget",
    "known_reasons",
    "load_wasmtime",
    "memory_reason",
    "store_budget",
    "timeout_reason",
]
