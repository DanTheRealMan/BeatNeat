"""Plugins that propose, phase 4: runs, batches by album, outputs and reports the host writes.

A scripted fake session answers each batch and each ``finish``; the host, the database, the
journal and the files are the app's own. Synthetic, invented tags only.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tests.plugin_fixtures import manifest_text, trust_for

from beatneat.application.plugin_runs import (
    PluginRun,
    PluginRunRefused,
    plan_batches,
    read_outputs,
)
from beatneat.application.plugin_runtime import (
    BatchOutput,
    Deadline,
    HostServices,
    RuntimeAvailability,
    RuntimeLimits,
    RuntimePlugin,
    TrackView,
)
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.engine import SessionFactory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.plugin_repository import InstalledPlugin, PluginRepository
from beatneat.db.repositories import normalize_path
from beatneat.domain.plugin_manifest import (
    PluginManifestError,
    grants_from_keys,
    parse_manifest,
)
from beatneat.domain.plugin_outputs import (
    evidence_from_document,
    finding_from_document,
    report_page_from_document,
)
from beatneat.domain.plugin_proposals import PluginProposalRefused

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
HOST = "catalogue.example.test"
CONTRIBUTIONS = (
    '[[contributions]]\nkind = "check"\nkey = "check"\nname = "A check"\nentry = "check"\n'
    '\n[[contributions]]\nkind = "source"\nkey = "albums"\nname = "By album"\nentry = "albums"\n'
    'batch = "album"\n'
    '\n[[contributions]]\nkind = "report"\nkey = "table"\nname = "A table"\nentry = "table"\n'
    '\n[[contributions.options]]\nkey = "rows"\nname = "Rows"\ntype = "integer"\n'
    "minimum = 1\nmaximum = 500\ndefault = 3\n"
)
PERMISSIONS = f'library_metadata = "tags"\nwrite_reports = true\nnetwork = ["{HOST}"]\n'

Answer = Callable[[str, Sequence[TrackView], Mapping[str, Any]], BatchOutput]


@dataclass
class ScriptedSession:
    answer: Answer
    pages: Callable[[int], dict[str, Any] | None] = lambda page: None
    contexts: list[dict[str, Any]] = field(default_factory=list)
    finished: list[dict[str, Any]] = field(default_factory=list)
    closed: int = 0

    def run_batch(
        self,
        contribution: str,
        views: Sequence[TrackView],
        options: Mapping[str, Any],
        deadline: Deadline | None = None,
        context: Mapping[str, Any] | None = None,
    ) -> BatchOutput:
        self.contexts.append(dict(context or {}))
        return self.answer(contribution, views, options)

    def finish(
        self,
        contribution: str,
        deadline: Deadline | None = None,
        context: Mapping[str, Any] | None = None,
    ) -> BatchOutput:
        self.finished.append(dict(context or {}))
        return BatchOutput(report=self.pages(int((context or {}).get("page", 1))))

    def rebind(self, plugin: RuntimePlugin) -> None:
        return None

    def close(self) -> None:
        self.closed += 1


@dataclass
class ScriptedRuntime:
    session: ScriptedSession
    opened: int = 0

    def availability(self) -> RuntimeAvailability:
        return RuntimeAvailability(True, "A scripted runtime for tests.", {"wasm": "fake"})

    def open(
        self,
        plugin: RuntimePlugin,
        limits: RuntimeLimits,
        services: HostServices,
        deadline: Deadline | None = None,
    ) -> ScriptedSession:
        self.opened += 1
        return self.session


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    with closing(AutomationService.open(AppPaths.from_base(tmp_path))) as opened:
        opened.update_settings({"plugins_allowed": "reviewed"})
        yield opened


def _tracks(
    session_factory: SessionFactory, album: str, count: int, *, artist: str = "Invented Band"
) -> list[Path]:
    paths = []
    with session_factory.begin() as session:
        for number in range(count, 0, -1):  # stored out of order
            path = Path(f"C:/Music/{artist}/{album}/{number:03d}.mp3")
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
                    title=f"Invented Piece {number}",
                    artist=artist,
                    album=album,
                    track_number=number,
                    artwork_count=0,
                )
            )
            paths.append(path)
    return list(reversed(paths))


def _plugin(session_factory: SessionFactory, *, write_reports: bool = True) -> InstalledPlugin:
    manifest = parse_manifest(manifest_text(permissions=PERMISSIONS, contributions=CONTRIBUTIONS))
    keys = ["library_metadata:tags", f"network:{HOST}"] + (
        ["write_reports"] if write_reports else []
    )
    plugin = InstalledPlugin(
        id="example-tag-tidy",
        name="Example Tag Tidy",
        version="1.2.0",
        origin="reviewed",
        state="enabled",
        approval="one_at_a_time",
        package_sha256="a" * 64,
        manifest=manifest.document(),
        grants=grants_from_keys(keys).document(),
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


def _run(
    service: AutomationService,
    plugin: InstalledPlugin,
    contribution: str,
    session: ScriptedSession,
    folder: Path,
) -> tuple[PluginRun, ScriptedRuntime]:
    runtime = ScriptedRuntime(session)
    return (
        PluginRun(
            service.session_factory,
            plugin_id=plugin.id,
            contribution=contribution,
            runtime=runtime,
            settings=service._settings,
            output_folder=folder,
            trust=trust_for(plugin),
            clock=lambda: NOW,
        ),
        runtime,
    )


def _events(service: AutomationService) -> list[dict[str, Any]]:
    return list(service.invoke("system.plugins.journal", {"limit": 500})["entries"])


def test_album_batches_keep_an_album_together_in_track_order(service: AutomationService) -> None:
    big = _tracks(service.session_factory, "Long Album", 120)
    small = _tracks(service.session_factory, "Short Album", 3, artist="Other Band")
    paths = [small[1], *big, small[0], small[2], Path("C:/Music/not/in/the/library.mp3")]
    plan = plan_batches(service.session_factory, paths, "album")
    assert [(len(item.paths), dict(item.album or {})) for item in plan] == [
        (3, {"tracks": 3, "part": 1, "parts": 1}),
        (50, {"tracks": 120, "part": 1, "parts": 3}),
        (50, {"tracks": 120, "part": 2, "parts": 3}),
        (20, {"tracks": 120, "part": 3, "parts": 3}),
    ]
    assert [path.name for path in plan[0].paths] == ["001.mp3", "002.mp3", "003.mp3"]
    assert plan[1].paths[0].name == "001.mp3" and plan[3].paths[-1].name == "120.mp3"
    by_tracks = plan_batches(service.session_factory, paths, "tracks")
    assert [len(item.paths) for item in by_tracks] == [50, 50, 23]
    assert all(item.album is None for item in by_tracks)


def test_a_run_keeps_what_it_found_with_paths_and_refuses_the_rest(
    service: AutomationService, tmp_path: Path
) -> None:
    paths = _tracks(service.session_factory, "Long Album", 60)
    plugin = _plugin(service.session_factory)

    def answer(contribution: str, views: Sequence[TrackView], options: Any) -> BatchOutput:
        first = views[0].ref
        return BatchOutput(
            findings=(
                {"track": first, "level": "attention", "summary": "Looks odd.", "field": "title"},
                {"track": "t999", "level": "attention", "summary": "Not sent."},
            ),
            evidence=(
                {
                    "track": first,
                    "field": "date",
                    "supports": True,
                    "weight": 0.5,
                    "summary": "A record says so.",
                    "url": f"https://{HOST}/record/1",
                },
                {
                    "track": first,
                    "field": "date",
                    "supports": True,
                    "weight": 0.5,
                    "summary": "Elsewhere.",
                    "url": "https://elsewhere.example.test/record/1",
                },
            ),
        )

    # A check: its findings are kept, the unsent track's and all evidence (a source's) refused.
    session = ScriptedSession(answer)
    run, runtime = _run(service, plugin, "check", session, tmp_path / "runs")
    result = run.run(paths, run_id="run-1")
    assert result["status"] == "completed"
    assert (result["findings"], result["evidence"], result["refused_outputs"]) == (2, 0, 6)
    assert result["batches"] == {"done": 2, "total": 2} and result["tracks"]["done"] == 60
    assert runtime.opened == 1 and session.closed == 1
    assert [context["batch"] for context in session.contexts] == [
        {"index": 1, "count": 2},
        {"index": 2, "count": 2},
    ]
    assert all(context["run"] == "run-1" for context in session.contexts)
    assert all("album" not in context for context in session.contexts)
    # A check that is not a report still finishes, after the last batch.
    assert session.finished and session.finished[0]["page"] == 1
    kept = read_outputs(Path(result["outputs"]))
    assert [(line["batch"], line["kind"], Path(line["path"]).name) for line in kept] == [
        (1, "finding", "001.mp3"),
        (2, "finding", "051.mp3"),
    ]
    reasons = {
        entry["details"].get("reason")
        for entry in _events(service)
        if entry["event"] == "output_refused"
    }
    assert "Only a check sends findings." not in reasons
    assert any("Only a source sends evidence." in str(reason) for reason in reasons)
    with pytest.raises(PluginRunRefused, match="already has outputs"):
        run.run(paths, run_id="run-1")
    # A source by album: its evidence on a declared host is kept, other hosts' refused.
    source = ScriptedSession(answer)
    run, _ = _run(service, plugin, "albums", source, tmp_path / "runs")
    result = run.run(paths, run_id="run-2")
    assert (result["findings"], result["evidence"], result["refused_outputs"]) == (0, 2, 6)
    assert [context["album"] for context in source.contexts] == [
        {"tracks": 60, "part": 1, "parts": 2},
        {"tracks": 60, "part": 2, "parts": 2},
    ]
    kept = read_outputs(Path(result["outputs"]))
    assert [(line["kind"], line["url"]) for line in kept] == [
        ("evidence", f"https://{HOST}/record/1"),
        ("evidence", f"https://{HOST}/record/1"),
    ]


def _table(rows: int) -> Callable[[int], dict[str, Any]]:
    def pages(page: int) -> dict[str, Any]:
        start = (page - 1) * 2
        chunk = [
            [f"Name {index}", index, "=SUM(A1)"] for index in range(start, min(rows, start + 2))
        ]
        return {
            "title": "A table",
            "columns": ["Name", "Tracks", "Note"],
            "rows": chunk,
            "summary": [f"{rows} names."],
            "more": start + 2 < rows,
        }

    return pages


def test_the_host_writes_a_report_page_by_page_and_guards_its_cells(
    service: AutomationService, tmp_path: Path
) -> None:
    paths = _tracks(service.session_factory, "Album", 4)
    plugin = _plugin(service.session_factory)
    session = ScriptedSession(lambda *_: BatchOutput(), _table(5))
    run, _ = _run(service, plugin, "table", session, tmp_path / "runs")
    result = run.run(paths, run_id="report-1", options={"rows": 2})
    report = result["report"]
    assert [context["page"] for context in session.finished] == [1, 2, 3]
    assert session.finished[0]["options"] == {"rows": 2}
    assert (report["rows"], report["columns"], report["truncated"]) == (
        5,
        ["Name", "Tracks", "Note"],
        False,
    )
    data = Path(report["csv"]).read_bytes()
    assert data.splitlines()[0] == b"Name,Tracks,Note"
    assert b"'=SUM(A1)" in data and b"\r" not in data
    document = json.loads(Path(report["json"]).read_text(encoding="utf-8"))
    assert document["summary"] == ["5 names."] and len(document["rows"]) == 5
    assert document["rows"][0] == ["Name 0", 0, "=SUM(A1)"]
    written = [entry for entry in _events(service) if entry["event"] == "report_written"]
    assert written[0]["details"]["rows"] == 5
    with pytest.raises(PluginRunRefused, match="Rows is a whole number"):
        run.run(paths, run_id="report-2", options={"rows": 0})
    with pytest.raises(PluginRunRefused, match="no option colour"):
        run.run(paths, run_id="report-3", options={"colour": "red"})


def test_without_write_reports_the_table_is_shown_never_written(
    service: AutomationService, tmp_path: Path
) -> None:
    paths = _tracks(service.session_factory, "Album", 2)
    plugin = _plugin(service.session_factory, write_reports=False)
    run, _ = _run(
        service, plugin, "table", ScriptedSession(lambda *_: BatchOutput(), _table(3)), tmp_path
    )
    report = run.run(paths, run_id="report-1")["report"]
    assert report["csv"] is None and report["json"] is None
    assert report["preview_rows"][0] == ["Name 0", 0, "=SUM(A1)"]
    assert not list((tmp_path / "report-1").glob("*.csv"))


def test_a_paused_run_continues_at_the_next_batch_and_only_with_its_own_checkpoint(
    service: AutomationService, tmp_path: Path
) -> None:
    paths = _tracks(service.session_factory, "Long Album", 120)
    plugin = _plugin(service.session_factory)
    seen: list[str] = []

    def answer(contribution: str, views: Sequence[TrackView], options: Any) -> BatchOutput:
        seen.append(views[0].values["title"])
        return BatchOutput(findings=({"track": views[0].ref, "level": "info", "summary": "Seen."},))

    session = ScriptedSession(answer)
    run, runtime = _run(service, plugin, "check", session, tmp_path)
    saved: list[dict[str, Any]] = []
    # Phase 5 part 2: the place is saved when the run starts too (before its first batch), then
    # after each batch; it pauses after two batches.
    paused = run.run(
        paths, run_id="run-1", should_pause=lambda: len(saved) == 3, save_checkpoint=saved.append
    )
    assert saved[0]["next_batch"] == 0
    assert paused["status"] == "paused" and paused["batches"] == {"done": 2, "total": 3}
    checkpoint = paused["checkpoint"]
    assert checkpoint == saved[-1] and checkpoint["next_batch"] == 2
    assert session.closed == 1
    # Outputs written after the checkpoint are cut away when it continues.
    outputs = Path(paused["outputs"])
    with outputs.open("ab") as handle:
        handle.write(b'{"stray": true}\n')
    with pytest.raises(PluginRunRefused, match="changed since it paused"):
        run.run(paths[:100], run_id="run-1", checkpoint=checkpoint)
    with pytest.raises(PluginRunRefused, match="changed since it paused"):
        run.run(paths, run_id="run-2", checkpoint=checkpoint)
    continued = run.run(paths, run_id="run-1", checkpoint=checkpoint)
    assert continued["status"] == "completed" and continued["batches"]["done"] == 3
    assert continued["findings"] == 3 and runtime.opened == 2
    assert seen == ["Invented Piece 1", "Invented Piece 51", "Invented Piece 101"]
    assert [line["batch"] for line in read_outputs(outputs)] == [1, 2, 3]


def test_outputs_are_read_as_strictly_as_proposals() -> None:
    tracks = {"t1"}
    finding = finding_from_document(
        {"track": "t1", "level": "info", "summary": "Fine.", "field": "title"}, tracks=tracks
    )
    assert (finding.level, finding.field) == ("info", "title")
    for document, reason in (
        ({"track": "t2", "level": "info", "summary": "x"}, "did not send"),
        ({"track": "t1", "level": "loud", "summary": "x"}, "attention or info"),
        ({"track": "t1", "level": "info", "summary": "x", "path": "C:/"}, "does not read"),
        ({"track": "t1", "level": "info", "summary": "x", "field": "secret"}, "does not show"),
    ):
        with pytest.raises(PluginProposalRefused, match=reason):
            finding_from_document(document, tracks=tracks)
    base = {"track": "t1", "field": "date", "supports": False, "weight": 1, "summary": "No."}
    assert evidence_from_document(base, tracks=tracks, hosts=[HOST]).supports is False
    for change, reason in (
        ({"weight": 1.5}, "from 0 to 1"),
        ({"supports": "yes"}, "true or false"),
        ({"url": f"http://{HOST}/x"}, "without a port"),
        ({"url": f"https://{HOST}:8443/x"}, "without a port"),
        ({"url": "https://other.example.test/x"}, "may not reach"),
    ):
        with pytest.raises(PluginProposalRefused, match=reason):
            evidence_from_document({**base, **change}, tracks=tracks, hosts=[HOST])
    page = report_page_from_document({"title": "T", "columns": ["A"], "rows": [[1], [None]]})
    assert page.rows == ((1,), (None,)) and page.more is False
    for document, reason in (
        ({"title": "T", "columns": [f"c{i}" for i in range(31)], "rows": []}, "1 and 30"),
        ({"title": "T", "columns": ["A"], "rows": [[1, 2]]}, "one cell per column"),
        ({"title": "T", "columns": ["A"], "rows": [["x" * 501]]}, "500 characters"),
        ({"title": "T", "columns": ["A"], "rows": [[float("nan")]]}, "finite number"),
        ({"title": "T", "columns": ["A"], "rows": [["a\x07b"]]}, "control characters"),
    ):
        with pytest.raises(PluginProposalRefused, match=reason):
            report_page_from_document(document)
    with pytest.raises(PluginManifestError):
        parse_manifest(
            manifest_text(
                contributions='[[contributions]]\nkind = "report"\nkey = "t"\nname = "T"\n'
                'entry = "t"\n\n[[contributions.options]]\nkey = "api-key"\nname = "Key"\n'
                'type = "secret"\ndefault = ""\n'
            )
        )


def test_the_csv_guard_covers_headers_white_space_and_controls(
    service: AutomationService, tmp_path: Path
) -> None:
    import csv
    import io

    from beatneat.application.plugin_runs import formula_like, verify_csv

    paths = _tracks(service.session_factory, "Album", 2)
    plugin = _plugin(service.session_factory)

    def pages(page: int) -> dict[str, Any]:
        return {
            "title": "A table",
            "columns": ["=HYPERLINK(1)", " +Total", "@name", "Plain"],
            "rows": [
                [" =1+1", "-3 apples", -5, "Fine"],
                ["\uff1dWIDE", "  @x", 2.5, None],
            ],
            "more": False,
        }

    session = ScriptedSession(lambda *_: BatchOutput(), pages)
    run, _ = _run(service, plugin, "table", session, tmp_path / "runs")
    report = run.run(paths, run_id="guard-1")["report"]
    text = Path(report["csv"]).read_text(encoding="utf-8")
    rows = list(csv.reader(io.StringIO(text, newline="")))
    # (A column's name is read without its leading white space; a cell keeps it.)
    assert rows[0] == ["'=HYPERLINK(1)", "'+Total", "'@name", "Plain"]
    assert rows[1] == ["' =1+1", "'-3 apples", "-5", "Fine"]
    assert rows[2] == ["'\uff1dWIDE", "'  @x", "2.5", ""]
    # The JSON keeps the literal values.
    literal = json.loads(Path(report["json"]).read_text(encoding="utf-8"))
    assert literal["columns"][0] == "=HYPERLINK(1)" and literal["rows"][0][0] == " =1+1"
    # The finished CSV is read back before it is saved: a cell that slipped through refuses it.
    assert formula_like(" =x") and formula_like("\n1") and not formula_like("x=1")
    with pytest.raises(PluginRunRefused, match="would run"):
        verify_csv("A\n=1+1\n", 1, 1)
    with pytest.raises(PluginRunRefused, match="whole"):
        verify_csv("A,B\n1\n", 2, 1)
    verify_csv("A\n-5\n", 1, 1)  # a number is a number


def test_t0994_a_report_grant_revoked_before_the_finish_stops_its_export(
    service: AutomationService, tmp_path: Path
) -> None:
    """Write reports is revoked after the last batch and before the finish is admitted: the
    report is not published (no CSV, no JSON, no report_written), whatever the grant was when
    the run's segment started."""

    from dataclasses import replace

    paths = _tracks(service.session_factory, "Album", 4)
    plugin = _plugin(service.session_factory)
    runtime = ScriptedRuntime(ScriptedSession(lambda *_: BatchOutput(), _table(3)))

    def revoke_reports(done: int, total: int, *_note: Any) -> None:
        if done != total:
            return
        with service.session_factory.begin() as session:
            repository = PluginRepository(session)
            current = repository.get(plugin.id)
            assert current is not None
            repository.save(
                replace(
                    current,
                    grants=grants_from_keys(
                        ["library_metadata:tags", f"network:{HOST}"]
                    ).document(),
                )
            )

    run = PluginRun(
        service.session_factory,
        plugin_id=plugin.id,
        contribution="table",
        runtime=runtime,
        settings=service._settings,
        output_folder=tmp_path / "runs",
        trust=trust_for(plugin),
        clock=lambda: NOW,
        progress=revoke_reports,
    )
    report = run.run(paths, run_id="report-revoked")["report"]
    assert report["csv"] is None and report["json"] is None
    assert not list((tmp_path / "runs" / "report-revoked").glob("*.csv"))
    assert not list((tmp_path / "runs" / "report-revoked").glob("*.json"))
    assert not [entry for entry in _events(service) if entry["event"] == "report_written"]
