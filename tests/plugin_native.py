"""TEST ONLY: run an example plugin's Python in this process, through the real frame session.

A plugin ships as a WebAssembly component; building one needs the pinned componentize-py, which
CI does not always have. So the integration tests can run the examples either way: as their
built component in WebAssembly (when the tool is there) or, through this runtime, as their
Python source in this process: the ``src`` folder of the installed package, the reviewed
source the component is built from. The frames, the session (``FrameSession``: deadlines,
restarts, strict reading), the broker and everything the host does are the app's own; only the
engine differs. Each start imports the plugin afresh (writing no bytecode into the installed,
read-only folder), so a new instance remembers nothing, as a new plugin host would not. Never
used outside tests: the app runs plugin code only in WebAssembly.
"""

from __future__ import annotations

import importlib
import sys
import types
from collections.abc import Callable
from pathlib import Path
from typing import Any

from beatneat.application.plugin_runtime import (
    Deadline,
    HostServices,
    RuntimeAvailability,
    RuntimeLimits,
    RuntimePlugin,
)
from beatneat.application.plugin_wasm import FrameSession
from beatneat.plugin_host.engine import TRAPPED, EngineFailure


class NativeDriver:
    """A :class:`~beatneat.application.plugin_wasm.SessionDriver` over the plugin's source."""

    def __init__(self, source: Path, module: str, host: Callable[[str], str]) -> None:
        self._source = source
        self._module = module
        self._host = host
        self._plugin: Any = None
        self.broken = True

    def _forget(self) -> None:
        for name in list(sys.modules):
            if name in (self._module, "beatneat_plugin") or name.startswith(
                (f"{self._module}.", "beatneat_plugin.")
            ):
                del sys.modules[name]
        while str(self._source) in sys.path:
            sys.path.remove(str(self._source))

    def start(self, seconds: float | None = None) -> None:
        self._forget()
        sys.path.insert(0, str(self._source))
        bytecode = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            module = importlib.import_module(self._module)
        finally:
            sys.dont_write_bytecode = bytecode
            sys.path.remove(str(self._source))
        self._plugin = module.PLUGIN
        self._plugin.bind(self._host)
        self.broken = False

    def call(self, frame: str, seconds: float | None = None) -> str:
        if self._plugin is None or self.broken:
            raise EngineFailure("start", "The plugin could not be started.")
        try:
            return str(self._plugin.handle(frame))
        except Exception as exc:  # a trap: the batch fails, as a component's would
            self.broken = True
            raise EngineFailure("trap", TRAPPED) from exc

    def close(self) -> None:
        self._plugin = None
        self.broken = True
        self._forget()


class NativeRuntime:
    """A runtime that runs an installed plugin's Python, ``src/<module>`` (TEST ONLY)."""

    def __init__(self, module: str) -> None:
        self._module = module
        self.opened = 0

    def availability(self) -> RuntimeAvailability:
        return RuntimeAvailability(True, "The example's Python, in this process (tests).", {})

    def open(
        self,
        plugin: RuntimePlugin,
        limits: RuntimeLimits,
        services: HostServices,
        deadline: Deadline | None = None,
    ) -> FrameSession:
        self.opened += 1
        driver = NativeDriver(plugin.folder / "src", self._module, services.answer)
        return FrameSession(driver, plugin, limits, services=services, deadline=deadline)


def fake_wit_world() -> types.ModuleType:
    """A stand-in for componentize-py's generated ``wit_world`` (for importing ``app.py``)."""

    module = types.ModuleType("wit_world")

    class WitWorld:
        pass

    module.WitWorld = WitWorld  # type: ignore[attr-defined]
    module.host = lambda frame: '{"type":"ok"}'  # type: ignore[attr-defined]
    return module


__all__ = ["NativeDriver", "NativeRuntime", "fake_wit_world"]
