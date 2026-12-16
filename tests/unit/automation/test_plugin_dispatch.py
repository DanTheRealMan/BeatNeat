"""Plugins that propose, phase 5 part 2: plugin dispatch on the shared job controls.

``library.plugins.run`` is an operation run: Pause holds before the next batch and keeps its
place, Continue goes on with the next batch (after a restart too) and never repeats or skips
one, Cancel ends it and discards its place, and ``operations.runs.stop`` is the deprecated alias
of Pause. Its progress is "X of Y tracks done · N%" with ``done``, ``total``, ``percent`` and
``eta_seconds``. Its plan is frozen in the run's folder, a process that loses the writer keeps
nothing of the batch and pauses by itself, proposals reach Review badged, and a source's evidence
is kept for Deep Research. A scripted fake session stands in for the WebAssembly plugin; the
host, the run framework, the database and the files are the app's own. Invented tags only.

T0994 (Codex's review of 339f1a757): a batch is one durable step with its receipt, so an
interrupted Continue never sends a committed batch again and a run interrupted before its first
saved place still continues; the finish and every journal keep nothing once the writer is gone;
a planned slot is bound to its library record and a changed record keeps nothing; a slot whose
track is gone counts done and skipped; results read only the committed outputs, a page at a time.

T0998 (Codex): a run's commits are bound to the writer acquisition it was admitted under, checked
inside each commit, so a takeover this process has not noticed yet (its cached state and its
``lease.held`` still say ready) keeps nothing and pauses the run with its place kept.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, text
from tests.plugin_fixtures import manifest_text, trust_for

from beatneat.application.plugin_runtime import (
    BatchOutput,
    Deadline,
    HostServices,
    PluginBatchFailed,
    RuntimeAvailability,
    RuntimeLimits,
    RuntimePlugin,
    TrackView,
)
from beatneat.automation.plugin_runs import (
    EMPTY_SCOPE,
    PLUGIN_RESULTS,
    PLUGIN_RUN,
    RUN_FOLDER_ARGUMENT,
    WRITER_REQUIRED,
    PluginRunOperations,
)
from beatneat.automation.runs import RUN_SPECS, _RunState, checkpoint_of
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.operation_run_repository import OperationRunRepository
from beatneat.db.plugin_repository import InstalledPlugin, PluginRepository
from beatneat.db.repositories import RootRepository, normalize_path
from beatneat.db.writer_lease import WriterLease
from beatneat.domain.plugin_manifest import grants_from_keys, parse_manifest
from beatneat.domain.plugin_provider import PLUGIN_BADGE_PREFIX
from beatneat.domain.scope import ScanRoot

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
HOST = "catalogue.example.test"
CONTRIBUTIONS = (
    '[[contributions]]\nkind = "check"\nkey = "check"\nname = "A check"\nentry = "check"\n'
    'proposes = ["title"]\n'
    '\n[[contributions]]\nkind = "source"\nkey = "years"\nname = "Release years"\n'
    'entry = "years"\n'
)
PERMISSIONS = f'library_metadata = "tags"\npropose_tags = ["title"]\nnetwork = ["{HOST}"]\n'

Answer = Callable[[str, Sequence[TrackView]], BatchOutput]


@dataclass
class _Session:
    answer: Answer
    seen: list[str] = field(default_factory=list)
    closed: int = 0
    # The host's services (the broker) the runtime was opened with: a batch may store values.
    services: Any = None
    # T0994: what the plugin does when it finishes (None: it sends nothing).
    finisher: Callable[[], BatchOutput] | None = None

    def run_batch(
        self,
        contribution: str,
        views: Sequence[TrackView],
        options: Mapping[str, Any],
        deadline: Deadline | None = None,
        context: Mapping[str, Any] | None = None,
    ) -> BatchOutput:
        self.seen.extend(str(view.values.get("title")) for view in views)
        return self.answer(contribution, views)

    def finish(
        self,
        contribution: str,
        deadline: Deadline | None = None,
        context: Mapping[str, Any] | None = None,
    ) -> BatchOutput:
        return BatchOutput() if self.finisher is None else self.finisher()

    def rebind(self, plugin: RuntimePlugin) -> None:
        return None

    def close(self) -> None:
        self.closed += 1


@dataclass
class _Runtime:
    session: _Session
    opened: int = 0

    def availability(self) -> RuntimeAvailability:
        return RuntimeAvailability(True, "A scripted runtime for tests.", {"wasm": "fake"})

    def open(
        self,
        plugin: RuntimePlugin,
        limits: RuntimeLimits,
        services: HostServices,
        deadline: Deadline | None = None,
    ) -> _Session:
        self.opened += 1
        self.session.services = services
        return self.session


def _plugin(service: AutomationService) -> InstalledPlugin:
    manifest = parse_manifest(manifest_text(permissions=PERMISSIONS, contributions=CONTRIBUTIONS))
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
            ["library_metadata:tags", "propose_tags:title", f"network:{HOST}"]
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
    with service.session_factory.begin() as session:
        return PluginRepository(session).save(plugin)


def _tracks(service: AutomationService, root: Path, count: int, *, album: str) -> list[Path]:
    paths = []
    with service.session_factory.begin() as session:
        for number in range(1, count + 1):
            path = root / "Invented Band" / album / f"{number:03d}.mp3"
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
                    title=f"{album} Piece {number}",
                    artist="Invented Band",
                    album=album,
                    track_number=number,
                    artwork_count=0,
                )
            )
            paths.append(path)
    return paths


def _store_set(session: _Session, key: str, value: Any) -> None:
    session.services.answer(json.dumps({"type": "store_set", "key": key, "value": value}))


def _store_get(session: _Session, key: str) -> Any:
    answer = json.loads(session.services.answer(json.dumps({"type": "store_get", "key": key})))
    return answer.get("value")


def _stored_value(service: AutomationService, key: str) -> Any:
    with service.session_factory() as session:
        return PluginRepository(session).store_get("example-tag-tidy", key)


@dataclass
class _Library:
    service: AutomationService
    root: Path
    plugin: InstalledPlugin
    session: _Session
    runtime: _Runtime
    # Called before each batch is answered with the batch's number (from 1).
    before: Callable[[int], None] = lambda _batch: None
    batches: int = 0
    count_batches: bool = False

    def answer(self, contribution: str, views: Sequence[TrackView]) -> BatchOutput:
        self.batches += 1
        self.before(self.batches)
        if self.count_batches:
            # The plugin keeps a running count in its store (not idempotent: a batch sent twice
            # would count twice).
            _store_set(self.session, "batches", (_store_get(self.session, "batches") or 0) + 1)
        first = views[0].ref
        if contribution == "years":
            return BatchOutput(
                evidence=(
                    {
                        "track": first,
                        "field": "date",
                        "supports": True,
                        "weight": 0.4,
                        "summary": "A library record gives the same year.",
                        "url": f"https://{HOST}/record/{self.batches}",
                    },
                )
            )
        return BatchOutput(
            findings=({"track": first, "level": "info", "summary": "Looked at it."},),
            proposals=(
                {
                    "track": first,
                    "fields": {"title": f"Tidy Title {self.batches}"},
                    "reason": "The title has doubled spaces.",
                },
            ),
        )


@pytest.fixture
def library(tmp_path: Path) -> Iterator[_Library]:
    root = tmp_path / "Music"
    root.mkdir()
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "app"))) as service:
        service.update_settings({"plugins_allowed": "reviewed"})
        with service.session_factory.begin() as session:
            RootRepository(session).upsert_root(ScanRoot(root, recursive=True), available=True)
        plugin = _plugin(service)
        holder: dict[str, _Library] = {}
        session = _Session(lambda contribution, views: holder["it"].answer(contribution, views))
        runtime = _Runtime(session)
        service.plugin_runtime = runtime  # type: ignore[assignment]
        service.plugin_trust = trust_for(plugin)
        holder["it"] = _Library(service, root, plugin, session, runtime)
        yield holder["it"]


def _arguments(contribution: str = "check", **scope: Any) -> dict[str, Any]:
    return {
        "plugin_id": "example-tag-tidy",
        "contribution": contribution,
        "scope": scope or {"library": True},
    }


def _running(service: AutomationService) -> str:
    runs = service.operation_runs.list_runs(status="running", operation=PLUGIN_RUN)["runs"]
    assert len(runs) == 1, runs
    return str(runs[0]["run_id"])


def _stored(service: AutomationService, run_id: str) -> Any:
    with service.session_factory() as session:
        row = OperationRunRepository(session.connection()).get(run_id)
    assert row is not None
    return row


def _plugin_candidates(service: AutomationService) -> list[IdentificationCandidateModel]:
    with service.session_factory() as session:
        rows = list(
            session.scalars(
                select(IdentificationCandidateModel).where(
                    IdentificationCandidateModel.provider == "plugin:example-tag-tidy"
                )
            )
        )
        for row in rows:
            session.expunge(row)
        return rows


def test_the_run_is_declared_on_the_shared_controls() -> None:
    spec = RUN_SPECS[PLUGIN_RUN]
    assert (spec.hooks, spec.stop, spec.resume, spec.resume_after_stop) == (
        "checkpoint",
        "between_items",
        "all",
        True,
    )


def test_pause_holds_the_place_and_continue_goes_on_without_repeating_a_batch(
    library: _Library,
) -> None:
    service = library.service
    _tracks(service, library.root, 120, album="Long Album")
    paused_with: list[dict[str, Any]] = []

    def pause_in_second(batch: int) -> None:
        if batch == 2 and not paused_with:
            paused_with.append(service.pause_operation_run(_running(service)))

    library.before = pause_in_second
    first = service.invoke(PLUGIN_RUN, _arguments())
    run_id = first["run_id"]
    # The Pause answer carries its outcome and plain words.
    assert paused_with[0]["outcome"] == "requested" and paused_with[0]["message"]
    assert first["status"] == "paused" and first["stop_reason"] == "paused"
    assert first["controls"]["resume"] is True and first["controls"]["cancel"] is True
    progress = first["progress"]
    assert (progress["done"], progress["total"]) == (100, 120)
    assert progress["percent"] == pytest.approx(100 * 100 / 120, abs=0.1)
    assert "eta_seconds" in progress and progress["unit_name"] == "tracks"
    assert "100 of 120 tracks done" in progress["line"]
    # The place is kept in the run's own record (never shown) and survives this process.
    saved = checkpoint_of(PLUGIN_RUN, _stored(service, run_id).result)
    assert saved is not None and saved["next_batch"] == 2
    assert "checkpoint" not in (first["result"] or {})
    seen_before = list(library.session.seen)
    assert len(seen_before) == 100

    finished = service.resume_operation_run(run_id)
    assert finished["status"] == "completed", finished
    assert finished["run_id"] == run_id and finished["segment"] == 2
    # Continue went on with the third batch: every track was sent exactly once.
    assert len(library.session.seen) == len(set(library.session.seen)) == 120
    assert finished["progress"]["percent"] == 100.0
    result = finished["result"]
    assert result["batches"] == {"done": 3, "total": 3}
    assert result["tracks"] == {"done": 120, "total": 120}
    assert result["findings"] == 3 and result["media_changed"] is False
    # Review intake: each batch's proposal waits in Review, badged, never approved.
    candidates = _plugin_candidates(service)
    assert len(candidates) == 3
    assert all(item.status == "proposed" for item in candidates)
    assert all(item.query_summary.startswith(PLUGIN_BADGE_PREFIX) for item in candidates)
    # What it found, page by page, with each track's path.
    found = service.invoke(PLUGIN_RESULTS, {"run_id": run_id, "kind": "finding", "limit": 2})
    assert found["read_only"] is True and found["status"] == "completed"
    assert found["total"] == 3 and len(found["items"]) == 2
    assert Path(found["items"][0]["path"]).name == "001.mp3"
    assert found["counts"]["proposals_in_review"] == 3
    assert found["plugin_run_id"] == finished["arguments"][RUN_FOLDER_ARGUMENT]


def test_stop_is_the_deprecated_alias_of_pause(library: _Library) -> None:
    service = library.service
    _tracks(service, library.root, 60, album="Album")
    answers: list[dict[str, Any]] = []
    library.before = lambda batch: (
        answers.append(service.stop_operation_run(_running(service))) if batch == 1 else None
    )
    first = service.invoke(PLUGIN_RUN, _arguments())
    assert first["status"] == "paused" and first["controls"]["resume"] is True
    assert answers[0]["outcome"] == "requested"
    assert service.resume_operation_run(first["run_id"])["status"] == "completed"


def test_cancel_discards_the_place_and_keeps_what_was_sent(library: _Library) -> None:
    service = library.service
    _tracks(service, library.root, 120, album="Long Album")
    answers: list[dict[str, Any]] = []
    library.before = lambda batch: (
        answers.append(service.cancel_operation_run(_running(service))) if batch == 2 else None
    )
    first = service.invoke(PLUGIN_RUN, _arguments())
    run_id = first["run_id"]
    assert answers[0]["outcome"] == "requested" and answers[0]["message"]
    assert first["status"] == "cancelled" and first["controls"]["resume"] is False
    assert checkpoint_of(PLUGIN_RUN, _stored(service, run_id).result) is None
    with pytest.raises(ValueError):
        service.resume_operation_run(run_id)
    # The two batches it finished keep their proposals in Review.
    assert len(_plugin_candidates(service)) == 2
    # The next Start is a new run in a folder of its own, from the beginning.
    library.before = lambda _batch: None
    again = service.invoke(PLUGIN_RUN, _arguments())
    assert again["status"] == "completed" and again["run_id"] != run_id
    assert again["arguments"][RUN_FOLDER_ARGUMENT] != first["arguments"][RUN_FOLDER_ARGUMENT]
    assert again["result"]["tracks"] == {"done": 120, "total": 120}


def test_continue_keeps_the_frozen_plan_whatever_the_library_does(library: _Library) -> None:
    service = library.service
    _tracks(service, library.root, 60, album="Album")
    library.before = lambda batch: (
        service.pause_operation_run(_running(service)) if batch == 1 else None
    )
    first = service.invoke(PLUGIN_RUN, _arguments())
    assert first["status"] == "paused"
    # A track added while it waits is not in this run.
    _tracks(service, library.root, 3, album="Later Album")
    library.before = lambda _batch: None
    finished = service.resume_operation_run(first["run_id"])
    assert finished["status"] == "completed"
    assert finished["result"]["tracks"] == {"done": 60, "total": 60}
    assert not any(title.startswith("Later Album") for title in library.session.seen)


def test_a_process_that_loses_the_writer_keeps_nothing_and_pauses_by_itself(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = library.service
    _tracks(service, library.root, 120, album="Long Album")
    writes = {"allowed": True}
    monkeypatch.setattr(service, "derived_writes_allowed", lambda: writes["allowed"])

    def close_in_second(batch: int) -> None:
        if batch == 2:
            writes["allowed"] = False  # the window starts closing while batch 2 runs

    library.before = close_in_second
    first = service.invoke(PLUGIN_RUN, _arguments())
    assert first["status"] == "paused" and first["stop_reason"] == "writer_unavailable"
    assert first["controls"]["resume"] is True
    # Batch 2's proposal was not kept: only batch 1's waits in Review.
    assert len(_plugin_candidates(service)) == 1
    saved = checkpoint_of(PLUGIN_RUN, _stored(service, first["run_id"]).result)
    assert saved is not None and saved["next_batch"] == 1
    writes["allowed"] = True
    library.before = lambda _batch: None
    finished = service.resume_operation_run(first["run_id"])
    assert finished["status"] == "completed"
    assert len(_plugin_candidates(service)) == 3


def test_an_interrupted_run_continues_in_a_new_run_from_its_place(
    library: _Library, tmp_path: Path
) -> None:
    service = library.service
    _tracks(service, library.root, 150, album="Long Album")
    service.operation_runs.background = True
    release = threading.Event()

    def hold(batch: int) -> None:
        if batch == 3 and threading.current_thread().name.startswith("mp3-cleaner-run-"):
            release.wait(60)
            raise RuntimeError("the process ended")

    library.before = hold
    run_id = service.invoke(PLUGIN_RUN, _arguments())["run_id"]
    deadline = time.monotonic() + 30
    while True:
        saved = checkpoint_of(PLUGIN_RUN, _stored(service, run_id).result)
        if saved is not None and saved["next_batch"] == 2:
            break
        assert time.monotonic() < deadline, "the checkpoint was never written"
        time.sleep(0.05)
    service.operation_runs.stop()
    service.operation_runs._write = lambda _call: None  # type: ignore[method-assign]
    release.set()
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "app"))) as second:
        second.plugin_runtime = library.runtime  # type: ignore[assignment]
        second.plugin_trust = service.plugin_trust
        assert run_id in second.operation_runs.recover_interrupted()
        library.before = lambda _batch: None
        library.session.seen.clear()
        continued = second.resume_operation_run(run_id)
        assert continued["status"] == "completed", continued
        assert continued["run_id"] != run_id
        assert continued["progress"]["resumed_from"] == run_id
        # Only the third batch was sent again (it had not finished).
        assert len(library.session.seen) == 50
        assert continued["result"]["tracks"] == {"done": 150, "total": 150}


def test_a_source_keeps_each_tracks_newest_evidence_for_deep_research(library: _Library) -> None:
    service = library.service
    paths = _tracks(service, library.root, 60, album="Album")
    first = service.invoke(PLUGIN_RUN, _arguments("years"))
    assert first["status"] == "completed"
    assert first["result"]["evidence"] == 2
    second = service.invoke(PLUGIN_RUN, _arguments("years"))
    assert second["status"] == "completed"
    with service.session_factory() as session:
        rows = session.execute(
            text("SELECT inventory_record_id, run_id, source_url FROM plugin_evidence")
        ).all()
        inventory = session.scalar(
            select(InventoryRecordModel.id).where(
                InventoryRecordModel.normalized_path == normalize_path(paths[0])
            )
        )
        stored = PluginRepository(session).evidence_for(int(inventory or 0))
    # The second run (its batches 3 and 4) replaced the first's rows: one per track it named.
    assert len(rows) == 2
    assert {row[1] for row in rows} == {second["arguments"][RUN_FOLDER_ARGUMENT]}
    assert len(stored) == 1 and stored[0].plugin_name == "Example Tag Tidy"
    assert stored[0].field == "date" and stored[0].source_url == f"https://{HOST}/record/3"
    counted = service.invoke(PLUGIN_RESULTS, {"run_id": second["run_id"], "kind": "evidence"})
    assert counted["counts"]["evidence_for_deep_research"] == 2


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"plugins_allowed": "off"}, "Plugins allowed is off"),
        ({"disable": True}, "not enabled"),
        ({"contribution": "nothing"}, "no such contribution"),
        ({"empty": True}, EMPTY_SCOPE),
    ],
)
def test_a_run_that_cannot_start_is_refused_in_plain_words(
    library: _Library, change: dict[str, Any], reason: str
) -> None:
    service = library.service
    _tracks(service, library.root, 3, album="Album")
    arguments = _arguments(change.get("contribution", "check"))
    if "plugins_allowed" in change:
        service.update_settings({"plugins_allowed": "off"})
    if change.get("disable"):
        service.invoke("system.plugins.disable", {"plugin_id": "example-tag-tidy"})
    if change.get("empty"):
        arguments["scope"] = {"album": "No Such Album"}
    try:
        outcome = service.invoke(PLUGIN_RUN, arguments)
    except ValueError as refused:
        assert reason in str(refused)
    else:
        assert outcome["status"] == "refused", outcome
        assert reason in str(outcome["error"]["message"])
    assert not _plugin_candidates(service)


def test_results_read_only_plugin_runs(library: _Library) -> None:
    service = library.service
    with pytest.raises(ValueError, match="finding or evidence"):
        PluginRunOperations(service).results("a" * 32, kind="other")
    with pytest.raises(ValueError, match="limit"):
        PluginRunOperations(service).results("a" * 32, limit=0)


# -- T0994 ------------------------------------------------------------------------------------


def _crash_and_recover(
    library: _Library, tmp_path: Path, run_id: str, release: threading.Event
) -> AutomationService:
    """End the first service's "process" (nothing more of it reaches the database) and open
    the restarted one, which finds the run interrupted."""

    service = library.service
    service.operation_runs.stop()
    service.operation_runs._write = lambda _call: None  # type: ignore[method-assign]
    release.set()
    second = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    second.plugin_runtime = library.runtime  # type: ignore[assignment]
    second.plugin_trust = service.plugin_trust
    assert run_id in second.operation_runs.recover_interrupted()
    return second


def _hold_in(batch_number: int, holding: threading.Event, release: threading.Event) -> Any:
    def hold(batch: int) -> None:
        if batch == batch_number and threading.current_thread().name.startswith("mp3-cleaner-run-"):
            holding.set()
            release.wait(60)
            raise RuntimeError("the process ended")

    return hold


def test_t0994_continue_never_sends_a_committed_batch_again(
    library: _Library, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first batch's commit landed but its saved place never reached the database (only
    the place before the first batch did): Continue skips it, by its receipt."""

    service = library.service
    _tracks(service, library.root, 150, album="Long Album")
    library.count_batches = True
    original = _RunState.save_checkpoint

    def first_place_only(self: Any, document: Any) -> None:
        if document.get("next_batch") == 0:
            original(self, document)

    monkeypatch.setattr(_RunState, "save_checkpoint", first_place_only)
    service.operation_runs.background = True
    holding, release = threading.Event(), threading.Event()
    library.before = _hold_in(2, holding, release)
    run_id = service.invoke(PLUGIN_RUN, _arguments())["run_id"]
    assert holding.wait(30), "the second batch never started"
    deadline = time.monotonic() + 30
    while checkpoint_of(PLUGIN_RUN, _stored(service, run_id).result) is None:
        assert time.monotonic() < deadline, "the first saved place was never written"
        time.sleep(0.05)
    assert checkpoint_of(PLUGIN_RUN, _stored(service, run_id).result)["next_batch"] == 0  # type: ignore[index]
    assert _stored_value(service, "batches") == 1  # the first batch's commit landed
    with closing(_crash_and_recover(library, tmp_path, run_id, release)) as second:
        library.before = lambda _batch: None
        library.session.seen.clear()
        continued = second.resume_operation_run(run_id)
        assert continued["status"] == "completed", continued
        # Only the second and third batches were sent: the committed first one never again.
        assert len(library.session.seen) == 100
        assert "Long Album Piece 1" not in library.session.seen
        assert _stored_value(second, "batches") == 3  # each batch counted once
        assert continued["result"]["tracks"] == {"done": 150, "total": 150}
        assert continued["result"]["batches"] == {"done": 3, "total": 3}


def test_t0994_a_run_interrupted_before_its_first_saved_place_continues(
    library: _Library, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The outputs file exists, but no saved place reached the database: Continue starts the
    run with its frozen plan instead of refusing it."""

    service = library.service
    _tracks(service, library.root, 60, album="Album")
    monkeypatch.setattr(_RunState, "save_checkpoint", lambda self, document: None)
    service.operation_runs.background = True
    holding, release = threading.Event(), threading.Event()
    library.before = _hold_in(1, holding, release)
    run_id = service.invoke(PLUGIN_RUN, _arguments())["run_id"]
    assert holding.wait(30), "the first batch never started"
    assert checkpoint_of(PLUGIN_RUN, _stored(service, run_id).result) is None
    with closing(_crash_and_recover(library, tmp_path, run_id, release)) as second:
        library.before = lambda _batch: None
        library.session.seen.clear()
        continued = second.resume_operation_run(run_id)
        assert continued["status"] == "completed", continued
        assert len(library.session.seen) == 60
        assert continued["result"]["tracks"] == {"done": 60, "total": 60}


def test_t0994_the_finish_keeps_nothing_once_the_writer_is_gone(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = library.service
    _tracks(service, library.root, 10, album="Album")
    writes = {"allowed": True}
    monkeypatch.setattr(service, "derived_writes_allowed", lambda: writes["allowed"])

    def finish_then_close() -> BatchOutput:
        _store_set(library.session, "finished", True)
        writes["allowed"] = False  # the window closes while the plugin finishes
        return BatchOutput()

    library.session.finisher = finish_then_close
    first = service.invoke(PLUGIN_RUN, _arguments())
    assert first["status"] == "paused" and first["stop_reason"] == "writer_unavailable"
    assert _stored_value(service, "finished") is None
    # Continue finishes again, now with the writer, and keeps it.
    writes["allowed"] = True
    library.session.finisher = lambda: (
        _store_set(library.session, "finished", True),
        BatchOutput(),
    )[1]
    finished = service.resume_operation_run(first["run_id"])
    assert finished["status"] == "completed", finished
    assert _stored_value(service, "finished") is True


def test_t0994_a_failed_batch_journals_nothing_once_the_writer_is_gone(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = library.service
    _tracks(service, library.root, 60, album="Album")
    writes = {"allowed": True}
    monkeypatch.setattr(service, "derived_writes_allowed", lambda: writes["allowed"])

    def close_then_trap(batch: int) -> None:
        if batch == 1:
            writes["allowed"] = False
            raise PluginBatchFailed("trap", "The plugin stopped with an error.")

    library.before = close_then_trap
    first = service.invoke(PLUGIN_RUN, _arguments())
    assert first["status"] == "paused" and first["stop_reason"] == "writer_unavailable"
    events = service.invoke("system.plugins.journal", {"limit": 500})["entries"]
    assert not [entry for entry in events if entry["event"] == "batch_failed"]


def _record(service: AutomationService, path: Path) -> Any:
    with service.session_factory() as session:
        return session.scalar(
            select(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path == normalize_path(path)
            )
        )


def test_t0994_a_track_replaced_at_its_path_is_skipped_never_taken_for_the_planned_one(
    library: _Library,
) -> None:
    service = library.service
    paths = _tracks(service, library.root, 60, album="Album")
    library.before = lambda batch: (
        service.pause_operation_run(_running(service)) if batch == 1 else None
    )
    first = service.invoke(PLUGIN_RUN, _arguments())
    assert first["status"] == "paused"
    # Track 51 (the second batch's first) is removed and another record takes its path.
    with service.session_factory.begin() as session:
        planned = session.scalar(
            select(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path == normalize_path(paths[50])
            )
        )
        session.delete(planned)
        session.flush()
        session.add(
            InventoryRecordModel(
                path=str(paths[50]),
                normalized_path=normalize_path(paths[50]),
                filename=paths[50].name,
                size_bytes=2000,
                modified_time_ns=5,
                status="ok",
                discovered_at=NOW,
                metadata_state="read",
                title="Replacement Piece",
                artist="Other Band",
                album="Other Album",
                artwork_count=0,
            )
        )
    replacement = _record(service, paths[50])
    library.before = lambda _batch: None
    finished = service.resume_operation_run(first["run_id"])
    assert finished["status"] == "completed", finished
    assert "Replacement Piece" not in library.session.seen
    assert not [
        item for item in _plugin_candidates(service) if item.inventory_record_id == replacement.id
    ]
    assert finished["result"]["skipped_tracks"] == 1


def test_t0994_a_track_that_changes_while_the_plugin_reads_it_keeps_nothing(
    library: _Library,
) -> None:
    service = library.service
    paths = _tracks(service, library.root, 10, album="Album")

    def rewrite_the_first_track(batch: int) -> None:
        with service.session_factory.begin() as session:
            record = session.scalar(
                select(InventoryRecordModel).where(
                    InventoryRecordModel.normalized_path == normalize_path(paths[0])
                )
            )
            record.modified_time_ns = 99  # another file now, after the view was made

    library.before = rewrite_the_first_track
    finished = service.invoke(PLUGIN_RUN, _arguments())
    assert finished["status"] == "completed", finished
    # The proposal was for the first track, which changed: nothing of it lands in Review.
    assert _plugin_candidates(service) == []


def test_t0994_a_planned_track_gone_before_its_batch_counts_done_and_shows_skipped(
    library: _Library,
) -> None:
    service = library.service
    paths = _tracks(service, library.root, 60, album="Album")
    library.before = lambda batch: (
        service.pause_operation_run(_running(service)) if batch == 1 else None
    )
    first = service.invoke(PLUGIN_RUN, _arguments())
    assert first["status"] == "paused"
    with service.session_factory.begin() as session:
        gone = session.scalar(
            select(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path == normalize_path(paths[55])
            )
        )
        session.delete(gone)
    library.before = lambda _batch: None
    finished = service.resume_operation_run(first["run_id"])
    assert finished["status"] == "completed", finished
    assert finished["result"]["tracks"] == {"done": 60, "total": 60}
    assert finished["result"]["skipped_tracks"] == 1
    progress = finished["progress"]
    assert (progress["done"], progress["total"]) == (60, 60)
    assert "1 track skipped" in str(progress.get("message"))


def test_t0994_results_read_only_the_committed_outputs_and_tolerate_a_partial_line(
    library: _Library,
) -> None:
    service = library.service
    _tracks(service, library.root, 120, album="Long Album")
    finished = service.invoke(PLUGIN_RUN, _arguments())
    assert finished["status"] == "completed"
    outputs = Path(finished["result"]["outputs"])
    with outputs.open("ab") as handle:
        # A line no batch receipt holds, and a write still in progress.
        handle.write(b'{"batch": 9, "kind": "finding", "path": "x", "summary": "Not kept."}\n')
        handle.write(b'{"batch": 9, "kind": "fin')
    found = service.invoke(
        PLUGIN_RESULTS, {"run_id": finished["run_id"], "kind": "finding", "offset": 1, "limit": 2}
    )
    assert found["total"] == 3
    assert [item["batch"] for item in found["items"]] == [2, 3]
    assert all(item["summary"] == "Looked at it." for item in found["items"])


# -- T0998 ------------------------------------------------------------------------------------

OTHER_WRITER = "another-computer:4242:0a1b2c3d"


def _held_lease(service: AutomationService) -> WriterLease:
    """This process as the writer: its lease held and its cached state ready (the desktop's
    gate). The lease's heartbeat is not started, so it notices nothing by itself."""

    service.derived_writes_gate = lambda: True
    lease = WriterLease(service.engine, kind="desktop app", acquire_in_background=False)
    assert lease.acquire()
    service.writer_lease = lease
    return lease


def _take_over(service: AutomationService) -> None:
    """Another process takes the writer lease over (as after a missed heartbeat), through its
    own connection: this process's ``lease.held`` and cached state still say it may write."""

    with service.engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE writer_leases SET holder = :holder, kind = 'automation API server', "
                "process_id = 4242, acquired_at = :now, heartbeat_at = :now WHERE id = 1"
            ),
            {"holder": OTHER_WRITER, "now": datetime.now(UTC).isoformat()},
        )


def _write_again(service: AutomationService, lease: WriterLease) -> None:
    """This process notices (its heartbeat reads the row), the other one stops, and this one
    takes the lease again: a new acquisition."""

    lease.observe()
    assert not lease.held
    with service.engine.begin() as connection:
        connection.execute(text("DELETE FROM writer_leases WHERE id = 1"))
    assert lease.acquire()


def _receipts(service: AutomationService, run_id: str) -> list[Any]:
    with service.session_factory() as session:
        return PluginRepository(session).batch_receipts(run_id)


@pytest.mark.parametrize("stage", ["batch", "failed batch", "finish"])
def test_t0998_a_takeover_not_yet_noticed_keeps_nothing_and_pauses_with_the_place_kept(
    library: _Library, stage: str
) -> None:
    """The commit after the takeover (a batch's, a failed batch's journal, the finish's) keeps
    nothing: no proposal, store write, journal or receipt. The run pauses by itself as
    ``writer_unavailable`` with its place kept, and Continue (this process the writer again)
    goes on from there without repeating a kept batch."""

    service = library.service
    _tracks(service, library.root, 60, album="Album")
    lease = _held_lease(service)
    library.count_batches = True

    def take_over_in_first(batch: int) -> None:
        if batch == 1:
            _take_over(service)
            if stage == "failed batch":
                raise PluginBatchFailed("trap", "The plugin stopped with an error.")

    def finish_after_takeover() -> BatchOutput:
        _store_set(library.session, "finished", True)
        _take_over(service)
        return BatchOutput()

    if stage == "finish":
        library.session.finisher = finish_after_takeover
    else:
        library.before = take_over_in_first
    first = service.invoke(PLUGIN_RUN, _arguments())
    # This process has not noticed: its lease and its cached state still say it may write.
    assert lease.held and service.derived_writes_allowed()
    assert first["status"] == "paused" and first["stop_reason"] == "writer_unavailable", first
    assert first["controls"]["resume"] is True
    kept = 2 if stage == "finish" else 0  # batches kept before the takeover
    saved = checkpoint_of(PLUGIN_RUN, _stored(service, first["run_id"]).result)
    assert saved is not None and saved["next_batch"] == kept
    assert len(_receipts(service, first["result"]["plugin_run_id"])) == kept
    assert len(_plugin_candidates(service)) == kept
    assert _stored_value(service, "batches") == (kept or None)
    assert _stored_value(service, "finished") is None
    events = service.invoke("system.plugins.journal", {"limit": 500})["entries"]
    assert not [entry for entry in events if entry["event"] == "batch_failed"]

    _write_again(service, lease)
    library.before = lambda _batch: None
    library.session.finisher = lambda: (
        _store_set(library.session, "finished", True),
        BatchOutput(),
    )[1]
    finished = service.resume_operation_run(first["run_id"])
    assert finished["status"] == "completed", finished
    assert len(_plugin_candidates(service)) == 2
    assert _stored_value(service, "batches") == 2  # each batch kept once
    assert _stored_value(service, "finished") is True


def test_t0998_a_run_is_refused_when_the_lease_row_names_another_process(
    library: _Library,
) -> None:
    """Admission reads the lease row too: a run does not start under a takeover this process
    has not noticed, and nothing is sent to the plugin."""

    service = library.service
    _tracks(service, library.root, 3, album="Album")
    lease = _held_lease(service)
    _take_over(service)
    assert lease.held and service.derived_writes_allowed()
    try:
        outcome = service.invoke(PLUGIN_RUN, _arguments())
    except ValueError as refused:
        assert WRITER_REQUIRED in str(refused)
    else:
        assert outcome["status"] == "refused", outcome
        assert WRITER_REQUIRED in str(outcome["error"]["message"])
    assert not library.session.seen
    assert not _plugin_candidates(service)
