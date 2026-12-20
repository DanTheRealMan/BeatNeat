"""Plugins that propose, phase 3: the plugin-host child process and the operating system's layer.

These run on whichever layer this system has: the Windows AppContainer and job here, Landlock
and seccomp on the Linux CI shards, Seatbelt on the macOS lane; a system without its layer
skips them with the reason. Each hostile action runs inside the same sandbox as a real plugin
host (``tests/plugin_probes/probe_child.py``, TEST ONLY) and must be refused, journaled where
a batch fails, and never stop the run.

On Windows the tests create AppContainer profiles under a namespace of their own
(``MP3Cleaner.Test.PluginHost.<random>``, one profile per plugin as the app makes them) and a
runtime folder that carries the only ACL entries for them, and delete exactly the profiles this
run's launcher made, and the folder, in teardown, even when a test fails. Another run on the same
computer (a parallel lane) is never touched.
"""

from __future__ import annotations

import hashlib
import secrets
import shutil
import socket
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("wasmtime", reason="the plugins add-on (wasmtime) is not installed")

import contextlib

from tests.plugin_fixtures import manifest_text, trust_for

from beatneat.application.plugin_broker import PluginBroker
from beatneat.application.plugin_host import run_batch
from beatneat.application.plugin_process import (
    CHILD_SCRIPT,
    COMPILE_THREADS,
    LinuxLauncher,
    MacLauncher,
    PlainLauncher,
    ProcessRuntime,
)
from beatneat.application.plugin_runtime import (
    Deadline,
    PluginBatchFailed,
    PluginRuntimeUnavailable,
    RuntimeLimits,
    RuntimePlugin,
    TrackView,
)
from beatneat.application.plugin_wasm import OS_LAYER_REQUIRED
from beatneat.config import UserSettings
from beatneat.db.engine import (
    SessionFactory,
    create_database,
    create_session_factory,
)
from beatneat.db.plugin_repository import InstalledPlugin, PluginRepository
from beatneat.db.repositories import normalize_path
from beatneat.domain.plugin_manifest import grants_from_keys, parse_manifest

ROOT = Path(__file__).resolve().parents[3]
COMPONENTS = ROOT / "tests" / "plugin_components"
PROBE = ROOT / "tests" / "plugin_probes" / "probe_child.py"
PROBE_MODULES = ("socket", "subprocess", "time", "signal")
TEST_PROFILE_PREFIX = "MP3Cleaner.Test.PluginHost."
NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
LIMITS = RuntimeLimits(batch_seconds=5, memory_mb=64)
VIEW = TrackView("t1", {"title": "Example  Title"})


class Services:
    """The host side for runs without a database: every request is answered ``ok``."""

    def __init__(self) -> None:
        self.frames: list[str] = []

    def answer(self, frame: str) -> str:
        self.frames.append(frame)
        return '{"type":"ok"}'


@dataclass
class Sandbox:
    launcher: Any
    layer: str
    root: Path


def _windows_test_profiles() -> list[str]:
    import winreg

    key = (
        r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion"
        r"\AppContainer\Mappings"
    )
    names = []
    try:
        mappings = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key)
    except OSError:
        return []
    with mappings:
        index = 0
        while True:
            try:
                sid_text = winreg.EnumKey(mappings, index)
            except OSError:
                break
            index += 1
            try:
                with winreg.OpenKey(mappings, sid_text) as entry:
                    moniker = str(winreg.QueryValueEx(entry, "Moniker")[0])
            except OSError:
                continue
            # Windows keeps a profile's name in lower case.
            if moniker.casefold().startswith(TEST_PROFILE_PREFIX.casefold()):
                names.append(moniker)
    return names


def _remove_tree(path: Path) -> None:
    for _attempt in range(20):
        shutil.rmtree(path, ignore_errors=True)
        if not path.exists():
            return
        time.sleep(0.25)
    raise AssertionError(f"{path} could not be removed")


@pytest.fixture(scope="module")
def sandbox(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Sandbox]:
    root = tmp_path_factory.mktemp("plugin-sandbox")
    if sys.platform == "win32":
        from beatneat.application import plugin_sandbox_windows as windows

        namespace = TEST_PROFILE_PREFIX + secrets.token_hex(4)
        launcher = windows.WindowsLauncher(
            root / "host", profile=namespace, extra_files=[PROBE], extra_modules=PROBE_MODULES
        )
        try:
            yield Sandbox(launcher, "appcontainer+job", root)
        finally:
            launcher.close()
            owned = sorted(launcher.profiles)
            for name in owned:
                windows.delete_profile(name)
            _remove_tree(root)
            for name in owned:
                assert name.startswith(namespace)
                assert not windows.profile_exists(name)
            assert not [
                name
                for name in _windows_test_profiles()
                if name.casefold().startswith(namespace.casefold())
            ]
        return
    if sys.platform == "linux":
        launcher: Any = LinuxLauncher()
    elif sys.platform == "darwin":
        launcher = MacLauncher()
    else:
        pytest.skip("No operating system layer for this platform.")
    layer = launcher.os_layer()
    if layer.name is None:
        pytest.skip(layer.reason or "This system gives no operating system layer.")
    try:
        yield Sandbox(launcher, layer.name, root)
    finally:
        _remove_tree(root)


def _plugin(folder: Path, component: str = "tidy-title") -> RuntimePlugin:
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(COMPONENTS / f"{component}.wasm", folder / "plugin.wasm")
    return RuntimePlugin(
        id="example-tag-tidy",
        version="1.2.0",
        folder=folder,
        component_sha256=hashlib.sha256((folder / "plugin.wasm").read_bytes()).hexdigest(),
        manifest=parse_manifest(manifest_text()),
        grants=grants_from_keys(["library_metadata:tags", "propose_tags:title"]),
    )


def _runtime(sandbox: Sandbox, script: Path = CHILD_SCRIPT) -> ProcessRuntime:
    return ProcessRuntime(launcher=sandbox.launcher, script=script, grace_seconds=1.0)


def _probe(sandbox: Sandbox, tmp_path: Path, probe: str, **options: Any) -> dict[str, Any]:
    session = _runtime(sandbox, PROBE).open(_plugin(tmp_path / "plugin"), LIMITS, Services())
    try:
        output = session.run_batch("title-spacing", [VIEW], {"probe": probe, **options})
    finally:
        session.close()
    [finding] = output.findings
    return dict(finding)


# -- the layer holds ---------------------------------------------------------------------------


def test_a_component_runs_in_the_child_inside_the_layer(sandbox: Sandbox, tmp_path: Path) -> None:
    runtime = _runtime(sandbox)
    availability = runtime.availability()
    assert availability.available and availability.layers["os"] == sandbox.layer
    assert availability.layers["missing"] == []
    services = Services()
    session = runtime.open(_plugin(tmp_path / "plugin"), LIMITS, services)
    try:
        output = session.run_batch("title-spacing", [VIEW], {})
        layers = session.layers
    finally:
        session.close()
    assert output.proposals[0]["fields"] == {"title": "Example Title"}
    assert len(services.frames) == 3  # log, progress and store went through the pipes
    assert sandbox.launcher.verify(layers)
    assert layers["platform"] == sys.platform


# Starting a child gets a generous time (it is slower on a loaded computer); the batch that must
# time out gets a short deadline of its own, so the outcome never depends on the load.
STARTING = RuntimeLimits(batch_seconds=30, memory_mb=64)


@pytest.mark.parametrize(
    ("component", "limits", "call_seconds", "kind"),
    [
        ("loop", STARTING, 1.0, "timeout"),
        # Waiting inside a WASI clock, out of the epoch's reach: the watchdog ends it.
        ("clock-wait", STARTING, 1.0, "timeout"),
        ("two-memories", RuntimeLimits(batch_seconds=30, memory_mb=4), None, "trap"),
        ("trap", LIMITS, None, "trap"),
        ("big-memory", RuntimeLimits(batch_seconds=30, memory_mb=8), None, "memory"),
        ("malformed", LIMITS, None, "protocol"),
        ("oversized-frame", LIMITS, None, "protocol"),
    ],
)
def test_hostile_components_fail_their_batch_and_the_run_goes_on(
    sandbox: Sandbox,
    tmp_path: Path,
    component: str,
    limits: RuntimeLimits,
    call_seconds: float | None,
    kind: str,
) -> None:
    runtime = _runtime(sandbox)
    plugin = _plugin(tmp_path / "plugin", component)
    try:
        session = runtime.open(plugin, limits, Services())
    except PluginBatchFailed as failure:
        assert failure.kind == kind  # it never started (memory past the cap)
        return
    try:
        deadline = None if call_seconds is None else Deadline(call_seconds)
        with pytest.raises(PluginBatchFailed) as failed:
            session.run_batch("title-spacing", [VIEW], {}, deadline)
        assert failed.value.kind == kind
        # A fresh instance answers the next call.
        assert session.finish("title-spacing").proposals == ()
    finally:
        session.close()


@pytest.mark.parametrize("target", ["database", "home"])
def test_files_outside_the_allow_list_cannot_be_read(
    sandbox: Sandbox, tmp_path: Path, target: str
) -> None:
    database = tmp_path / "inventory.sqlite3"
    database.write_bytes(b"SQLite format 3\x00 synthetic")
    if target == "database":
        finding = _probe(sandbox, tmp_path, "read_file", path=str(database))
    else:
        finding = _probe(sandbox, tmp_path, "list_dir", path=str(Path.home()))
    assert finding["blocked"], finding
    written = _probe(sandbox, tmp_path, "write_file", path=str(tmp_path / "escaped.txt"))
    assert written["blocked"] and not (tmp_path / "escaped.txt").exists()


def test_no_socket_reaches_even_loopback(sandbox: Sandbox, tmp_path: Path) -> None:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    listener.settimeout(0.5)
    try:
        finding = _probe(sandbox, tmp_path, "socket", port=listener.getsockname()[1])
        accepted = None
        with contextlib.suppress(TimeoutError):
            accepted, _address = listener.accept()
    finally:
        listener.close()
    assert finding["blocked"], finding
    assert accepted is None


def test_no_process_can_be_started_or_reached(sandbox: Sandbox, tmp_path: Path) -> None:
    assert _probe(sandbox, tmp_path, "spawn")["blocked"]
    import os

    assert _probe(sandbox, tmp_path, "parent", pid=os.getpid())["blocked"]


def test_the_environment_is_clean(sandbox: Sandbox, tmp_path: Path) -> None:
    found = _probe(sandbox, tmp_path, "environment")
    # The child compiles with the fixed thread cap (it holds at 256 MB on Linux).
    assert found["rayon"] == str(COMPILE_THREADS) == "4"
    names = set(found["names"])
    allowed = {
        "SYSTEMROOT",
        "LOCALAPPDATA",
        "TEMP",
        "TMP",
        "PROCESSOR_ARCHITECTURE",
        "RAYON_NUM_THREADS",
        "PATH",
        "XDG_RUNTIME_DIR",
        "DBUS_SESSION_BUS_ADDRESS",
        "__CF_USER_TEXT_ENCODING",
        "LC_CTYPE",
        # systemd-run adds the scope's own random ID where a user systemd works.
        "INVOCATION_ID",
    }
    assert {name.upper() for name in names} <= {name.upper() for name in allowed}


def test_memory_past_the_cap_is_refused(sandbox: Sandbox, tmp_path: Path) -> None:
    from beatneat.application.plugin_process import HOST_OVERHEAD_MB

    session = _runtime(sandbox, PROBE).open(_plugin(tmp_path / "plugin"), LIMITS, Services())
    try:
        output = session.run_batch(
            "title-spacing",
            [VIEW],
            {"probe": "memory", "megabytes": LIMITS.memory_mb + HOST_OVERHEAD_MB + 256},
        )
        assert output.findings[0]["blocked"]
    except PluginBatchFailed as failure:
        # The system stopped the child instead: contained all the same.
        assert failure.kind in {"memory", "crash"}
    finally:
        session.close()


# -- through the host: journaled, and the run goes on -----------------------------------------


@pytest.fixture
def session_factory(tmp_path: Path) -> Iterator[SessionFactory]:
    engine = create_database(tmp_path / "inventory.sqlite3")
    try:
        yield create_session_factory(engine)
    finally:
        engine.dispose()


def _installed(session_factory: SessionFactory, digest: str) -> InstalledPlugin:
    manifest = parse_manifest(manifest_text())
    plugin = InstalledPlugin(
        id="example-tag-tidy",
        name="Example Tag Tidy",
        version="1.2.0",
        origin="reviewed",
        state="enabled",
        approval="one_at_a_time",
        package_sha256="a" * 64,
        manifest=manifest.document(),
        grants=grants_from_keys(["library_metadata:tags", "propose_tags:title"]).document(),
        limits={},
        installed_at=NOW,
        updated_at=NOW,
        reviewed={
            "permissions": manifest.permissions.document(),
            "limits": {},
            "component_sha256": digest,
        },
    )
    with session_factory.begin() as session:
        PluginRepository(session).save(plugin)
    return plugin


def _track(session_factory: SessionFactory) -> Path:
    from beatneat.db.models import InventoryRecordModel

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
                artwork_count=1,
            )
        )
    return path


@pytest.mark.parametrize(
    ("probe", "kind"), [("crash", "crash"), ("hang", "timeout"), ("spin", "timeout")]
)
def test_a_child_that_crashes_or_hangs_costs_one_batch(
    sandbox: Sandbox, tmp_path: Path, session_factory: SessionFactory, probe: str, kind: str
) -> None:
    folder = tmp_path / "plugin"
    runtime_plugin = _plugin(folder)
    plugin = _installed(session_factory, runtime_plugin.component_sha256)
    path = _track(session_factory)
    # Each batch has 5 s (the shortest Time per batch); the session's start has 30 s, so a
    # loaded computer's slow start never decides the outcome.
    settings = UserSettings(plugins_allowed="reviewed", plugin_batch_time_limit_seconds=5)
    runtime = _runtime(sandbox, PROBE)
    broker = PluginBroker(session_factory, plugin=plugin, clock=lambda: NOW)
    session = runtime.open(runtime_plugin, STARTING, broker)
    arguments: dict[str, Any] = {
        "plugin": plugin,
        "contribution": "title-spacing",
        "paths": [path],
        "runtime": runtime,
        "settings": settings,
        "run_id": "run-1",
        "folder": folder,
        "session": session,
        "broker": broker,
        "clock": lambda: NOW,
        "trust": trust_for(plugin),
    }
    try:
        started = time.monotonic()
        failed = run_batch(session_factory, options={"probe": probe}, **arguments)
        assert failed.failed == kind and time.monotonic() - started < 30
        # The next batch of the same run starts a fresh child and answers. (The probe's report
        # is no plugin finding, so the host, which reads findings strictly, refuses it.)
        after = run_batch(session_factory, options={"probe": "environment"}, **arguments)
        assert after.failed is None and after.refused_outputs == 1 and not after.findings
    finally:
        session.close()
    with session_factory() as reader:
        entries, _total = PluginRepository(reader).journal()
    failures = [entry for entry in entries if entry.event == "batch_failed"]
    assert [entry.details["kind"] for entry in failures] == [kind]


def test_a_reviewed_entry_can_require_the_os_layer(sandbox: Sandbox, tmp_path: Path) -> None:
    required = replace(_plugin(tmp_path / "required"), require_os_layer=True)
    session = _runtime(sandbox).open(required, LIMITS, Services())
    session.close()
    alone = ProcessRuntime(launcher=PlainLauncher(), allow_single_layer=True)
    with pytest.raises(PluginRuntimeUnavailable, match="operating system's sandbox"):
        alone.open(required, LIMITS, Services())
    assert OS_LAYER_REQUIRED.startswith("The reviewed list requires")
