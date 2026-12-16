"""Plugins that propose, phase 2: the WebAssembly host and its hostile components.

The components in ``tests/plugin_components`` are hand-written WebAssembly text built byte for
byte (``scripts/plugin_test_components.py``). The network is a fake transport: no test reaches
it. Needs the ``plugins`` add-on (wasmtime); without it these tests skip and the host fails
closed (``test_plugin_broker.py`` covers that).
"""

from __future__ import annotations

import hashlib
import shutil
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("wasmtime", reason="the plugins add-on (wasmtime) is not installed")

from scripts.plugin_test_components import COMPONENTS, stale
from sqlalchemy import select
from tests.plugin_fixtures import manifest_text, trust_for

from beatneat.application import plugin_wasm
from beatneat.application.plugin_broker import PluginBroker
from beatneat.application.plugin_host import run_batch
from beatneat.application.plugin_runtime import (
    PluginBatchFailed,
    PluginRuntimeUnavailable,
    RuntimeLimits,
    RuntimePlugin,
    TrackView,
)
from beatneat.application.plugin_wasm import WasmRuntime
from beatneat.config import UserSettings
from beatneat.db.engine import (
    SessionFactory,
    create_database,
    create_session_factory,
)
from beatneat.db.models import InventoryRecordModel
from beatneat.db.plugin_repository import InstalledPlugin, PluginRepository
from beatneat.db.repositories import normalize_path
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.plugin_manifest import grants_from_keys, parse_manifest
from beatneat.providers.http import HttpRequest, HttpResponse

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
HOST = "catalogue.example.test"
LIMITS = RuntimeLimits(batch_seconds=5, memory_mb=64)
VIEW = TrackView("t1", {"title": "Example  Title", "artist": "An Example Band"})
_PERMISSIONS = (
    'library_metadata = "tags"\npropose_tags = ["title"]\nwrite_reports = true\n'
    f'network = ["{HOST}"]\n'
)


@dataclass
class FakeTransport:
    """The only network these tests have: it records each request and answers JSON."""

    requests: list[HttpRequest] = field(default_factory=list)
    final_url: str | None = None
    content_type: str = "application/json"

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        return HttpResponse(
            200, {"content-type": self.content_type}, b'{"records": []}', self.final_url
        )


@pytest.fixture
def session_factory(tmp_path: Path) -> Iterator[SessionFactory]:
    engine = create_database(tmp_path / "inventory.sqlite3")
    try:
        yield create_session_factory(engine)
    finally:
        engine.dispose()


def _plugin(session_factory: SessionFactory, *, grants: list[str] | None = None) -> InstalledPlugin:
    manifest = parse_manifest(manifest_text(permissions=_PERMISSIONS))
    plugin = InstalledPlugin(
        id="example-tag-tidy",
        name="Example Tag Tidy",
        version="1.2.0",
        origin="reviewed",
        state="enabled",
        approval="one_at_a_time",
        package_sha256="a" * 64,
        manifest=manifest.document(),
        grants=grants_from_keys(
            grants
            if grants is not None
            else ["library_metadata:tags", "propose_tags:title", f"network:{HOST}"]
        ).document(),
        limits={},
        installed_at=NOW,
        updated_at=NOW,
        reviewed={"permissions": manifest.permissions.document(), "limits": {}},
    )
    with session_factory.begin() as session:
        PluginRepository(session).save(plugin)
    return plugin


def _folder(tmp_path: Path, name: str) -> tuple[Path, str]:
    folder = tmp_path / "installed" / name
    folder.mkdir(parents=True)
    shutil.copyfile(COMPONENTS / f"{name}.wasm", folder / "plugin.wasm")
    return folder, hashlib.sha256((folder / "plugin.wasm").read_bytes()).hexdigest()


def _runtime_plugin(
    tmp_path: Path, name: str, plugin: InstalledPlugin, **changes: Any
) -> RuntimePlugin:
    folder, digest = _folder(tmp_path, name)
    values: dict[str, Any] = {
        "id": plugin.id,
        "version": plugin.version,
        "folder": folder,
        "component_sha256": digest,
        "manifest": parse_manifest(manifest_text(permissions=_PERMISSIONS)),
        "grants": grants_from_keys(["library_metadata:tags", "propose_tags:title"]),
    }
    values.update(changes)
    return RuntimePlugin(**values)


def _open(
    tmp_path: Path,
    session_factory: SessionFactory,
    name: str,
    *,
    limits: RuntimeLimits = LIMITS,
    transport: FakeTransport | None = None,
    grants: list[str] | None = None,
) -> tuple[Any, PluginBroker, FakeTransport]:
    plugin = _plugin(session_factory, grants=grants)
    transport = transport or FakeTransport()
    broker = PluginBroker(
        session_factory,
        plugin=plugin,
        transport=transport,
        min_interval_seconds=0,
        clock=lambda: NOW,
    )
    session = WasmRuntime(allow_single_layer=True).open(
        _runtime_plugin(tmp_path, name, plugin), limits, broker
    )
    return session, broker, transport


def test_the_committed_components_are_exactly_what_their_sources_build() -> None:
    assert sorted(path.stem for path in COMPONENTS.glob("*.wat")) == sorted(
        path.stem for path in COMPONENTS.glob("*.wasm")
    )
    assert stale() == []


def test_a_well_behaved_component_proposes_logs_stores_and_reports_progress(
    tmp_path: Path, session_factory: SessionFactory
) -> None:
    session, broker, transport = _open(tmp_path, session_factory, "tidy-title")
    output = session.run_batch("title-spacing", [VIEW], {})
    assert output.proposals == (
        {
            "track": "t1",
            "fields": {"title": "Example Title"},
            "reason": "The title has doubled spaces.",
        },
    )
    assert broker.logs == ("info: checking titles",)
    assert broker.last_progress == (1, 1)
    # The batch's store write is held apart until the batch is kept, then committed.
    assert broker.pending_store == {"runs": 1}
    with session_factory() as reader:
        assert PluginRepository(reader).store_get("example-tag-tidy", "runs") is None
    broker.commit_store()
    with session_factory() as reader:
        assert PluginRepository(reader).store_get("example-tag-tidy", "runs") == 1
    assert session.finish("title-spacing").proposals == ()
    session.close()
    assert transport.requests == []


def test_an_endless_loop_stops_at_the_epoch_deadline_and_the_next_batch_restarts(
    tmp_path: Path, session_factory: SessionFactory
) -> None:
    session, _broker, _transport = _open(
        tmp_path, session_factory, "loop", limits=RuntimeLimits(batch_seconds=1, memory_mb=64)
    )
    started = time.monotonic()
    with pytest.raises(PluginBatchFailed) as failed:
        session.run_batch("title-spacing", [VIEW], {})
    assert failed.value.kind == "timeout"
    assert "longer than its 1 s" in failed.value.reason
    assert time.monotonic() - started < 15
    # A fresh instance answers the next call.
    assert session.finish("title-spacing").proposals == ()
    session.close()


def test_memory_past_the_cap_is_refused(tmp_path: Path, session_factory: SessionFactory) -> None:
    capped, _broker, _transport = _open(
        tmp_path, session_factory, "memory-hog", limits=RuntimeLimits(batch_seconds=5, memory_mb=8)
    )
    # The store refuses the growth past 8 MB; this component then traps, as it was written to.
    with pytest.raises(PluginBatchFailed) as failed:
        capped.run_batch("title-spacing", [VIEW], {})
    assert failed.value.kind == "trap"
    capped.close()
    roomy, _broker, _transport = _open(
        tmp_path / "roomy",
        session_factory,
        "memory-hog",
        limits=RuntimeLimits(batch_seconds=5, memory_mb=64),
    )
    # The same component with a cap it fits in runs.
    assert roomy.run_batch("title-spacing", [VIEW], {}).proposals == ()
    roomy.close()


def test_a_component_that_starts_past_the_cap_never_starts(
    tmp_path: Path, session_factory: SessionFactory
) -> None:
    with pytest.raises(PluginBatchFailed) as failed:
        _open(
            tmp_path,
            session_factory,
            "big-memory",
            limits=RuntimeLimits(batch_seconds=5, memory_mb=8),
        )
    assert failed.value.kind == "memory"
    assert failed.value.reason == (
        "The plugin needed more than its 8 MB of memory and was stopped."
    )
    session, _broker, _transport = _open(
        tmp_path / "roomy", session_factory, "big-memory", limits=LIMITS
    )
    session.close()


def test_an_undeclared_host_is_refused_and_never_reached(
    tmp_path: Path, session_factory: SessionFactory
) -> None:
    session, broker, transport = _open(tmp_path, session_factory, "undeclared-host")
    assert session.run_batch("title-spacing", [VIEW], {}).proposals == ()
    assert transport.requests == []
    [refusal] = broker.refusals
    assert (refusal.kind, refusal.host) == ("fetch", "evil.example.org")
    assert "titles" not in refusal.reason
    session.close()


def test_a_declared_and_granted_host_is_fetched_by_the_host(
    tmp_path: Path, session_factory: SessionFactory
) -> None:
    session, broker, transport = _open(tmp_path, session_factory, "fetch-declared")
    session.run_batch("title-spacing", [VIEW], {})
    [request] = transport.requests
    assert (request.method, request.url) == ("GET", f"https://{HOST}/records/1")
    assert request.headers["User-Agent"] == "MP3-Cleaner-plugin/example-tag-tidy/1.2.0"
    assert request.maximum_response_bytes == 5_000_000
    assert broker.refusals == ()
    session.close()
    # Declared but not granted: refused, never sent.
    ungranted, broker, transport = _open(
        tmp_path / "ungranted",
        session_factory,
        "fetch-declared",
        grants=["library_metadata:tags", "propose_tags:title"],
    )
    ungranted.run_batch("title-spacing", [VIEW], {})
    assert transport.requests == [] and broker.refusals[0].host == HOST
    ungranted.close()


@pytest.mark.parametrize(
    ("component", "message"),
    [("malformed", "not valid JSON"), ("oversized-frame", "larger than 1 MiB")],
)
def test_malformed_and_oversized_frames_fail_the_batch(
    tmp_path: Path, session_factory: SessionFactory, component: str, message: str
) -> None:
    session, broker, _transport = _open(tmp_path, session_factory, component)
    with pytest.raises(PluginBatchFailed, match=message) as failed:
        session.run_batch("title-spacing", [VIEW], {})
    assert failed.value.kind == "protocol"
    if component == "malformed":
        assert broker.refusals[0].kind == "malformed"
    session.close()


def test_a_trap_mid_batch_fails_it_after_its_requests(
    tmp_path: Path, session_factory: SessionFactory
) -> None:
    session, broker, _transport = _open(tmp_path, session_factory, "trap")
    with pytest.raises(PluginBatchFailed) as failed:
        session.run_batch("title-spacing", [VIEW], {})
    assert failed.value.kind == "trap"
    assert failed.value.reason == "The plugin stopped with an error."
    assert broker.logs == ("warning: about to fail",)
    session.close()


def test_the_component_must_be_the_reviewed_one_and_valid(
    tmp_path: Path, session_factory: SessionFactory
) -> None:
    plugin = _plugin(session_factory)
    broker = PluginBroker(session_factory, plugin=plugin, transport=FakeTransport())
    runtime = WasmRuntime(allow_single_layer=True)
    other = _runtime_plugin(tmp_path, "tidy-title", plugin, component_sha256="0" * 64)
    with pytest.raises(PluginBatchFailed, match="not the reviewed component"):
        runtime.open(other, LIMITS, broker)
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "plugin.wasm").write_bytes(b"\x00asm\x0d\x00\x01\x00 not a component")
    invalid = _runtime_plugin(
        tmp_path / "x", "tidy-title", plugin, folder=broken, component_sha256=""
    )
    with pytest.raises(PluginBatchFailed, match="not a valid WebAssembly component") as failed:
        runtime.open(invalid, LIMITS, broker)
    assert failed.value.kind == "start"
    required = _runtime_plugin(tmp_path / "y", "tidy-title", plugin, require_os_layer=True)
    with pytest.raises(PluginRuntimeUnavailable, match="operating system's sandbox"):
        runtime.open(required, LIMITS, broker)


def test_a_batch_too_large_to_send_fails_without_reaching_the_plugin(
    tmp_path: Path, session_factory: SessionFactory
) -> None:
    session, broker, _transport = _open(tmp_path, session_factory, "tidy-title")
    huge = TrackView("t1", {"title": "x" * (1024 * 1024)})
    with pytest.raises(PluginBatchFailed, match="was not sent") as failed:
        session.run_batch("title-spacing", [huge], {})
    assert failed.value.kind == "protocol"
    assert broker.logs == ()
    # The instance is untouched and answers the next batch.
    assert session.run_batch("title-spacing", [VIEW], {}).proposals
    session.close()


def test_where_webassembly_may_run_alone() -> None:
    assert WasmRuntime(platform="linux").availability().available is True
    assert WasmRuntime(platform="darwin").availability().available is True
    windows = WasmRuntime(platform="win32").availability()
    assert windows.available is False
    assert windows.reason == plugin_wasm.WINDOWS_NEEDS_BOTH
    assert windows.layers["wasm"] is True and windows.layers["missing"] == ["os"]


def test_without_the_add_on_the_host_fails_closed(
    tmp_path: Path, session_factory: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(plugin_wasm, "wasmtime_module", lambda: None)
    runtime = WasmRuntime(allow_single_layer=True)
    assert runtime.availability().reason == plugin_wasm.EXTRA_MISSING
    plugin = _plugin(session_factory)
    broker = PluginBroker(session_factory, plugin=plugin, transport=FakeTransport())
    with pytest.raises(PluginRuntimeUnavailable, match="plugins add-on"):
        runtime.open(_runtime_plugin(tmp_path, "tidy-title", plugin), LIMITS, broker)


# -- through the host: the journal, Review and the sink ---------------------------------------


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


def _host_batch(
    tmp_path: Path, session_factory: SessionFactory, component: str
) -> tuple[Any, list[str]]:
    path = _track(session_factory)
    plugin = _plugin(session_factory)
    folder, digest = _folder(tmp_path, component)
    plugin = InstalledPlugin(
        **{
            **{name: getattr(plugin, name) for name in plugin.__dataclass_fields__},
            "reviewed": {**dict(plugin.reviewed or {}), "component_sha256": digest},
        }
    )
    with session_factory.begin() as session:
        plugin = PluginRepository(session).save(plugin)
    report = run_batch(
        session_factory,
        plugin=plugin,
        contribution="title-spacing",
        paths=[path],
        runtime=WasmRuntime(allow_single_layer=True),
        settings=UserSettings(plugins_allowed="reviewed", plugin_batch_time_limit_seconds=5),
        run_id="run-1",
        folder=folder,
        transport=FakeTransport(),
        clock=lambda: NOW,
        trust=trust_for(plugin),
    )
    with session_factory() as session:
        entries, _total = PluginRepository(session).journal()
    return report, [entry.event for entry in reversed(entries)]


def test_a_component_batch_puts_a_badged_proposal_into_review(
    tmp_path: Path, session_factory: SessionFactory
) -> None:
    report, events = _host_batch(tmp_path, session_factory, "tidy-title")
    assert report.failed is None and report.proposals.recorded == 1
    assert events == ["proposals_recorded"]
    with session_factory() as session:
        [item] = IdentificationReviewRepository(session).list_full_queue()
    assert item.provider == "plugin:example-tag-tidy"
    assert item.reason.startswith("From a plugin \u00b7 Example Tag Tidy 1.2.0")


@pytest.mark.parametrize(("component", "kind"), [("trap", "trap"), ("malformed", "protocol")])
def test_a_failed_batch_is_journaled_and_stores_nothing(
    tmp_path: Path, session_factory: SessionFactory, component: str, kind: str
) -> None:
    report, events = _host_batch(tmp_path, session_factory, component)
    assert report.failed == kind and report.proposals.recorded == 0
    assert report.proposals.skipped == 1
    assert events[-1] == "batch_failed"
    with session_factory() as session:
        assert IdentificationReviewRepository(session).list_full_queue() == []


def test_a_refused_request_is_journaled_with_the_host_only(
    tmp_path: Path, session_factory: SessionFactory
) -> None:
    report, events = _host_batch(tmp_path, session_factory, "undeclared-host")
    assert report.refused_requests == 1 and events == ["request_refused"]
    with session_factory() as session:
        entries, _total = PluginRepository(session).journal()
    details = entries[0].details
    assert details["host"] == "evil.example.org" and "collect" not in str(details)


def test_an_oversized_proposal_is_refused_and_journaled(
    tmp_path: Path, session_factory: SessionFactory
) -> None:
    report, events = _host_batch(tmp_path, session_factory, "long-reason")
    assert report.proposals.refused == 1 and report.proposals.recorded == 0
    assert "proposal_refused" in events
    with session_factory() as session:
        assert IdentificationReviewRepository(session).list_full_queue() == []
