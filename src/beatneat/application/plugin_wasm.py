"""The WebAssembly side of the plugin host: frames, sessions and the in-process runtime.

Each plugin is a WebAssembly component of the plugin world (``assets/plugins/wit/plugin.wit``):
the host calls its ``handle(frame)``, and it may call the host's ``host(frame)``; both carry the
JSON frames of ``application/plugin_frames``. The engine (``plugin_host/engine``) gives the
component nothing it is not handed: no files, network or processes (an empty WASI 0.2 context),
one memory budget in all (``plugin_memory_limit_mb``, shared by every memory the component
creates) and an epoch deadline per call.

:class:`FrameSession` is one started plugin whatever runs its engine: it writes the host's
frames, reads the plugin's answers strictly and turns every failure into
:class:`~beatneat.application.plugin_runtime.PluginBatchFailed`. Each batch has one
:class:`~beatneat.application.plugin_runtime.Deadline` (Time per batch): compiling and
starting the component, the call and every request the call makes of the host spend it. A
failed call marks the instance broken and the next batch starts a fresh one, so the run carries
on. Its engine runs either here, in the app's own process (:class:`WasmRuntime`: WebAssembly
alone, for tests and development), or in the plugin-host child process inside the operating
system's sandbox (``application/plugin_process``, the default).

The component's bytes are checked against their reviewed SHA-256 before anything compiles
them. wasmtime comes with the optional ``plugins`` add-on; without it every start fails closed
with a plain message.

**Where WebAssembly runs alone.** Where the operating system gives no second
sandbox (Linux and macOS without their layers), plugins may run in WebAssembly alone, with a
notice; on Windows they always run inside both. A reviewed list entry can require both layers
for one plugin (``require_os_layer``).
"""

from __future__ import annotations

import hashlib
import sys
from collections.abc import Mapping, Sequence
from contextlib import suppress
from types import ModuleType
from typing import Any, Final, Protocol, cast

from beatneat.application.plugin_frames import (
    API_MAJOR,
    API_MINOR,
    PluginProtocolError,
    encode,
    ok,
    ready,
    results,
)
from beatneat.application.plugin_runtime import (
    BatchOutput,
    Deadline,
    FailureKind,
    HostServices,
    PluginBatchFailed,
    PluginRuntimeUnavailable,
    RuntimeAvailability,
    RuntimeLimits,
    RuntimePlugin,
    TrackView,
)
from beatneat.domain.plugin_package import COMPONENT_NAME, MAX_UNPACKED_BYTES
from beatneat.plugin_host.engine import Engine, EngineFailure, load_wasmtime, timeout_reason

EXTRA_MISSING: Final = (
    "Plugins need the plugins add-on (the WebAssembly runtime). Install it with "
    "`uv sync --frozen --extra plugins`; until then no plugin starts."
)
WINDOWS_NEEDS_BOTH: Final = (
    "On Windows plugins run inside both WebAssembly and the Windows sandbox, and the Windows "
    "sandbox is not available here, so no plugin starts."
)
SINGLE_LAYER_NOTICE: Final = (
    "Plugins run in WebAssembly alone here: this system gives no second sandbox."
)
OS_LAYER_REQUIRED: Final = (
    "The reviewed list requires the operating system's sandbox for this plugin, and it is not "
    "available here."
)
PLUGIN_CHANGED: Final = "The plugin changed during the run; start the run again."
# Where plugins may run in WebAssembly alone when the operating system gives no layer.
SINGLE_LAYER_PLATFORMS: Final = frozenset({"linux", "darwin"})
_SHUTDOWN_SECONDS: Final = 2.0


def wasmtime_module() -> ModuleType | None:
    """wasmtime with its component API, or ``None`` without the ``plugins`` add-on."""

    return load_wasmtime()


def read_component(plugin: RuntimePlugin) -> bytes:
    """The plugin's component, read once and checked against its reviewed SHA-256."""

    component = plugin.folder / COMPONENT_NAME
    try:
        size = component.stat().st_size
        if size > MAX_UNPACKED_BYTES:
            raise PluginBatchFailed("start", "The plugin's component is too large.")
        with component.open("rb") as handle:
            data = handle.read(MAX_UNPACKED_BYTES + 1)
    except OSError as exc:
        raise PluginBatchFailed("start", "The plugin's component cannot be read.") from exc
    if plugin.component_sha256 and hashlib.sha256(data).hexdigest() != plugin.component_sha256:
        raise PluginBatchFailed(
            "start", "The plugin's component is not the reviewed component; it never runs."
        )
    return data


class SessionDriver(Protocol):
    """What runs one plugin's engine: here (:class:`Engine`) or in the plugin-host child.

    ``seconds`` is what is left of the batch's deadline for that step."""

    broken: bool

    def start(self, seconds: float | None = None) -> None: ...

    def call(self, frame: str, seconds: float | None = None) -> str: ...

    def close(self) -> None: ...


def batch_failed(failure: EngineFailure) -> PluginBatchFailed:
    kind = failure.kind if failure.kind in _KINDS else "trap"
    return PluginBatchFailed(cast(FailureKind, kind), failure.reason)


_KINDS: Final = frozenset({"timeout", "memory", "trap", "protocol", "start", "crash"})


class FrameSession:
    """One started plugin: the host's frames in, the plugin's answers read strictly.

    Each batch has one :class:`Deadline`: a restart, the call and every request the call makes
    of the host (``services``, bound to the deadline when they can be) share it, and a step that
    finds it spent fails the batch as a timeout."""

    def __init__(
        self,
        driver: SessionDriver,
        plugin: RuntimePlugin,
        limits: RuntimeLimits,
        *,
        services: HostServices | None = None,
        deadline: Deadline | None = None,
    ):
        self._driver = driver
        self._plugin = plugin
        self._limits = limits
        self._services = services
        self._initialized = False
        try:
            self._start(self._bound(deadline))
        except BaseException:
            # Nobody else holds this session yet: its engine (or child process) goes now.
            driver.close()
            raise

    @property
    def layers(self) -> dict[str, Any]:
        """What the plugin-host child reported holds around it (empty in-process)."""

        return dict(getattr(self._driver, "layers", {}))

    @property
    def plugin(self) -> RuntimePlugin:
        """The plugin as this session was last admitted (its grants)."""

        return self._plugin

    def rebind(self, plugin: RuntimePlugin) -> None:
        """The admitted plugin's grants changed: the next batch starts a fresh instance and
        tells it the new grants. Another plugin, version or component never rebinds."""

        if (plugin.id, plugin.version, plugin.component_sha256) != (
            self._plugin.id,
            self._plugin.version,
            self._plugin.component_sha256,
        ):
            raise PluginBatchFailed("authority", PLUGIN_CHANGED)
        if plugin != self._plugin:
            self._plugin = plugin
            self._initialized = False

    def _bound(self, deadline: Deadline | None) -> Deadline:
        """The batch's deadline, never later than this session's own batch limit."""

        if deadline is None or deadline.remaining() > self._limits.batch_seconds:
            limit = self._limits.batch_seconds
            deadline = Deadline(limit if deadline is None else min(limit, deadline.remaining()))
        bind = getattr(self._services, "bind_deadline", None)
        if callable(bind):
            bind(deadline)
        return deadline

    def _timeout(self) -> PluginBatchFailed:
        return PluginBatchFailed("timeout", timeout_reason(self._limits.batch_seconds))

    def _call(self, frame: dict[str, Any], deadline: Deadline) -> str:
        try:
            text = encode(frame)
        except PluginProtocolError as exc:
            # The host's own frame is too large (the plugin did nothing wrong): never sent.
            raise PluginBatchFailed(
                "protocol", "The batch is larger than the plugin protocol carries; it was not sent."
            ) from exc
        if deadline.expired:
            self._driver.broken = True
            self._initialized = False
            raise self._timeout()
        try:
            return self._driver.call(text, deadline.remaining())
        except EngineFailure as failure:
            self._initialized = False
            raise batch_failed(failure) from failure

    def _start(self, deadline: Deadline) -> None:
        """A fresh instance, then ``initialize`` (the API agreed), within ``deadline``."""

        self._initialized = False
        if deadline.expired:
            self._driver.broken = True
            raise self._timeout()
        try:
            self._driver.start(deadline.remaining())
        except EngineFailure as failure:
            raise batch_failed(failure) from failure
        manifest = self._plugin.manifest
        answer = self._call(
            {
                "type": "initialize",
                "api": f"{API_MAJOR}.{API_MINOR}",
                "plugin": {"id": self._plugin.id, "version": self._plugin.version},
                "contributions": [item.key for item in manifest.contributions],
                "grants": self._plugin.grants.document(),
            },
            deadline,
        )
        try:
            ready(answer)
        except PluginProtocolError as exc:
            self._driver.broken = True
            raise PluginBatchFailed("protocol", str(exc)) from exc
        self._initialized = True

    def _results(self, frame: dict[str, Any], deadline: Deadline | None) -> BatchOutput:
        bound = self._bound(deadline)
        if self._driver.broken or not self._initialized:
            self._start(bound)
        answer = self._call(frame, bound)
        try:
            parsed = results(answer)
        except PluginProtocolError as exc:
            self._driver.broken = True
            self._initialized = False
            raise PluginBatchFailed("protocol", str(exc)) from exc
        if bound.expired:
            # Read past the deadline: the batch keeps nothing (the host checks it again before
            # it keeps anything, ``plugin_host``).
            raise self._timeout()
        return BatchOutput(
            proposals=tuple(parsed.proposals),
            findings=tuple(parsed.findings),
            evidence=tuple(parsed.evidence),
            report=parsed.report,
        )

    def run_batch(
        self,
        contribution: str,
        views: Sequence[TrackView],
        options: Mapping[str, Any],
        deadline: Deadline | None = None,
        context: Mapping[str, Any] | None = None,
    ) -> BatchOutput:
        return self._results(
            {
                "type": "run_batch",
                "contribution": contribution,
                **_context(context),
                "tracks": [view.document() for view in views],
                "options": dict(options),
            },
            deadline,
        )

    def finish(
        self,
        contribution: str,
        deadline: Deadline | None = None,
        context: Mapping[str, Any] | None = None,
    ) -> BatchOutput:
        return self._results(
            {"type": "finish", "contribution": contribution, **_context(context)}, deadline
        )

    def close(self) -> None:
        """``shutdown`` (best effort, briefly), then the instance and its memory go."""

        if self._initialized and not self._driver.broken:
            deadline = Deadline(min(_SHUTDOWN_SECONDS, self._limits.batch_seconds))
            with suppress(PluginBatchFailed, PluginProtocolError):
                ok(self._call({"type": "shutdown"}, deadline))
        self._initialized = False
        self._driver.close()


_CONTEXT_KEYS: Final = frozenset({"run", "batch", "album", "options", "page"})


def _context(context: Mapping[str, Any] | None) -> dict[str, Any]:
    """The context a frame carries: only the keys API 1.0 names."""

    return {key: value for key, value in (context or {}).items() if key in _CONTEXT_KEYS}


class WasmRuntime:
    """WebAssembly alone, in the app's own process: for tests and development.

    The app runs plugins through ``application/plugin_process.ProcessRuntime``, which adds the
    child process and the operating system's sandbox around the same engine."""

    def __init__(self, *, allow_single_layer: bool | None = None, platform: str | None = None):
        self._platform = platform or sys.platform
        self._allow_single_layer = allow_single_layer

    def _single_layer_allowed(self) -> bool:
        if self._allow_single_layer is not None:
            return self._allow_single_layer
        return self._platform in SINGLE_LAYER_PLATFORMS

    def availability(self) -> RuntimeAvailability:
        module = wasmtime_module()
        if module is None:
            return RuntimeAvailability(
                False, EXTRA_MISSING, {"wasm": False, "os": None, "missing": ["wasm", "os"]}
            )
        layers = {
            "wasm": True,
            "wasmtime": str(getattr(module, "__version__", "")) or None,
            "os": None,
            "missing": ["os"],
        }
        if not self._single_layer_allowed():
            return RuntimeAvailability(False, WINDOWS_NEEDS_BOTH, layers)
        return RuntimeAvailability(True, SINGLE_LAYER_NOTICE, layers)

    def open(
        self,
        plugin: RuntimePlugin,
        limits: RuntimeLimits,
        services: HostServices,
        deadline: Deadline | None = None,
    ) -> WasmSession:
        availability = self.availability()
        if not availability.available:
            raise PluginRuntimeUnavailable(availability.reason)
        if plugin.require_os_layer:
            raise PluginRuntimeUnavailable(OS_LAYER_REQUIRED)
        return WasmSession(read_component(plugin), plugin, limits, services, deadline)


class WasmSession(FrameSession):
    """One started plugin component in the app's own process."""

    def __init__(
        self,
        component: bytes,
        plugin: RuntimePlugin,
        limits: RuntimeLimits,
        services: HostServices,
        deadline: Deadline | None = None,
    ) -> None:
        module = wasmtime_module()
        if module is None:
            raise PluginRuntimeUnavailable(EXTRA_MISSING)
        deadline = deadline or Deadline(limits.batch_seconds)
        try:
            engine = Engine(
                module,
                component,
                batch_seconds=limits.batch_seconds,
                memory_mb=limits.memory_mb,
                host=services.answer,
                seconds=deadline.remaining(),
            )
        except EngineFailure as failure:
            raise batch_failed(failure) from failure
        super().__init__(engine, plugin, limits, services=services, deadline=deadline)


__all__ = [
    "EXTRA_MISSING",
    "OS_LAYER_REQUIRED",
    "PLUGIN_CHANGED",
    "SINGLE_LAYER_NOTICE",
    "SINGLE_LAYER_PLATFORMS",
    "WINDOWS_NEEDS_BOTH",
    "FrameSession",
    "SessionDriver",
    "WasmRuntime",
    "WasmSession",
    "batch_failed",
    "read_component",
    "wasmtime_module",
]
