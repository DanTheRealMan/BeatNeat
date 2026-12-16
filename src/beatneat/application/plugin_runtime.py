"""The seam the plugin runtime plugs into (plugins that propose).

Phase 1 built the guards; phase 2 the WebAssembly host (``application/plugin_wasm``): wasmtime
runs each plugin as a component of the plugin world, with ``handle(frame)`` and ``host(frame)``,
a memory cap and an epoch deadline per call, and a broker (``application/plugin_broker``)
answers the plugin's fetch, log, store and progress frames. Phase 3 runs the engine in a
plugin-host child process inside each system's own sandbox (``application/plugin_process``)
and reports the layers through :meth:`PluginRuntime.availability`.

The host side stays the same whatever runs the plugin:

* :func:`track_view` builds what a plugin may read about a track: an opaque reference valid for
  one run (``t12``) and only the fields its grants allow (tags by default, the path only with
  "Tags and file paths"; never inventory ids, settings or credentials);
* a session runs one contribution over batches of views and returns raw output frames
  (:class:`BatchOutput`), which the host validates (``domain/plugin_proposals``) before anything
  is stored; a batch that times out, runs out of memory, traps or breaks the protocol raises
  :class:`PluginBatchFailed`, and its tracks are failed, never "no problems found";
* the plugin reaches the outside only through :class:`HostServices`;
* the limits (:class:`RuntimeLimits`) come from the settings and may only be lowered by a
  plugin's own limits;
* one :class:`Deadline` per batch, on the monotonic clock, covers everything the batch costs:
  starting the plugin-host process, compiling and starting the component, every call into it
  and every request the broker makes for it. Nothing in a batch gets a clock of its own.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

from beatneat.domain.plugin_manifest import PluginGrants, PluginManifest

# The fields a track view may carry, by the grant that allows them.
TAG_VIEW_FIELDS: tuple[str, ...] = (
    "title",
    "artist",
    "album",
    "album_artist",
    "date",
    "genre",
    "composer",
    "producer",
    "publisher",
    "track",
    "track_total",
    "disc",
    "disc_total",
    "length_seconds",
    "format",
    "bit_rate",
    "has_cover",
)
PATH_VIEW_FIELDS: tuple[str, ...] = ("path",)
RUNTIME_UNAVAILABLE = (
    "Plugins cannot run here: no plugin runtime is available. Installing, granting and removing "
    "plugins still work."
)
FailureKind = Literal[
    "timeout", "memory", "trap", "protocol", "start", "crash", "authority", "store"
]
# 0.8.62: the plugin's store changed during the batch (another batch of the same plugin), so its
# writes no longer fit; the batch keeps nothing.
STORE_CHANGED = (
    "The plugin's store changed during the batch and its writes no longer fit, so the batch kept "
    "nothing."
)


class PluginRuntimeUnavailable(RuntimeError):
    """The runtime cannot run a plugin here; the message says why in plain words."""


class PluginBatchFailed(RuntimeError):
    """One call into the plugin failed: its batch's tracks are failed, nothing is recorded.

    ``kind``: ``timeout`` (the batch deadline passed), ``memory`` (the memory cap was reached),
    ``trap`` (the plugin stopped with an error), ``protocol`` (a frame broke the protocol),
    ``start`` (the component could not be started), ``crash`` (the plugin-host process
    stopped or stopped answering) or ``authority`` (the plugin's trust, grants or settings
    changed during the batch, so nothing it sent is kept)."""

    def __init__(self, kind: FailureKind, reason: str) -> None:
        super().__init__(reason)
        self.kind: FailureKind = kind
        self.reason = reason


class Deadline:
    """One batch's time budget on the monotonic clock: a fixed end every step shares."""

    def __init__(self, seconds: float, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.seconds = max(0.0, float(seconds))
        self._clock = clock
        self.end = clock() + self.seconds

    def remaining(self) -> float:
        """The seconds left (0 once the end has passed)."""

        return max(0.0, self.end - self._clock())

    @property
    def expired(self) -> bool:
        return self._clock() >= self.end

    def cap(self, seconds: float) -> float:
        """``seconds``, or the time left when that is less."""

        return min(max(0.0, float(seconds)), self.remaining())


@dataclass(frozen=True, slots=True)
class RuntimeAvailability:
    """Whether plugins can run here, why not, and which isolation layers hold."""

    available: bool
    reason: str
    layers: Mapping[str, Any] = field(default_factory=dict)

    def document(self) -> dict[str, Any]:
        return {"available": self.available, "reason": self.reason, "layers": dict(self.layers)}


@dataclass(frozen=True, slots=True)
class RuntimeLimits:
    """What one call into the plugin may use: its deadline, its memory and its processor share
    (the plugin-host process's hard cap, ``plugin_cpu_limit_percent``)."""

    batch_seconds: float
    memory_mb: int
    cpu_percent: int = 50


@dataclass(frozen=True, slots=True)
class RuntimePlugin:
    """What a runtime is given to start a plugin: never a database handle or a credential."""

    id: str
    version: str
    folder: Path
    component_sha256: str
    manifest: PluginManifest
    grants: PluginGrants
    # The reviewed list can require the operating system's sandbox as well as WebAssembly.
    require_os_layer: bool = False


@dataclass(frozen=True, slots=True)
class TrackView:
    """One track as a plugin sees it: its run reference and the granted fields."""

    ref: str
    values: Mapping[str, Any]

    def document(self) -> dict[str, Any]:
        return {"ref": self.ref, **dict(self.values)}


@dataclass(frozen=True, slots=True)
class BatchOutput:
    """One batch's raw output frames, not yet checked."""

    proposals: tuple[Any, ...] = ()
    findings: tuple[Any, ...] = ()
    evidence: tuple[Any, ...] = ()
    logs: tuple[str, ...] = ()
    # A report's page, from ``finish`` (not yet checked).
    report: Any = None


class HostServices(Protocol):
    """What a running plugin may ask the host for, each answer a JSON frame (the broker)."""

    def answer(self, frame: str) -> str:
        """The host's answer to one ``host(frame)`` call; never raises."""
        ...


class PluginSession(Protocol):
    """One started plugin: batches of one contribution, then ``finish``.

    ``deadline`` is the batch's :class:`Deadline` (a new one of the batch limit when ``None``);
    the session spends it on any restart, the call and the requests the call makes. ``context``
    joins the frame: the run, the batch's place in it, an album batch's album, a report page."""

    def run_batch(
        self,
        contribution: str,
        views: Sequence[TrackView],
        options: Mapping[str, Any],
        deadline: Deadline | None = None,
        context: Mapping[str, Any] | None = None,
    ) -> BatchOutput: ...

    def finish(
        self,
        contribution: str,
        deadline: Deadline | None = None,
        context: Mapping[str, Any] | None = None,
    ) -> BatchOutput: ...

    def rebind(self, plugin: RuntimePlugin) -> None:
        """The plugin's admitted grants changed: the next batch starts a fresh instance that is
        told the new grants."""
        ...

    def close(self) -> None: ...


class PluginRuntime(Protocol):
    """What runs plugin components (``application/plugin_wasm.WasmRuntime``).

    ``open`` starts the plugin within ``deadline`` (the first batch's, so starting the
    process, compiling and starting the component count against that batch)."""

    def availability(self) -> RuntimeAvailability: ...

    def open(
        self,
        plugin: RuntimePlugin,
        limits: RuntimeLimits,
        services: HostServices,
        deadline: Deadline | None = None,
    ) -> PluginSession: ...


class UnavailableRuntime:
    """A runtime that runs nothing: every start fails closed with a plain reason."""

    def __init__(self, reason: str = RUNTIME_UNAVAILABLE) -> None:
        self._reason = reason

    def availability(self) -> RuntimeAvailability:
        return RuntimeAvailability(
            False, self._reason, {"wasm": False, "os": None, "missing": ["runtime"]}
        )

    def open(
        self,
        plugin: RuntimePlugin,
        limits: RuntimeLimits,
        services: HostServices,
        deadline: Deadline | None = None,
    ) -> PluginSession:
        raise PluginRuntimeUnavailable(self._reason)


def default_runtime(host_dir: Path | None = None) -> PluginRuntime:
    """This computer's plugin runtime: WebAssembly in a plugin-host child inside the system's
    sandbox (``application/plugin_process``). It reports itself unavailable, with the reason,
    without the ``plugins`` add-on or a sandbox Windows requires. ``host_dir`` is where the
    Windows runtime folder is kept (the app's data folder by default)."""

    from beatneat.application.plugin_process import ProcessRuntime

    return ProcessRuntime(host_dir=host_dir)


def track_view(ref: str, values: Mapping[str, Any], grants: PluginGrants) -> TrackView:
    """``values`` (a track's facts by view field) reduced to what ``grants`` allow."""

    access = grants.effective().library_metadata
    if access == "none":
        raise PluginRuntimeUnavailable("This plugin may not read library metadata.")
    allowed = TAG_VIEW_FIELDS + (PATH_VIEW_FIELDS if access == "tags_and_paths" else ())
    return TrackView(ref, {name: values.get(name) for name in allowed})


__all__ = [
    "PATH_VIEW_FIELDS",
    "RUNTIME_UNAVAILABLE",
    "STORE_CHANGED",
    "TAG_VIEW_FIELDS",
    "BatchOutput",
    "Deadline",
    "FailureKind",
    "HostServices",
    "PluginBatchFailed",
    "PluginRuntime",
    "PluginRuntimeUnavailable",
    "PluginSession",
    "RuntimeAvailability",
    "RuntimeLimits",
    "RuntimePlugin",
    "TrackView",
    "UnavailableRuntime",
    "default_runtime",
    "track_view",
]
