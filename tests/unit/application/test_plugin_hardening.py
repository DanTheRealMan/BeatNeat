"""Plugins that propose: the review's hardening of the host (deadline, memory, pipe, authority).

* One deadline per batch covers starting, compiling, every call and every request the broker
  makes; a plugin waiting inside a WASI clock is abandoned at it, and the app's watchdog stops a
  plugin-host child on its own.
* One memory budget in all: the store gets exactly the memories, tables and instances the
  component creates, each memory an equal part.
* The pipe: the reader holds the child to the exchange that is open, with a bounded queue.
* Each batch is admitted afresh, and checked again before anything it sent is kept; a failed
  batch keeps none of its store writes.

Synthetic components (``tests/plugin_components``), fake child scripts and test-time keys only.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.plugin_fixtures import manifest_text, trust_for

from beatneat.application import plugin_process
from beatneat.application.plugin_broker import PluginBroker
from beatneat.application.plugin_host import CHANGED_DURING_BATCH, admit_batch, run_batch
from beatneat.application.plugin_process import (
    BROKE_PROTOCOL,
    MEMORY_UNWATCHED,
    ChildDriver,
    MemoryWatchdog,
    PlainLauncher,
    PopenChild,
)
from beatneat.application.plugin_runtime import (
    BatchOutput,
    Deadline,
    HostServices,
    PluginBatchFailed,
    PluginRuntimeUnavailable,
    RuntimeAvailability,
    RuntimeLimits,
    RuntimePlugin,
    TrackView,
)
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.plugin_repository import InstalledPlugin, PluginRepository, PluginStoreFull
from beatneat.db.repositories import normalize_path
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.plugin_manifest import grants_from_keys, parse_manifest
from beatneat.domain.plugin_package import (
    PackageEntry,
    PluginPackageError,
    check_entries,
)
from beatneat.plugin_host import component as component_format
from beatneat.plugin_host import engine
from beatneat.providers.http import HttpRequest, HttpResponse

ROOT = Path(__file__).resolve().parents[3]
COMPONENTS = ROOT / "tests" / "plugin_components"
HOST_DIR = ROOT / "src" / "beatneat" / "plugin_host"
NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
HOST = "catalogue.example.test"
_PERMISSIONS = (
    'library_metadata = "tags"\npropose_tags = ["title"]\nwrite_reports = true\n'
    f'network = ["{HOST}"]\n'
)
VIEW = TrackView("t1", {"title": "Example  Title"})


@pytest.fixture
def session_factory(tmp_path: Path) -> Iterator[SessionFactory]:
    engine_ = create_database(tmp_path / "inventory.sqlite3")
    try:
        yield create_session_factory(engine_)
    finally:
        engine_.dispose()


def _installed(
    session_factory: SessionFactory,
    *,
    grants: Sequence[str] = ("library_metadata:tags", "propose_tags:title", f"network:{HOST}"),
    origin: str = "reviewed",
) -> InstalledPlugin:
    manifest = parse_manifest(manifest_text(permissions=_PERMISSIONS))
    plugin = InstalledPlugin(
        id="example-tag-tidy",
        name="Example Tag Tidy",
        version="1.2.0",
        origin=origin,  # type: ignore[arg-type]
        state="enabled",
        approval="one_at_a_time",
        package_sha256="a" * 64,
        manifest=manifest.document(),
        grants=grants_from_keys(grants).document(),
        limits={},
        installed_at=NOW,
        updated_at=NOW,
        reviewed=None
        if origin == "development"
        else {
            "permissions": manifest.permissions.document(),
            "limits": {},
            "component_sha256": "b" * 64,
        },
    )
    with session_factory.begin() as session:
        return PluginRepository(session).save(plugin)


def _set_grants(session_factory: SessionFactory, grants: Sequence[str]) -> None:
    with session_factory.begin() as session:
        repository = PluginRepository(session)
        current = repository.get("example-tag-tidy")
        assert current is not None
        repository.save(replace(current, grants=grants_from_keys(grants).document()))


def _track(session_factory: SessionFactory) -> Path:
    path = Path("C:/Music/Example Artist/Example Album/one.mp3")
    with session_factory.begin() as session:
        session.add(
            InventoryRecordModel(
                path=str(path),
                normalized_path=normalize_path(path),
                filename=path.name,
                size_bytes=1000,
                modified_time_ns=1,
                status="ok",
                discovered_at=NOW,
                metadata_state="read",
                title="Example  Title",
                artist="An Example Band",
                album="Example Album",
                artwork_count=1,
            )
        )
    with session_factory() as session:
        stored = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
        )
        assert stored is not None
        return Path(stored.path)


@dataclass
class FakeTransport:
    requests: list[HttpRequest] = field(default_factory=list)

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        return HttpResponse(200, {"content-type": "application/json"}, b"{}", None)


# -- one deadline -----------------------------------------------------------------------------


def test_a_deadline_is_one_end_every_step_shares() -> None:
    now = [100.0]
    deadline = Deadline(10, clock=lambda: now[0])
    now[0] += 4
    assert deadline.remaining() == 6 and deadline.cap(15) == 6 and deadline.cap(2) == 2
    now[0] += 7
    assert deadline.expired and deadline.remaining() == 0


def test_the_broker_ends_each_request_by_the_batch_s_deadline(
    session_factory: SessionFactory,
) -> None:
    transport = FakeTransport()
    broker = PluginBroker(
        session_factory,
        plugin=_installed(session_factory),
        transport=transport,
        min_interval_seconds=0,
        clock=lambda: NOW,
    )
    fetch = json.dumps({"type": "fetch", "url": f"https://{HOST}/records/1"})
    broker.bind_deadline(Deadline(8))
    assert json.loads(broker.answer(fetch))["type"] == "fetched"
    [request] = transport.requests
    assert request.timeout <= 8 and request.deadline_seconds <= 8
    # With too little of the batch left, no request starts at all.
    broker.bind_deadline(Deadline(0.2))
    refused = json.loads(broker.answer(fetch))
    assert refused["type"] == "refused" and "nearly spent" in refused["reason"]
    assert len(transport.requests) == 1


def test_the_broker_does_no_network_work_once_the_grants_changed(
    session_factory: SessionFactory,
) -> None:
    transport = FakeTransport()
    broker = PluginBroker(
        session_factory,
        plugin=_installed(session_factory),
        transport=transport,
        min_interval_seconds=0,
        clock=lambda: NOW,
    )
    fetch = json.dumps({"type": "fetch", "url": f"https://{HOST}/records/1"})
    assert json.loads(broker.answer(fetch))["type"] == "fetched"
    # A revoke during the batch (here of another permission): the batch's host work stops.
    _set_grants(session_factory, ["library_metadata:tags", f"network:{HOST}"])
    refused = json.loads(broker.answer(fetch))
    assert refused["type"] == "refused" and "changed during the batch" in refused["reason"]
    assert len(transport.requests) == 1


def _session(name: str, tmp_path: Path, limits: RuntimeLimits, services: HostServices) -> Any:
    pytest.importorskip("wasmtime", reason="the plugins add-on (wasmtime) is not installed")
    from beatneat.application.plugin_wasm import WasmRuntime

    folder = tmp_path / name
    folder.mkdir(parents=True)
    shutil.copyfile(COMPONENTS / f"{name}.wasm", folder / "plugin.wasm")
    plugin = RuntimePlugin(
        id="example-tag-tidy",
        version="1.2.0",
        folder=folder,
        component_sha256=hashlib.sha256((folder / "plugin.wasm").read_bytes()).hexdigest(),
        manifest=parse_manifest(manifest_text()),
        grants=grants_from_keys(["library_metadata:tags", "propose_tags:title"]),
    )
    return WasmRuntime(allow_single_layer=True).open(plugin, limits, services)


class _Ok:
    def answer(self, frame: str) -> str:
        return '{"type":"ok"}'


def test_a_plugin_waiting_on_a_wasi_clock_is_abandoned_at_the_deadline(tmp_path: Path) -> None:
    # The session's own limit leaves room for compiling, which a loaded CI runner can take past a
    # second; the batch itself gets a one-second deadline.
    session = _session("clock-wait", tmp_path, RuntimeLimits(batch_seconds=30, memory_mb=64), _Ok())
    started = time.monotonic()
    with pytest.raises(PluginBatchFailed) as failed:
        session.run_batch("title-spacing", [VIEW], {}, deadline=Deadline(1))
    # It asked to wait three seconds; the batch ended at its one second and the join grace.
    assert time.monotonic() - started < 2.5
    assert failed.value.kind == "timeout"
    # The next batch starts a fresh instance.
    assert session.finish("title-spacing").proposals == ()
    session.close()


def test_an_abandoned_call_reaches_the_host_no_more() -> None:
    pytest.importorskip("wasmtime", reason="the plugins add-on (wasmtime) is not installed")
    from beatneat.plugin_host.engine import Engine, load_wasmtime

    asked: list[str] = []
    data = (COMPONENTS / "tidy-title.wasm").read_bytes()
    module = load_wasmtime()
    assert module is not None
    host = Engine(module, data, batch_seconds=5, memory_mb=64, host=asked.append)  # type: ignore[arg-type]
    # A call from any thread but the one the engine is waiting for is refused unseen.
    answer = json.loads(host._host(None, '{"type":"log","message":"late"}'))
    assert answer["type"] == "refused" and asked == []


# -- one memory budget ------------------------------------------------------------------------


def test_the_store_gets_exactly_what_the_component_creates() -> None:
    one = engine.store_budget((COMPONENTS / "tidy-title.wasm").read_bytes(), 512)
    assert (one.memories, one.memory_bytes, one.tables, one.instances) == (1, 512 << 20, 0, 2)
    two = engine.store_budget((COMPONENTS / "two-memories.wasm").read_bytes(), 8)
    assert (two.memories, two.memory_bytes, two.instances) == (2, 4 << 20, 3)
    with pytest.raises(engine.EngineFailure) as invalid:
        engine.store_budget(b"\x00asm\x0d\x00\x01\x00\x01", 8)
    assert invalid.value.reason == engine.INVALID_COMPONENT


def test_a_component_that_cannot_be_counted_gets_the_smallest_parts() -> None:
    pytest.importorskip("wasmtime", reason="the plugins add-on (wasmtime) is not installed")
    import wasmtime

    imported = bytes(
        wasmtime.wat2wasm(
            '(component (import "m" (core module $m)) (core instance (instantiate $m)))'
        )
    )
    assert component_format.resources(imported) == component_format.Resources(None, None, None)
    budget = engine.store_budget(imported, 512)
    assert budget.memories == engine.MAX_MEMORIES
    assert budget.memory_bytes == (512 << 20) // engine.MAX_MEMORIES


def test_a_component_of_more_memories_than_allowed_is_refused() -> None:
    pytest.importorskip("wasmtime", reason="the plugins add-on (wasmtime) is not installed")
    import wasmtime

    count = engine.MAX_MEMORIES + 1
    text = "(component "
    text += " ".join(f"(core module $m{index} (memory 1))" for index in range(count))
    text += " " + " ".join(f"(core instance (instantiate $m{index}))" for index in range(count))
    text += ")"
    data = bytes(wasmtime.wat2wasm(text))
    assert component_format.resources(data).memories == count
    with pytest.raises(engine.EngineFailure) as failed:
        engine.store_budget(data, 512)
    assert failed.value.reason == engine.TOO_MANY_RESOURCES


def test_two_memories_run_at_the_budget_and_never_past_it_in_all(tmp_path: Path) -> None:
    # 8 MB in all: each of the two memories may reach 4 MiB, and together never more.
    capped = _session("two-memories", tmp_path, RuntimeLimits(batch_seconds=5, memory_mb=8), _Ok())
    assert capped.run_batch("title-spacing", [VIEW], {}).proposals == ()
    with pytest.raises(PluginBatchFailed) as failed:
        capped.finish("title-spacing")  # one page more than its part
    assert failed.value.kind == "trap"
    capped.close()
    # Twice the budget holds both memories past 4 MiB.
    roomy = _session(
        "two-memories", tmp_path / "roomy", RuntimeLimits(batch_seconds=5, memory_mb=16), _Ok()
    )
    assert roomy.run_batch("title-spacing", [VIEW], {}).proposals == ()
    assert roomy.finish("title-spacing").proposals == ()
    roomy.close()


# -- the pipe: a fake child held to the exchange ----------------------------------------------

_CHILD_PREAMBLE = f"""
import json, os, sys, time
sys.path.insert(0, {str(HOST_DIR)!r})
import wire
reader = os.fdopen(0, "rb", buffering=0)
writer = os.fdopen(1, "wb", buffering=0)
LIMITS = {{
    wire.CONTROL: 65536, wire.COMPONENT: 64 << 20, wire.FRAME: 1 << 20, wire.ANSWER: 7 << 20
}}
def control():
    kind, payload = wire.read(reader, LIMITS)
    return json.loads(payload)
def send(document):
    wire.write_control(writer, document)
def result(document):
    wire.write(writer, wire.RESULT, json.dumps(document).encode())
control()
send({{"op": "confined", "layers": {{"platform": "plain"}}}})
"""
_OPENED = """
control(); wire.read(reader, LIMITS); send({"op": "opened"})
control(); send({"op": "started"})
"""


def _child(tmp_path: Path, name: str, body: str) -> Path:
    script = tmp_path / f"{name}.py"
    script.write_text(_CHILD_PREAMBLE + body, encoding="utf-8")
    return script


def _driver(script: Path, services: HostServices | None = None, **limits: Any) -> ChildDriver:
    return ChildDriver(
        PlainLauncher(),
        b"component",
        RuntimeLimits(**{"batch_seconds": 2, "memory_mb": 64, **limits}),
        services or _Ok(),
        script=script,
        grace_seconds=0.5,
    )


def test_a_message_the_child_was_not_asked_for_stops_it(tmp_path: Path) -> None:
    script = _child(tmp_path, "unsolicited", 'send({"op": "started"})\ntime.sleep(30)\n')
    driver = _driver(script)
    with pytest.raises(engine.EngineFailure) as failure:
        driver.start(2)
    assert (failure.value.kind, failure.value.reason) == ("protocol", BROKE_PROTOCOL)
    assert driver.broken and driver._child is None


def test_a_second_request_before_the_answer_stops_the_child(tmp_path: Path) -> None:
    script = _child(
        tmp_path,
        "flood",
        _OPENED
        + "control(); wire.read(reader, LIMITS)\n"
        + "for _ in range(3):\n"
        + "    wire.write(writer, wire.REQUEST, b'{}')\n"
        + "time.sleep(30)\n",
    )
    asked: list[str] = []

    class Slow:
        def answer(self, frame: str) -> str:
            asked.append(frame)
            time.sleep(0.3)  # the child keeps sending meanwhile
            return '{"type":"ok"}'

    driver = _driver(script, Slow())
    driver.start(2)
    started = time.monotonic()
    with pytest.raises(engine.EngineFailure) as failure:
        driver.call('{"type":"run_batch"}', 2)
    assert (failure.value.kind, failure.value.reason) == ("protocol", BROKE_PROTOCOL)
    assert time.monotonic() - started < 5 and len(asked) <= 1


def test_a_malformed_failure_report_is_a_protocol_failure(tmp_path: Path) -> None:
    script = _child(
        tmp_path,
        "malformed",
        _OPENED
        + "control(); wire.read(reader, LIMITS)\n"
        + 'send({"op": "failed", "kind": "trap", "reason": {"text": "my own words"}})\n'
        + "time.sleep(30)\n",
    )
    driver = _driver(script)
    driver.start(2)
    with pytest.raises(engine.EngineFailure) as failure:
        driver.call('{"type":"run_batch"}', 2)
    assert (failure.value.kind, failure.value.reason) == ("protocol", BROKE_PROTOCOL)


def test_the_watchdog_stops_a_child_that_stops_reading(tmp_path: Path) -> None:
    # The child never reads its frame: the app's write blocks once the pipe is full, and only
    # the watchdog, on its own thread, can end the exchange.
    script = _child(tmp_path, "deaf", _OPENED + "control()\ntime.sleep(60)\n")
    driver = _driver(script, batch_seconds=1)
    driver.start(1)
    started = time.monotonic()
    with pytest.raises(engine.EngineFailure) as failure:
        driver.call(json.dumps({"type": "run_batch", "padding": "x" * (900 * 1024)}), 1)
    assert failure.value.kind == "timeout"
    assert time.monotonic() - started < 6
    assert driver._child is None


def test_a_child_that_ended_at_the_deadline_is_a_crash_not_a_timeout() -> None:
    class Ended:
        pid = 0

        def kill(self) -> None:
            return None

        def wait(self, timeout: float) -> int | None:
            return 3

        def memory_exhausted(self) -> bool:
            return False

        def release(self) -> None:
            return None

    driver = _driver(Path("unused.py"))
    driver._child = Ended()  # type: ignore[assignment]
    with pytest.raises(engine.EngineFailure) as failure:
        driver._next(time.monotonic() - 1)
    assert failure.value.kind == "crash"


def test_the_memory_watchdog_stops_a_child_it_cannot_measure() -> None:
    process: Any = type(
        "Process",
        (),
        {"stdout": object(), "stdin": object(), "pid": 4242, "poll": lambda self: None},
    )()
    killed: list[bool] = []
    child = PopenChild(process)
    child.kill = lambda: killed.append(True)  # type: ignore[method-assign]
    child.wait = lambda timeout: None  # type: ignore[method-assign]
    watchdog = MemoryWatchdog(child, 1 << 30, footprint=lambda pid: None)
    assert watchdog.check() is False
    assert killed == [True] and child.unwatched
    measured = MemoryWatchdog(child, 1 << 30, footprint=lambda pid: 2 << 30)
    assert measured.check() is False and child.memory_stop
    fine = PopenChild(process)
    fine.wait = lambda timeout: None  # type: ignore[method-assign]
    assert MemoryWatchdog(fine, 1 << 30, footprint=lambda pid: 1 << 20).check() is True
    assert MEMORY_UNWATCHED.startswith("The plugin's memory could not be watched")


def test_a_confirmed_layer_is_reported_as_verified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("wasmtime", reason="the plugins add-on (wasmtime) is not installed")

    class Offered(PlainLauncher):
        def os_layer(self) -> plugin_process.OsLayer:
            return plugin_process.OsLayer("test-layer", "a test layer")

    runtime = plugin_process.ProcessRuntime(launcher=Offered(), grace_seconds=1.0)
    assert runtime.availability().layers["enforcement"] == "candidate"
    folder = tmp_path / "plugin"
    folder.mkdir()
    shutil.copyfile(COMPONENTS / "tidy-title.wasm", folder / "plugin.wasm")
    plugin = RuntimePlugin(
        id="example-tag-tidy",
        version="1.2.0",
        folder=folder,
        component_sha256="",
        manifest=parse_manifest(manifest_text()),
        grants=grants_from_keys(["library_metadata:tags", "propose_tags:title"]),
    )
    session = runtime.open(plugin, RuntimeLimits(batch_seconds=10, memory_mb=64), _Ok())
    session.close()
    assert runtime.availability().layers["enforcement"] == "verified"


# -- admission, authority and the store's overlay --------------------------------------------


@dataclass
class ScriptedSession:
    """A plugin session that runs ``script`` against the broker for each batch."""

    broker: Any
    script: Any
    rebound: list[RuntimePlugin] = field(default_factory=list)

    def run_batch(
        self,
        contribution: str,
        views: Sequence[TrackView],
        options: Mapping[str, Any],
        deadline: Deadline | None = None,
        context: Mapping[str, Any] | None = None,
    ) -> BatchOutput:
        return self.script(self.broker, views)  # type: ignore[no-any-return]

    def finish(
        self,
        contribution: str,
        deadline: Deadline | None = None,
        context: Mapping[str, Any] | None = None,
    ) -> BatchOutput:
        return BatchOutput()

    def rebind(self, plugin: RuntimePlugin) -> None:
        self.rebound.append(plugin)

    def close(self) -> None:
        return None


@dataclass
class ScriptedRuntime:
    script: Any
    sessions: list[ScriptedSession] = field(default_factory=list)

    def availability(self) -> RuntimeAvailability:
        return RuntimeAvailability(True, "A fake runtime for tests.", {"wasm": "fake"})

    def open(
        self,
        plugin: RuntimePlugin,
        limits: RuntimeLimits,
        services: HostServices,
        deadline: Deadline | None = None,
    ) -> ScriptedSession:
        session = ScriptedSession(services, self.script)
        self.sessions.append(session)
        return session


def _batch(
    session_factory: SessionFactory, plugin: InstalledPlugin, runtime: Any, **extra: Any
) -> Any:
    arguments: dict[str, Any] = {
        "plugin": plugin,
        "contribution": "title-spacing",
        "paths": [_track(session_factory)] if "paths" not in extra else extra.pop("paths"),
        "runtime": runtime,
        "settings": UserSettings(plugins_allowed="reviewed"),
        "run_id": "run-1",
        "folder": Path("C:/Plugins/installed/example-tag-tidy/1.2.0"),
        "clock": lambda: NOW,
        "trust": trust_for(plugin),
        **extra,
    }
    return run_batch(session_factory, **arguments)


def _store(session_factory: SessionFactory, key: str) -> Any:
    with session_factory() as session:
        return PluginRepository(session).store_get("example-tag-tidy", key)


def test_a_failed_batch_keeps_none_of_its_store_writes(session_factory: SessionFactory) -> None:
    plugin = _installed(session_factory)

    def write_then_trap(broker: Any, views: Sequence[TrackView]) -> BatchOutput:
        broker.answer(json.dumps({"type": "store_set", "key": "seen", "value": 1}))
        # The plugin reads its own write while the batch runs.
        assert json.loads(broker.answer('{"type":"store_get","key":"seen"}'))["value"] == 1
        raise PluginBatchFailed("trap", "The plugin stopped with an error.")

    report = _batch(session_factory, plugin, ScriptedRuntime(write_then_trap))
    assert report.failed == "trap" and _store(session_factory, "seen") is None

    def write(broker: Any, views: Sequence[TrackView]) -> BatchOutput:
        broker.answer(json.dumps({"type": "store_set", "key": "seen", "value": 2}))
        return BatchOutput(
            proposals=({"track": "t1", "fields": {"title": "Example Title"}, "reason": "Tidy."},)
        )

    kept = _batch(
        session_factory,
        plugin,
        ScriptedRuntime(write),
        paths=[Path("C:/Music/Example Artist/Example Album/one.mp3")],
    )
    assert kept.failed is None and kept.proposals.recorded == 1
    assert _store(session_factory, "seen") == 2


def test_a_batch_whose_grants_change_while_it_runs_keeps_nothing(
    session_factory: SessionFactory,
) -> None:
    plugin = _installed(session_factory)

    def revoke_meanwhile(broker: Any, views: Sequence[TrackView]) -> BatchOutput:
        broker.answer(json.dumps({"type": "store_set", "key": "seen", "value": 1}))
        _set_grants(session_factory, ["library_metadata:tags"])
        return BatchOutput(
            proposals=({"track": "t1", "fields": {"title": "Example Title"}, "reason": "Tidy."},)
        )

    report = _batch(session_factory, plugin, ScriptedRuntime(revoke_meanwhile))
    assert (report.failed, report.failure) == ("authority", CHANGED_DURING_BATCH)
    assert _store(session_factory, "seen") is None
    with session_factory() as session:
        assert IdentificationReviewRepository(session).list_full_queue() == []
        entries, _total = PluginRepository(session).journal()
    assert [entry.event for entry in entries] == ["batch_failed"]
    assert entries[0].details["kind"] == "authority"


def test_each_batch_is_admitted_on_the_record_as_it_is_now(
    session_factory: SessionFactory,
) -> None:
    plugin = _installed(session_factory)
    trust = trust_for(plugin)
    seen: list[frozenset[str]] = []

    def note_hosts(broker: Any, views: Sequence[TrackView]) -> BatchOutput:
        seen.append(broker.hosts)
        return BatchOutput()

    runtime = ScriptedRuntime(note_hosts)
    broker = PluginBroker(session_factory, plugin=plugin, clock=lambda: NOW)
    session = runtime.open(
        RuntimePlugin(
            id=plugin.id,
            version=plugin.version,
            folder=Path("C:/Plugins"),
            component_sha256="b" * 64,
            manifest=parse_manifest(manifest_text(permissions=_PERMISSIONS)),
            grants=grants_from_keys(["library_metadata:tags"]),
        ),
        RuntimeLimits(batch_seconds=5, memory_mb=64),
        broker,
    )
    path = _track(session_factory)
    common = {"session": session, "broker": broker, "trust": trust, "paths": [path]}
    assert _batch(session_factory, plugin, runtime, **common).failed is None
    # The network host is revoked between batches: the next batch's broker no longer has it,
    # and the session is rebound to the narrower grants.
    _set_grants(session_factory, ["library_metadata:tags", "propose_tags:title"])
    assert _batch(session_factory, plugin, runtime, **common).failed is None
    assert seen == [frozenset({HOST}), frozenset()]
    assert session.rebound[-1].grants.network == ()
    # Disabled between batches: the next one never starts.
    with session_factory.begin() as writer:
        repository = PluginRepository(writer)
        current = repository.get(plugin.id)
        assert current is not None
        repository.save(current.with_state("disabled", reason=None, at=NOW))
    with pytest.raises(PluginRuntimeUnavailable, match="not enabled"):
        _batch(session_factory, plugin, runtime, **common)


def test_admission_reads_the_reviewed_list_and_developer_mode_again(
    session_factory: SessionFactory,
) -> None:
    plugin = _installed(session_factory)
    settings = UserSettings(plugins_allowed="reviewed")
    assert admit_batch(session_factory, plugin.id, settings, trust_for(plugin)).revision == 1
    # Another package for the same version on the list: refused.
    other = replace(plugin, package_sha256="c" * 64)
    with pytest.raises(PluginRuntimeUnavailable, match="no longer on the reviewed list"):
        admit_batch(session_factory, plugin.id, settings, trust_for(other))
    with pytest.raises(PluginRuntimeUnavailable, match="Plugins are off"):
        admit_batch(
            session_factory, plugin.id, UserSettings(plugins_allowed="off"), trust_for(plugin)
        )
    development = _installed(session_factory, origin="development")
    with pytest.raises(PluginRuntimeUnavailable, match="Developer mode"):
        admit_batch(session_factory, development.id, settings, trust_for(plugin))
    on = UserSettings(plugins_allowed="reviewed", plugins_developer_mode=True)
    assert admit_batch(session_factory, development.id, on, trust_for(plugin)).origin == (
        "development"
    )


def test_the_broker_holds_the_store_s_limits_over_its_pending_writes(
    session_factory: SessionFactory,
) -> None:
    broker = PluginBroker(session_factory, plugin=_installed(session_factory), clock=lambda: NOW)

    def put(key: str, value: Any) -> dict[str, Any]:
        frame = json.dumps({"type": "store_set", "key": key, "value": value})
        return dict(json.loads(broker.answer(frame)))

    big = "x" * (200 * 1024)
    assert [put(f"k{index}", big)["type"] for index in range(5)] == ["ok"] * 5
    # A sixth would pass 1 MiB in all, counting the writes not committed yet.
    refused = put("k5", big)
    assert refused["type"] == "refused" and "1 MiB" in refused["reason"]
    assert put("huge", "x" * (300 * 1024))["type"] == "refused"
    # A deletion held for the batch frees its room.
    assert put("k0", None)["type"] == "ok" and put("k5", big)["type"] == "ok"
    assert sorted(broker.pending_store) == ["k0", "k1", "k2", "k3", "k4", "k5"]
    assert broker.pending_store["k0"] is None
    broker.discard_store()
    assert broker.pending_store == {} and _store(session_factory, "k1") is None


# -- archive names ---------------------------------------------------------------------------


def test_every_folder_on_the_way_to_a_file_has_one_spelling() -> None:
    def entries(*names: str) -> list[PackageEntry]:
        return [
            PackageEntry(name, 10, 10)
            for name in ("plugin.toml", "plugin.wasm", "FILES", "signature.json", *names)
        ]

    assert check_entries(entries("src/a.py", "src/b.py"))
    with pytest.raises(PluginPackageError, match="spelled differently"):
        check_entries(entries("Src/a.py", "src/b.py"))
    with pytest.raises(PluginPackageError, match="spelled differently"):
        check_entries(entries("src/Lib/a.py", "src/lib/b.py"))
    with pytest.raises(PluginPackageError, match="differ only in case"):
        check_entries(entries("src/a.py", "src/A.py"))


@pytest.mark.skipif(sys.platform != "win32", reason="the Windows layer's own checks")
def test_the_windows_runtime_folder_is_checked_before_it_is_used_again(tmp_path: Path) -> None:
    from beatneat.application import plugin_sandbox_windows as windows

    assert windows.plugin_profile("MP3Cleaner.PluginHost", "example-tag-tidy") == (
        "MP3Cleaner.PluginHost." + hashlib.sha256(b"example-tag-tidy").hexdigest()[:16]
    )
    assert windows.plugin_profile("MP3Cleaner.PluginHost", None) == "MP3Cleaner.PluginHost"
    folder = tmp_path / "runtime-test"
    (folder / "Lib").mkdir(parents=True)
    (folder / "Lib" / "a.py").write_bytes(b"a = 1\n")
    (folder / "python.exe").write_bytes(b"MZ synthetic")
    contents = windows._contents(folder)
    (folder / windows.READY_NAME).write_text(
        json.dumps({"key": "k", "files": contents}), encoding="utf-8"
    )
    assert windows.verify_runtime(folder, "k")
    assert not windows.verify_runtime(folder, "another key")
    (folder / "Lib" / "b.py").write_bytes(b"b = 2\n")  # a file more
    assert not windows.verify_runtime(folder, "k")
    (folder / "Lib" / "b.py").unlink()
    (folder / "Lib" / "a.py").write_bytes(b"a = 2\n")  # a file changed
    assert not windows.verify_runtime(folder, "k")
    (folder / windows.READY_NAME).unlink()
    assert not windows.verify_runtime(folder)  # ready.json alone never counts, nor its absence
    safe, _readable = windows.runtime_acl(folder)
    assert safe  # a folder of the user's grants no AppContainer anything


# -- the review of 4bd8e1ea5: the deadline, safe points and the store's final state -----------


def test_nothing_the_child_sends_after_the_deadline_is_accepted(tmp_path: Path) -> None:
    # The result comes 0.3 s after the call's deadline, inside the termination grace: refused.
    script = _child(
        tmp_path,
        "late",
        _OPENED
        + "control(); wire.read(reader, LIMITS)\n"
        + "time.sleep(1.3)\n"
        + 'result({"type": "results"})\n'
        + "time.sleep(30)\n",
    )
    driver = _driver(script, batch_seconds=5)
    driver.start(5)
    started = time.monotonic()
    with pytest.raises(engine.EngineFailure) as failure:
        driver.call('{"type":"run_batch"}', 1.0)
    assert failure.value.kind == "timeout"
    assert time.monotonic() - started < 3
    assert driver._child is None  # stopped, never asked again
    with pytest.raises(engine.EngineFailure) as late:
        driver._in_time(time.monotonic() - 0.01)
    assert late.value.kind == "timeout"


def test_a_launch_that_ends_past_the_deadline_fails_the_batch(tmp_path: Path) -> None:
    class SlowLauncher(PlainLauncher):
        def launch(self, limits: RuntimeLimits, script: Path, **extra: Any) -> Any:
            time.sleep(0.6)
            return super().launch(limits, script, **extra)

    driver = ChildDriver(
        SlowLauncher(),
        b"component",
        RuntimeLimits(batch_seconds=2, memory_mb=64),
        _Ok(),
        script=_child(tmp_path, "slow", _OPENED + "time.sleep(30)\n"),
        grace_seconds=0.5,
    )
    with pytest.raises(engine.EngineFailure) as failure:
        driver.start(0.3)
    assert failure.value.kind == "timeout" and driver._child is None


def test_cleanup_has_one_cutoff(tmp_path: Path) -> None:
    # The child ignores the close frame: the whole cleanup still ends within the cutoff.
    script = _child(tmp_path, "stubborn", _OPENED + "time.sleep(60)\n")
    driver = _driver(script)
    driver.start(2)
    started = time.monotonic()
    driver.close()
    assert time.monotonic() - started < plugin_process.CLOSE_SECONDS + 1.0
    assert driver._child is None


@pytest.mark.skipif(sys.platform != "win32", reason="the Windows launcher")
def test_a_windows_launch_never_prepares_the_sandbox_itself(tmp_path: Path) -> None:
    from beatneat.application import plugin_sandbox_windows as windows

    launcher = windows.WindowsLauncher(tmp_path / "host", profile="MP3Cleaner.Test.PluginHost.none")
    with pytest.raises(windows.WindowsSandboxError, match="not prepared"):
        launcher.launch(RuntimeLimits(batch_seconds=5, memory_mb=64), Path("child.py"))
    assert launcher.profiles == set() and not (tmp_path / "host").exists()


def test_the_host_keeps_nothing_a_batch_hands_in_after_its_deadline(
    session_factory: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import plugin_host

    plugin = _installed(session_factory)
    monkeypatch.setattr(plugin_host, "Deadline", lambda seconds: Deadline(0.2))

    def late(broker: Any, views: Sequence[TrackView]) -> BatchOutput:
        broker.answer(json.dumps({"type": "store_set", "key": "seen", "value": 1}))
        time.sleep(0.4)  # the answer is in after the deadline
        return BatchOutput(
            proposals=({"track": "t1", "fields": {"title": "Example Title"}, "reason": "Tidy."},)
        )

    report = _batch(session_factory, plugin, ScriptedRuntime(late))
    assert report.failed == "timeout" and report.proposals.recorded == 0
    assert _store(session_factory, "seen") is None
    with session_factory() as session:
        assert IdentificationReviewRepository(session).list_full_queue() == []


def test_a_switch_turned_off_during_pacing_stops_the_next_request(
    session_factory: SessionFactory,
) -> None:
    plugin = _installed(session_factory)
    holder = {"settings": UserSettings(plugins_allowed="reviewed")}
    transport = FakeTransport()

    def pace(seconds: float) -> None:
        # Plugins allowed goes off while the broker waits to send the second request.
        holder["settings"] = UserSettings(plugins_allowed="off")

    broker = PluginBroker(
        session_factory,
        plugin=plugin,
        transport=transport,
        clock=lambda: NOW,
        min_interval_seconds=10.0,
        sleep=pace,
    )
    answers: list[dict[str, Any]] = []

    def two_fetches(broker: Any, views: Sequence[TrackView]) -> BatchOutput:
        for _ in range(2):
            frame = json.dumps({"type": "fetch", "url": f"https://{HOST}/x"})
            answers.append(json.loads(broker.answer(frame)))
        return BatchOutput()

    report = _batch(
        session_factory,
        plugin,
        ScriptedRuntime(two_fetches),
        broker=broker,
        settings=lambda: holder["settings"],
    )
    assert answers[0]["type"] == "fetched"
    assert answers[1]["type"] == "refused" and "Settings" in answers[1]["reason"]
    assert len(transport.requests) == 1  # the second request never went out
    assert report.failed == "authority"


def test_a_changed_reviewed_list_refuses_a_report_s_store_commit(
    session_factory: SessionFactory,
) -> None:
    from beatneat.application.plugin_host import BatchAuthority, _commit_store

    plugin = _installed(session_factory)
    broker = PluginBroker(session_factory, plugin=plugin, clock=lambda: NOW)
    broker.answer(json.dumps({"type": "store_set", "key": "totals", "value": [1, 2]}))
    settings = UserSettings(plugins_allowed="reviewed")
    stale = BatchAuthority(
        session_factory,
        admitted=plugin,
        settings=settings,
        trust=trust_for(replace(plugin, package_sha256="c" * 64)),  # the list no longer has it
    )
    with pytest.raises(PluginBatchFailed) as failed:
        _commit_store(session_factory, broker, plugin, NOW, stale)
    assert failed.value.kind == "authority" and _store(session_factory, "totals") is None
    late = BatchAuthority(
        session_factory,
        admitted=plugin,
        settings=settings,
        trust=trust_for(plugin),
        deadline=Deadline(0),
    )
    broker.answer(json.dumps({"type": "store_set", "key": "totals", "value": [1, 2]}))
    with pytest.raises(PluginBatchFailed) as timed_out:
        _commit_store(session_factory, broker, plugin, NOW, late)
    assert timed_out.value.kind == "timeout" and _store(session_factory, "totals") is None
    holds = BatchAuthority(
        session_factory, admitted=plugin, settings=settings, trust=trust_for(plugin)
    )
    broker.answer(json.dumps({"type": "store_set", "key": "totals", "value": [1, 2]}))
    _commit_store(session_factory, broker, plugin, NOW, holds)
    assert _store(session_factory, "totals") == [1, 2]
    # Developer mode off is a changed switch for a plugin in development.
    development = _installed(session_factory, origin="development")
    mode = {"on": True}
    switch = BatchAuthority(
        session_factory,
        admitted=development,
        settings=lambda: UserSettings(
            plugins_allowed="reviewed", plugins_developer_mode=mode["on"]
        ),
        trust=trust_for(plugin),
    )
    assert switch.holds()
    mode["on"] = False
    assert not switch.holds()


def test_a_store_overlay_whose_final_state_fits_is_kept_in_any_order(
    session_factory: SessionFactory,
) -> None:
    plugin = _installed(session_factory)
    value = "x" * (240 * 1024)
    with session_factory.begin() as session:
        repository = PluginRepository(session)
        for index in range(4):  # about 960 KiB of the 1 MiB
            repository.store_set(plugin.id, f"k{index}", value, at=NOW)
    broker = PluginBroker(session_factory, plugin=plugin, clock=lambda: NOW)
    # A new key written small, another deleted, then the first grown: the overlay fits at every
    # step, but applied key by key in the order written the store would pass 1 MiB on the way.
    for key, held in (("k4", "small"), ("k0", None), ("k4", value)):
        frame = json.dumps({"type": "store_set", "key": key, "value": held})
        assert json.loads(broker.answer(frame))["type"] == "ok"
    broker.commit_store()
    assert _store(session_factory, "k4") == value and _store(session_factory, "k0") is None
    # An overlay that no longer fits (another batch filled the store meanwhile) is refused whole.
    with session_factory.begin() as session:
        repository = PluginRepository(session)
        with pytest.raises(PluginStoreFull, match="1 MiB"):
            repository.store_apply(plugin.id, {"k1": "small", "k5": value, "k6": value}, at=NOW)
    assert _store(session_factory, "k1") == value and _store(session_factory, "k5") is None


def test_a_store_filled_by_another_batch_fails_the_batch_whole(
    session_factory: SessionFactory,
) -> None:
    plugin = _installed(session_factory)
    value = "x" * (240 * 1024)

    def write_while_another_fills(broker: Any, views: Sequence[TrackView]) -> BatchOutput:
        frame = json.dumps({"type": "store_set", "key": "mine", "value": value})
        assert json.loads(broker.answer(frame))["type"] == "ok"
        with session_factory.begin() as session:  # another batch of the same plugin
            repository = PluginRepository(session)
            for index in range(4):
                repository.store_set(plugin.id, f"other{index}", value, at=NOW)
        return BatchOutput(
            proposals=({"track": "t1", "fields": {"title": "Example Title"}, "reason": "Tidy."},)
        )

    report = _batch(session_factory, plugin, ScriptedRuntime(write_while_another_fills))
    assert report.failed == "store" and report.proposals.recorded == 0
    assert _store(session_factory, "mine") is None
    with session_factory() as session:
        assert IdentificationReviewRepository(session).list_full_queue() == []
