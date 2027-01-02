"""Read-only selections over one synthetic folder. No media or providers."""

import gc
import os
import sys
import time
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from beatneat.automation import cover_facts_runs, integrity_recheck_runs
from beatneat.automation.audio_quality_runs import AudioQualityRuns
from beatneat.automation.content_mismatch_operations import ContentMismatchAudit, LeftOut
from beatneat.automation.decode_verify_runs import DecodeVerifyRuns
from beatneat.automation.fingerprint_runs import MissingFingerprints
from beatneat.config import UserSettings
from beatneat.db.inventory_scope import normalize_path

pytestmark = pytest.mark.performance

# What a process holds that has only loaded this file (216 MiB on Linux).
_FRESH = 216 * 1024 * 1024
_earlier = 0


def _memory_bytes():
    """The highest mark of the whole process since its start, and what it holds now."""

    if os.name != "nt":
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (
            1 if os.uname().sysname == "Darwin" else 1024
        )
        held = Path("/proc/self/statm")
        return peak, int(held.read_text().split()[1]) * resource.getpagesize() if (
            held.exists()
        ) else peak
    import ctypes

    class Counters(ctypes.Structure):
        _fields_ = [
            ("size", ctypes.c_uint32),
            ("faults", ctypes.c_uint32),
            ("peak", ctypes.c_size_t),
            ("rest", ctypes.c_size_t * 7),
        ]

    values = Counters()
    size = values.size = ctypes.sizeof(values)
    assert ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.c_void_p(-1), ctypes.byref(values), size)
    return values.peak, values.rest[0]


@pytest.fixture(scope="module", autouse=True)
def without_earlier_files():
    """A lane runs many files in one process. What they left behind is not these selections'."""

    global _earlier
    gc.collect()
    if sys.platform == "linux":
        import ctypes

        # Free memory goes back first: what these tests take again must count as theirs.
        ctypes.CDLL(None).malloc_trim(0)
    _earlier = max(0, _memory_bytes()[1] - _FRESH)
    yield
    _earlier = 0


def _peak_bytes():
    """The highest mark as a process of its own would show it. The limit stays 1.5 GB."""

    return _memory_bytes()[0] - _earlier


@pytest.fixture(scope="module", params=[300_000, 500_000])
def library(request, tmp_path_factory):
    root = tmp_path_factory.mktemp("songs")
    count = request.param
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE scan_roots(path, recursive, available)")
        conn.exec_driver_sql(
            "CREATE TABLE cover_facts(inventory_record_id INTEGER PRIMARY KEY,"
            " size_bytes, modified_time_ns, facts_version, status, stale_at)"
        )
        conn.exec_driver_sql(
            "CREATE TABLE decode_verifications(normalized_path TEXT PRIMARY KEY,"
            "size_bytes, modified_time_ns, verify_version, status, verified_at)"
        )
        conn.exec_driver_sql(
            "CREATE TABLE identification_runs(inventory_record_id INTEGER PRIMARY KEY,"
            " resolver_version)"
        )
        conn.exec_driver_sql("""CREATE TABLE inventory_records(
            id INTEGER PRIMARY KEY, path TEXT, normalized_path TEXT UNIQUE, filename TEXT,
            status TEXT DEFAULT 'ok', fingerprint_state TEXT DEFAULT 'not_started',
            size_bytes INTEGER DEFAULT 1, modified_time_ns INTEGER DEFAULT 1,
            metadata_state TEXT DEFAULT 'read', album_artist TEXT DEFAULT 'Group',
            album TEXT DEFAULT 'Collection', artist, track_number, track_total, disc_number,
            disc_total, date, genre, fingerprint_engine_version, error_message,
            audio_integrity_findings, audio_integrity_state, audio_integrity_version,
            header_duration_seconds, duration_seconds, fingerprint_duration_seconds,
            fingerprint_failure_kind, current_fingerprint_id, review_state TEXT DEFAULT 'not_ready'
        )""")
        conn.execute(
            text("""
            WITH RECURSIVE seq(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM seq WHERE n<:count)
            INSERT INTO inventory_records(id, path, normalized_path, filename)
            SELECT n, printf('%s%06d.mp3', :root, n), printf('%s%06d.mp3', :key, n),
                printf('%06d.mp3', n) FROM seq
        """),
            dict(count=count, root=str(root) + os.sep, key=normalize_path(root) + os.sep),
        )
        conn.exec_driver_sql(
            "INSERT INTO identification_runs SELECT id, 'research' FROM inventory_records"
        )
    try:
        yield (
            SimpleNamespace(session_factory=sessionmaker(engine), _settings=UserSettings),
            root,
            count,
        )
    finally:
        engine.dispose()


def _read(service, tool, paths):
    factory = service.session_factory
    if tool == "covers":
        return [t.path for t in cover_facts_runs.select_targets(factory, paths=paths).targets]
    if tool == "integrity":
        return integrity_recheck_runs.select_targets(factory, paths=paths, which="all").paths
    if tool == "quality":
        return AudioQualityRuns(service)._inventory(paths=paths, roots=None, names=[], prefixes=[])[
            0
        ]
    if tool == "decode":
        return [f.path for f in DecodeVerifyRuns(service)._inventory(paths=paths, roots=None)[0]]
    if tool == "mismatch":
        return ContentMismatchAudit(service)._files(paths, None, LeftOut())[0]
    return MissingFingerprints(service)._select(
        paths=paths,
        roots=None,
        names=[],
        prefixes=[],
        states=frozenset({"not_started"}),
        limit=None,
    )[0]


@pytest.mark.parametrize(
    "tool", ["fingerprint", "quality", "decode", "covers", "integrity", "mismatch"]
)
def test_scope(library, tool):
    service, root, count = library
    start = time.monotonic()
    whole = _read(service, tool, None)
    assert len(whole) == count
    for first in range(0, count, 8000):
        part = list(whole[first : first + 8000])
        assert list(_read(service, tool, list(map(Path, reversed(part))))) == part
    assert whole[-1] == str(root / f"{count:06d}.mp3")
    print(tool, count, round(time.monotonic() - start, 2), _peak_bytes())
    assert _peak_bytes() < 1_500_000_000


def test_deferred(library):
    service, _root, count = library
    start = time.monotonic()
    result = MissingFingerprints(service).run(deferred_stale=True, count_only=True)
    assert result["selected"] == count
    print("deferred", count, round(time.monotonic() - start, 2), _peak_bytes())
    assert _peak_bytes() < 1_500_000_000


def test_retry_keeps_every_outdated_fingerprint(library, monkeypatch):
    from beatneat.application import unreadable_files as health

    service, root, count = library
    # The fixture has no unrelated tempo measurements or files left out during a scan.
    monkeypatch.setattr(health, "unreadable_measurement_ids", lambda session: [])
    monkeypatch.setattr(health, "left_out_files", lambda session: SimpleNamespace(unread=0))
    with service.session_factory() as session:
        session.execute(text("UPDATE inventory_records SET fingerprint_state = 'failed'"))
        start = time.monotonic()
        facts = health.health_fingerprint_failures(lambda: nullcontext(session))
        assert len(facts.outdated_paths) == facts.outdated == count
        prefix = str(root) + os.sep
        assert all(name == f"{prefix}{i:06d}.mp3" for i, name in enumerate(facts.outdated_paths, 1))
        print("retry", count, round(time.monotonic() - start, 2), _peak_bytes())
        assert _peak_bytes() < 1_500_000_000


def test_album_across_all_pages(library):
    from beatneat.application.cohort_service import CollectionCohortService

    service, root, count = library
    start = time.monotonic()
    (album,) = CollectionCohortService(service.session_factory).infer()
    assert len(album.members) == count
    assert album.members[-1].path == root / f"{count:06d}.mp3"
    assert all(t.path.name == f"{i:06d}.mp3" for i, t in enumerate(album.members, 1))
    print("album", count, round(time.monotonic() - start, 2), _peak_bytes())
    assert _peak_bytes() < 1_500_000_000


def test_large_plan_replay(library):
    from itertools import batched

    from beatneat.automation.batched_operations import bound_batches
    from beatneat.db.library_processing_checkpoint_repository import _validated_paths

    service, root, count = library
    with service.session_factory() as session:
        paths = tuple(
            Path(name)
            for name in session.scalars(text("SELECT path FROM inventory_records ORDER BY id"))
        )
    start = time.monotonic()
    assert _validated_paths(paths) == paths
    print("checkpoint", count, round(time.monotonic() - start, 2), _peak_bytes())
    start = time.monotonic()
    entries = [
        {"confirmation_id": str(i), "paths": list(map(str, part))}
        for i, part in enumerate(batched(paths, 25))
    ]
    bound = bound_batches(entries)
    assert len(bound) == len(entries)
    assert all(
        part.confirmation_id == str(i) and list(part.paths) == entries[i]["paths"]
        for i, part in enumerate(bound)
    )
    assert bound[-1].paths[-1] == str(root / f"{count:06d}.mp3")
    print("plan", count, round(time.monotonic() - start, 2), _peak_bytes())
    assert _peak_bytes() < 1_500_000_000


@pytest.mark.parametrize("count", [300_000, 500_000])
@pytest.mark.parametrize(
    "transport",
    [
        "cli",
        # On Windows asyncio itself uses a local socket pair for its wake-up signal.
        pytest.param("http", marks=pytest.mark.allow_loopback),
        pytest.param("mcp", marks=pytest.mark.allow_loopback),
        "queue",
    ],
)
def test_large_audio_choice(tmp_path, count, transport, request):
    """Exact ordered names at each boundary, with no media work or external server."""
    from unittest.mock import Mock

    from beatneat.automation.service import AutomationService

    service = Mock(spec=AutomationService)
    service.invoke.return_value = {"count": count}
    paths = [f"Collection/{n}.mp3" for n in range(count)]
    start = time.monotonic()
    if transport == "cli":
        import json

        from beatneat.cli import _runs_input

        source = tmp_path / "choice.json"
        source.write_text(json.dumps({"paths": paths}), encoding="utf-8")
        assert _runs_input(SimpleNamespace(input_file=source))["paths"] == paths
    elif transport == "http":
        from fastapi.testclient import TestClient

        from beatneat.automation.api import create_api_app

        with TestClient(create_api_app(service, api_token="synthetic")) as client:
            response = client.post(
                "/v1/library/decode-verify/check",
                json={"paths": paths},
                headers={"Authorization": "Bearer synthetic"},
            )
            assert response.status_code == 200
    elif transport == "mcp":
        import asyncio

        from mcp import Client

        from beatneat.automation.mcp_server import create_mcp_server

        async def exercise():
            async with Client(create_mcp_server(service)) as client:
                response = await client.call_tool("library_decode_verify_check", {"paths": paths})
                assert not response.is_error

        asyncio.run(exercise())
    else:
        from beatneat.automation.full_auto_selection import PAGE
        from beatneat.ui.full_auto_panel import FullAutoDecisionPanel

        qtbot = request.getfixturevalue("qtbot")
        panel = FullAutoDecisionPanel()
        qtbot.addWidget(panel)
        panel.begin(tuple(map(Path, paths)))
        # The panel names the whole choice and lists it part by part, as the run works.
        assert panel.progress.maximum() == count
        assert panel.progress.format() == f"0 / {count:,}"
        assert panel.queue_model.rowCount() == PAGE
        last = tuple(map(Path, paths[count - PAGE :]))
        panel.apply_event({"event": "part_started", "paths": last})
        assert panel.queue_model.rowCount() == PAGE
        assert panel.queue_model.item(PAGE - 1, 1).text() == f"{count - 1}.mp3"
    if transport in {"http", "mcp"}:
        operation, arguments = service.invoke.call_args.args
        assert operation == "library.decode_verify.check"
        assert len(arguments["paths"]) == count
        assert all(
            Path(p) == Path(actual) for p, actual in zip(paths, arguments["paths"], strict=True)
        )
    print(transport, count, round(time.monotonic() - start, 2), _peak_bytes(), flush=True)
    assert _peak_bytes() < 1_500_000_000


def test_checking_can_stop(library):
    from beatneat.db.inventory_selection import SelectionCancelled

    service, _root, count = library
    begin = time.monotonic()

    def cancelled():
        return time.monotonic() - begin >= 0.1

    with pytest.raises(SelectionCancelled):
        DecodeVerifyRuns(service)._inventory(paths=None, roots=None, is_cancelled=cancelled)
    elapsed = time.monotonic() - begin
    print("Decode selection stop", count, round(elapsed - 0.1, 3), _peak_bytes(), flush=True)
    assert elapsed < 2.1
    assert _peak_bytes() < 1_500_000_000


def test_overnight_selection(library, monkeypatch):
    from beatneat.automation.mood_batch import MoodBatchOperations
    from beatneat.automation.overnight_measure_operations import SCOPE
    from beatneat.automation.tempo_key_batch import TempoKeyBatchOperations, TempoKeyScope
    from beatneat.db.models import (
        MeasurementDecoderEvidenceModel,
        TrackMeasurementModel,
        TrackMoodObservationModel,
    )

    service, root, count = library
    with service.session_factory() as session:
        engine = session.get_bind()
        for model in (
            MeasurementDecoderEvidenceModel,
            TrackMeasurementModel,
            TrackMoodObservationModel,
        ):
            model.__table__.create(engine, checkfirst=True)
    scope = TempoKeyScope.model_validate(SCOPE)
    for cls in (TempoKeyBatchOperations, MoodBatchOperations):
        operations = cls(service)
        monkeypatch.setattr(operations, "_roots", lambda *_: (root,))
        start = time.monotonic()
        result = operations.plan_nightly(scope)
        print(cls.__name__, count, round(time.monotonic() - start, 2), _peak_bytes(), flush=True)
        assert result["total"] == result["potential_count"] == count
        assert _peak_bytes() < 1_500_000_000
