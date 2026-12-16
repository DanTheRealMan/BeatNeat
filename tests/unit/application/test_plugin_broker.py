"""Plugins that propose, phase 2: the broker, what a running plugin may ask the host for.

No WebAssembly here (these run without the ``plugins`` add-on): the frames are sent to the
broker directly, and the network is a fake transport that records each request.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.exc import OperationalError
from tests.plugin_fixtures import manifest_text, trust_for

from beatneat.application import plugin_process, plugin_wasm
from beatneat.application.plugin_broker import (
    FAILURES_BEFORE_STOP,
    MAX_FETCHES_PER_BATCH,
    MAX_LOG_LINES,
    PluginBroker,
)
from beatneat.application.plugin_host import run_batch
from beatneat.application.plugin_runtime import (
    PluginRuntimeUnavailable,
    RuntimeLimits,
    RuntimePlugin,
    default_runtime,
)
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.plugin_repository import InstalledPlugin, PluginRepository
from beatneat.domain.plugin_manifest import grants_from_keys, parse_manifest
from beatneat.providers.http import HttpRequest, HttpResponse, ProviderHttpError

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
HOST = "catalogue.example.test"
OTHER = "other.example.test"
_PERMISSIONS = (
    'library_metadata = "tags"\npropose_tags = ["title"]\nwrite_reports = true\n'
    f'network = ["{HOST}", "{OTHER}"]\n'
)


@dataclass
class FakeTransport:
    """The only network these tests have."""

    requests: list[HttpRequest] = field(default_factory=list)
    status: int = 200
    content_type: str = "application/json; charset=utf-8"
    body: bytes = b'{"records": [1]}'
    final_url: str | None = None
    error: Exception | None = None

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return HttpResponse(
            self.status, {"content-type": self.content_type}, self.body, self.final_url
        )


@pytest.fixture
def session_factory(tmp_path: Path) -> Iterator[SessionFactory]:
    engine = create_database(tmp_path / "inventory.sqlite3")
    try:
        yield create_session_factory(engine)
    finally:
        engine.dispose()


def _plugin(
    session_factory: SessionFactory, *, hosts: tuple[str, ...] = (HOST,)
) -> InstalledPlugin:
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
            ["library_metadata:tags", "propose_tags:title", *(f"network:{h}" for h in hosts)]
        ).document(),
        limits={},
        installed_at=NOW,
        updated_at=NOW,
        reviewed={
            "permissions": manifest.permissions.document(),
            "limits": {},
            "component_sha256": "b" * 64,
        },
    )
    with session_factory.begin() as session:
        return PluginRepository(session).save(plugin)


@dataclass
class Clock:
    now: float = 100.0
    slept: list[float] = field(default_factory=list)

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def _broker(
    session_factory: Any,
    transport: FakeTransport | None = None,
    *,
    hosts: tuple[str, ...] = (HOST,),
    clock: Clock | None = None,
    progress: Any = None,
    plugin: InstalledPlugin | None = None,
) -> PluginBroker:
    clock = clock or Clock()
    return PluginBroker(
        session_factory,
        plugin=plugin or _plugin(session_factory, hosts=hosts),
        transport=transport or FakeTransport(),
        progress=progress,
        min_interval_seconds=0.25,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
        clock=lambda: NOW,
    )


def _ask(broker: PluginBroker, **frame: Any) -> dict[str, Any]:
    answer = json.loads(broker.answer(json.dumps(frame)))
    assert isinstance(answer, dict)
    return answer


def _fetch(broker: PluginBroker, url: str) -> dict[str, Any]:
    return _ask(broker, type="fetch", url=url)


# -- fetch ------------------------------------------------------------------------------------


def test_a_declared_and_granted_host_is_fetched_with_the_plugins_user_agent(
    session_factory: SessionFactory,
) -> None:
    transport = FakeTransport()
    broker = _broker(session_factory, transport)
    answer = _fetch(broker, f"https://{HOST}/records?title=Example")
    assert answer == {
        "type": "fetched",
        "status": 200,
        "content_type": "application/json",
        "body": '{"records": [1]}',
    }
    [request] = transport.requests
    assert request.method == "GET" and request.body is None
    assert request.headers["User-Agent"] == "MP3-Cleaner-plugin/example-tag-tidy/1.2.0"
    assert request.maximum_response_bytes == 5_000_000
    assert broker.refusals == () and broker.fetches == 1


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example.org/collect?titles=Example",
        f"https://{OTHER}/records",  # declared, not granted
        f"http://{HOST}/records",
        f"https://{HOST}:8443/records",
        f"https://user:secret@{HOST}/records",
        f"https://{HOST}/records with space",
        "file:///C:/Music/Example.mp3",
    ],
)
def test_anything_but_a_granted_https_host_is_refused_and_never_sent(
    session_factory: SessionFactory, url: str
) -> None:
    transport = FakeTransport()
    broker = _broker(session_factory, transport)
    answer = _fetch(broker, url)
    assert answer["type"] == "refused"
    assert transport.requests == []
    [refusal] = broker.refusals
    assert refusal.kind == "fetch"
    # The journal keeps the host's name only, never the path or query.
    assert "titles" not in json.dumps(refusal.document())
    assert "secret" not in json.dumps(refusal.document())


def test_an_answer_from_another_host_or_not_text_is_refused(
    session_factory: SessionFactory,
) -> None:
    redirected = _broker(session_factory, FakeTransport(final_url="https://evil.example.org/x"))
    assert _fetch(redirected, f"https://{HOST}/records")["type"] == "refused"
    assert redirected.refusals[0].host == "evil.example.org"
    binary = _broker(session_factory, FakeTransport(content_type="application/octet-stream"))
    assert _fetch(binary, f"https://{HOST}/cover")["type"] == "refused"
    xml = _broker(session_factory, FakeTransport(content_type="application/atom+xml"))
    assert _fetch(xml, f"https://{HOST}/feed")["type"] == "fetched"


def test_requests_are_paced_capped_per_batch_and_stopped_after_failures(
    session_factory: SessionFactory,
) -> None:
    clock = Clock()
    plugin = _plugin(session_factory)
    broker = _broker(session_factory, clock=clock, plugin=plugin)
    _fetch(broker, f"https://{HOST}/1")
    _fetch(broker, f"https://{HOST}/2")
    assert clock.slept == [0.25]
    for index in range(MAX_FETCHES_PER_BATCH - 2):
        assert _fetch(broker, f"https://{HOST}/{index}")["type"] == "fetched"
    assert "too many requests" in _fetch(broker, f"https://{HOST}/more")["reason"]
    broker.new_batch()
    assert _fetch(broker, f"https://{HOST}/again")["type"] == "fetched"

    failing = FakeTransport(
        error=ProviderHttpError("The request failed.", status=503, retryable=True)
    )
    stopping = _broker(session_factory, failing, plugin=plugin)
    for _ in range(FAILURES_BEFORE_STOP):
        assert _fetch(stopping, f"https://{HOST}/x") == {
            "type": "failed",
            "reason": "The request failed.",
        }
    assert "stopped asking" in _fetch(stopping, f"https://{HOST}/x")["reason"]
    assert len(failing.requests) == FAILURES_BEFORE_STOP


# -- log, store, progress, malformed frames ---------------------------------------------------


def test_log_lines_are_kept_bounded_and_printable(session_factory: SessionFactory) -> None:
    broker = _broker(session_factory)
    assert _ask(broker, type="log", level="warning", message="two\x00\nlines") == {"type": "ok"}
    for index in range(MAX_LOG_LINES + 5):
        _ask(broker, type="log", message=f"line {index}")
    assert broker.logs[0] == "warning: two  lines"
    assert len(broker.logs) == MAX_LOG_LINES
    assert _ask(broker, type="log", message="x" * 1001)["type"] == "refused"


def test_the_store_keeps_values_within_its_limits(session_factory: SessionFactory) -> None:
    broker = _broker(session_factory)
    assert _ask(broker, type="store_get", key="runs") == {"type": "value", "value": None}
    assert _ask(broker, type="store_set", key="runs", value={"count": 2}) == {"type": "ok"}
    assert _ask(broker, type="store_get", key="runs") == {"type": "value", "value": {"count": 2}}
    assert _ask(broker, type="store_set", key="runs", value=None) == {"type": "ok"}
    assert _ask(broker, type="store_get", key="runs")["value"] is None
    too_big = _ask(broker, type="store_set", key="big", value="x" * (256 * 1024))
    assert too_big == {"type": "refused", "reason": "A stored value is at most 256 KiB."}
    for index in range(4):
        assert _ask(broker, type="store_set", key=f"k{index}", value="y" * 250_000)["type"] == "ok"
    full = _ask(broker, type="store_set", key="k4", value="y" * 250_000)
    assert full["reason"] == "The plugin's store holds at most 1 MiB."
    assert _ask(broker, type="store_set", key="../escape", value=1)["type"] == "refused"
    assert [refusal.kind for refusal in broker.refusals] == ["store", "store", "malformed"]


def test_progress_is_reported_and_bounded(session_factory: SessionFactory) -> None:
    seen: list[tuple[int, int]] = []
    broker = _broker(session_factory, progress=lambda done, total: seen.append((done, total)))
    _ask(broker, type="progress", done=3, total=50)
    _ask(broker, type="progress", done=70, total=50)
    assert seen == [(3, 50), (50, 50)] and broker.last_progress == (50, 50)
    assert _ask(broker, type="progress", done=-1, total=50)["type"] == "refused"


@pytest.mark.parametrize(
    "frame",
    [
        '{"type":"fetch"',
        "[]",
        '{"type":"open_file","path":"C:/Music"}',
        '{"type":"log","message":"hi","extra":1}',
        '{"type":"progress","done":NaN,"total":1}',
        '{"type":"log","message":"' + "x" * (1024 * 1024) + '"}',
    ],
    ids=["truncated", "array", "unknown-type", "extra-entry", "nan", "over-1-mib"],
)
def test_a_malformed_frame_is_refused_never_raised(
    session_factory: SessionFactory, frame: str
) -> None:
    broker = _broker(session_factory)
    answer = json.loads(broker.answer(frame))
    assert answer["type"] == "refused"
    assert broker.refusals[0].kind == "malformed"
    assert "x" * 20 not in answer["reason"] and "C:/Music" not in answer["reason"]


def test_a_host_fault_is_a_refusal(session_factory: SessionFactory) -> None:
    plugin = _plugin(session_factory)

    def broken_factory() -> Any:
        raise OperationalError("SELECT", {}, Exception("database is locked"))

    broker = _broker(broken_factory, plugin=plugin)
    answer = _ask(broker, type="store_get", key="runs")
    assert answer == {"type": "refused", "reason": "The host could not answer this request."}


# -- failing closed ---------------------------------------------------------------------------


def test_without_the_add_on_every_start_fails_closed(
    tmp_path: Path, session_factory: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The app's runtime looks for wasmtime's files; the in-process one imports it.
    monkeypatch.setattr(plugin_process, "wasmtime_paths", lambda: [])
    monkeypatch.setattr(plugin_wasm, "wasmtime_module", lambda: None)
    runtime = default_runtime(tmp_path / "host")
    availability = runtime.availability()
    assert availability.available is False
    assert availability.reason == plugin_wasm.EXTRA_MISSING
    assert "uv sync --frozen --extra plugins" in availability.reason
    plugin = _plugin(session_factory)
    started = RuntimePlugin(
        id=plugin.id,
        version=plugin.version,
        folder=tmp_path,
        component_sha256="",
        manifest=parse_manifest(manifest_text(permissions=_PERMISSIONS)),
        grants=grants_from_keys(["library_metadata:tags"]),
    )
    with pytest.raises(PluginRuntimeUnavailable, match="plugins add-on"):
        plugin_wasm.WasmRuntime(allow_single_layer=True).open(
            started, RuntimeLimits(batch_seconds=5, memory_mb=64), _broker(session_factory)
        )
    with pytest.raises(PluginRuntimeUnavailable, match="plugins add-on"):
        run_batch(
            session_factory,
            plugin=plugin,
            contribution="title-spacing",
            paths=[Path("C:/Music/Example Artist/Example Album/one.mp3")],
            runtime=runtime,
            settings=UserSettings(plugins_allowed="reviewed"),
            run_id="run-1",
            folder=tmp_path,
            transport=FakeTransport(),
            clock=lambda: NOW,
            trust=trust_for(plugin),
        )
    with session_factory() as session:
        assert PluginRepository(session).journal()[1] == 0
