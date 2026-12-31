"""Exercise the optional mood workflow on a temporary synthetic Library."""

import os
from collections.abc import Iterator
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import update

from beatneat.application import metadata_mutation
from beatneat.application import source_revision as revisions
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.mood_signal import MoodNoAudioStream
from beatneat.audio.musical_tags import read_musical_tags
from beatneat.automation import mood_batch, mood_operations
from beatneat.automation.service import AutomationService
from beatneat.db.models import InventoryRecordModel, TrackMoodObservationModel
from beatneat.db.mood_observations import MoodObservations
from beatneat.domain.mood_measurements import AxisReading, MoodReading


@pytest.fixture
def library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[AutomationService, UatSeedResult]]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-mood")
    monkeypatch.setattr(mood_operations, "mood_addon_available", lambda: True)
    measurement = MoodReading(
        AxisReading(0.2, "High", 0.94), AxisReading(0.3, None, 0.62), "Upbeat", 0.87
    )
    monkeypatch.setattr(
        mood_operations,
        "load_mood",
        lambda _settings: (SimpleNamespace(estimate=lambda _pcm: measurement), "fixture-ffmpeg"),
    )
    monkeypatch.setattr(mood_batch, "load_mood", mood_operations.load_mood)
    # One track at a time, in this process, with the fixture detector.
    monkeypatch.setattr(mood_batch, "mood_processes", lambda *_args, **_kwargs: 1)
    monkeypatch.setattr(mood_operations, "decode_window", lambda *args, **kwargs: b"fixture pcm")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        with service.session_factory.begin() as session:
            session.execute(update(InventoryRecordModel).values(duration_seconds=12.0))
        yield service, seeded


def _enable(service: AutomationService, seeded: UatSeedResult) -> None:
    service.update_settings({"mood_model_directory": str(seeded.source_path.parent)})


def test_installed_mood_preview_preserves_original_and_apply_is_undoable(library) -> None:
    service, seeded = library
    path = seeded.source_path
    original = path.read_bytes()
    evidence = service.invoke("library.mood.help")
    assert evidence["accuracy"] == pytest.approx(49 / 59)
    assert evidence["coverage"] == pytest.approx(59 / 201)
    assert evidence["confidence_bar"] == 0.8

    preview = service.invoke("library.mood.preview", {"path": str(path)})
    assert preview["status"] == "ready"
    assert preview["current"] == {}
    assert preview["proposed"] == {"mood": "Upbeat"}
    assert preview["evaluation"] == evidence
    assert path.read_bytes() == original
    assert not Path(preview["backup_path"]).exists()

    with pytest.raises(ValueError, match="Preview BPM and key again"):
        service.execute_tempo_key(path, preview["confirmation_id"])
    with closing(AutomationService.open(seeded.app_paths)) as restarted:
        result = restarted.invoke(
            "library.mood.execute",
            {"path": str(path), "confirmation_id": preview["confirmation_id"]},
        )
        assert result["written"] == {"mood": "Upbeat"}
        assert Path(result["backup_path"]).read_bytes() == original
        assert read_musical_tags(path, include_mood=True) == {"mood": ("Upbeat",)}
        current = restarted.preview_mood(path)
        assert current["measurement_status"] == "existing_mood"
        assert current["proposed"] == {}
        restarted.invoke("review.undo", {"operation_id": result["operation_id"]})
        assert path.read_bytes() == original


def test_removed_addon_abstention_and_source_replacement_refuse_writes(
    library, monkeypatch
) -> None:
    service, seeded = library
    path = seeded.source_path
    _enable(service, seeded)
    preview = service.preview_mood(path)
    assert preview["status"] == "ready"
    monkeypatch.setattr(mood_operations, "mood_addon_available", lambda: False)
    with pytest.raises(ValueError, match="optional mood add-on"):
        service.execute_mood(path, preview["confirmation_id"])
    monkeypatch.setattr(mood_operations, "mood_addon_available", lambda: True)
    path.write_bytes(path.read_bytes() + b"changed synthetic file")
    with pytest.raises(ValueError, match="changed since the mood preview"):
        service.execute_mood(path, preview["confirmation_id"])
    service.scan(roots=[path.parent])
    with service.session_factory.begin() as session:
        session.execute(update(InventoryRecordModel).values(duration_seconds=12.0))
    measured = MoodReading(AxisReading(0.01, None, 0.35), AxisReading(0.3, None, 0.62), None, 0.3)
    monkeypatch.setattr(
        mood_operations,
        "load_mood",
        lambda _settings: (SimpleNamespace(estimate=lambda _pcm: measured), "fixture-ffmpeg"),
    )
    abstained = service.preview_mood(path)
    assert abstained["measurement_status"] == "abstained"
    assert abstained["proposed"] == {}
    assert "confirmation_id" not in abstained


def test_batch_records_only_local_evidence_and_results_are_operation_bound(library) -> None:
    service, seeded = library
    path = seeded.source_path
    original = path.read_bytes()
    _enable(service, seeded)
    scope = {"scope": {"paths": [str(path)]}}
    assert service.invoke("library.mood.batch.plan", scope) == {
        "total": 1,
        "potential_count": 1,
        "out_of_reach_count": 0,
        "gone_count": 0,
    }
    run_id = service.invoke("library.mood.batch.measure", scope)["run_id"]
    service.operation_runs.wait(run_id, 15)
    run = service.get_operation_run(run_id)
    assert run["status"] == "completed", repr(run)
    assert run["progress"]["percent"] == 100.0
    arguments = {"run_id": run_id, "suggestions_only": True}
    (item,) = service.invoke("library.mood.batch.results", arguments)["items"]
    assert item["path"] == str(path)
    with service.session_factory() as session:
        reading = MoodObservations(session).get(item["track_id"])
        assert reading is not None
        assert reading.reading.energy.band == "High"
    assert item["tag_comparison"]["proposed"] == {"mood": "Upbeat"}
    assert len(item["tag_comparison"]["source_identity"]["sha256_hex"]) == 64
    with pytest.raises(ValueError, match="requested kind"):
        service.invoke("library.tempo_key.batch.results", arguments)
    assert path.read_bytes() == original


@pytest.mark.parametrize("changed_during_estimate", [False, True])
def test_batch_mood_hashes_once_and_drops_a_same_size_same_time_rewrite(
    library, monkeypatch: pytest.MonkeyPatch, changed_during_estimate: bool
) -> None:
    service, seeded = library
    _enable(service, seeded)
    path = seeded.source_path
    original = path.read_bytes()
    initial = path.stat()
    full_hashes: list[Path] = []
    capture = metadata_mutation.capture_source_identity

    def counted_capture(source: Path):
        full_hashes.append(source)
        return capture(source)

    reading = MoodReading(
        AxisReading(0.2, "High", 0.94), AxisReading(0.3, None, 0.62), "Upbeat", 0.87
    )

    def estimate(_pcm: bytes) -> MoodReading:
        if changed_during_estimate:
            changed = original[:-1] + bytes((original[-1] ^ 1,))
            path.write_bytes(changed)
            os.utime(path, ns=(initial.st_atime_ns, initial.st_mtime_ns))
        return reading

    monkeypatch.setattr(mood_batch, "capture_source_identity", counted_capture, raising=False)
    monkeypatch.setattr(mood_operations, "capture_source_identity", counted_capture)
    monkeypatch.setattr(revisions, "capture_source_identity", counted_capture)
    monkeypatch.setattr(
        mood_batch,
        "load_mood",
        lambda _settings: (SimpleNamespace(estimate=estimate), "fixture-ffmpeg"),
    )
    scope = {"scope": {"paths": [str(path)]}}
    run = service.invoke("library.mood.batch.measure", scope)
    finished = service.get_operation_run(run["run_id"], wait_seconds=15)
    assert finished["status"] == "completed", finished
    (item,) = service.invoke("library.mood.batch.results", {"run_id": run["run_id"]})["items"]
    assert full_hashes == [path]
    assert path.stat().st_size == initial.st_size
    assert path.stat().st_mtime_ns == initial.st_mtime_ns
    with service.session_factory() as session:
        if changed_during_estimate:
            assert item["status"] == "source_changed"
            assert item["tag_comparison"]["proposed"] == {}
            assert MoodObservations(session).listing(limit=1) == []
            assert session.query(TrackMoodObservationModel).count() == 0
        else:
            assert item["status"] == "measured"
            observation = MoodObservations(session).get(item["track_id"])
            assert observation is not None
            assert observation.source_sha256 == sha256(original).hexdigest()


@pytest.mark.parametrize("has_audio", [False, True])
def test_batch_reports_audio_it_cannot_decode_and_measures_the_next_track(
    library, monkeypatch, has_audio: bool
) -> None:
    service, seeded = library
    _enable(service, seeded)
    good = seeded.source_path
    bad = good.with_name("01-Decoder fails.mp3")
    bad.write_bytes(good.read_bytes())
    service.scan(selected_files=[bad])
    with service.session_factory.begin() as session:
        session.execute(update(InventoryRecordModel).values(duration_seconds=12.0))
    reads: list[Path] = []

    def decode(path: Path, **_):
        reads.append(path)
        if path != bad:
            return b"fixture pcm"
        if not has_audio:
            raise MoodNoAudioStream
        return None

    monkeypatch.setattr(mood_operations, "decode_window", decode)

    run = service.invoke("library.mood.batch.measure", {"scope": {"paths": [str(bad), str(good)]}})
    assert run["status"] == "completed"
    assert run["result"]["measured"] == 1
    assert run["result"]["unreadable_count"] == 1
    page = service.invoke("library.mood.batch.results", {"run_id": run["run_id"]})
    results = {Path(item["path"]): item for item in page["items"]}
    assert results[bad]["status"] == "decode_failed"
    if has_audio:
        assert results[bad]["reason"] == "The decoder reported an error. The file may still play."
        assert "failure_kind" not in results[bad]
        assert reads == [bad, bad, good]
    else:
        assert results[bad]["reason"] == "The decoder found no audio."
        assert results[bad]["failure_kind"] == "no_audio"
        assert reads == [bad, good]
    assert results[good]["status"] == "measured"


def test_frozen_capability_explains_how_to_add_mood(library, monkeypatch) -> None:
    import sys

    from beatneat.audio.mood_signal import ADDON_REQUIRED, mood_addon_available

    service, seeded = library
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(mood_operations, "mood_addon_available", mood_addon_available)
    _enable(service, seeded)
    assert service.capabilities()["platform"]["features"]["mood_analysis"] == {
        "status": "unavailable",
        "reason": ADDON_REQUIRED,
    }
    with pytest.raises(ValueError, match="optional mood add-on"):
        service.preview_mood(seeded.source_path)


@pytest.mark.parametrize("stop", [False, True], ids=["pause", "stop"])
def test_mood_measurement_resumes_the_frozen_scope(library, monkeypatch, stop: bool) -> None:
    from threading import Event

    service, seeded = library
    _enable(service, seeded)
    first = seeded.source_path.with_name("01-first.mp3")
    second = seeded.source_path.with_name("02-second.mp3")
    original = seeded.source_path.read_bytes()
    first.write_bytes(original)
    second.write_bytes(original)
    service.scan(roots=[first.parent])
    with service.session_factory.begin() as session:
        session.execute(update(InventoryRecordModel).values(duration_seconds=12.0))
    calls: list[Path] = []
    entered, finish = Event(), Event()

    def decode(path: Path, **options: Any) -> bytes:
        calls.append(path)
        if calls == [first, second]:
            entered.set()
            assert finish.wait(10)
            assert options["is_cancelled"]()
        return b"fixture pcm"

    monkeypatch.setattr(mood_operations, "decode_window", decode)
    service.operation_runs.background = True
    scope = {"scope": {"paths": [str(first), str(second)]}}
    run_id = service.invoke("library.mood.batch.measure", scope)["run_id"]
    try:
        assert entered.wait(10)
        control = service.stop_operation_run if stop else service.pause_operation_run
        control(run_id)
    finally:
        finish.set()
    paused = service.get_operation_run(run_id, wait_seconds=10)
    assert paused["status"] == "paused", paused
    assert paused["result"]["completed_count"] == 1
    assert paused["progress"]["percent"] == 50
    with pytest.raises(ValueError, match="original mood scope"):
        service.resume_operation_run(run_id, arguments={"scope": {"library": True}})
    service.resume_operation_run(run_id)
    completed = service.get_operation_run(run_id, wait_seconds=10)
    assert completed["status"] == "completed", completed
    assert completed["progress"]["percent"] == 100
    assert completed["result"]["suggestion_count"] == 2
    assert calls == [first, second, second]
    assert first.read_bytes() == second.read_bytes() == original


@pytest.mark.allow_loopback
def test_mood_help_and_exact_preview_delegate_over_http_mcp_and_cli(library, monkeypatch, capsys):
    import asyncio
    import json

    from fastapi.testclient import TestClient
    from mcp import Client

    from beatneat.automation.api import create_api_app
    from beatneat.automation.mcp_server import create_mcp_server
    from beatneat.cli import main
    from beatneat.config import AppPaths

    service, seeded = library
    _enable(service, seeded)
    request = {"path": str(seeded.source_path)}
    auth = {"Authorization": "Bearer fixture-mood-access"}
    with TestClient(create_api_app(service, api_token="fixture-mood-access")) as client:
        url = "/v1/library/mood/"
        help_reply = client.post(url + "help", headers=auth)
        assert help_reply.status_code == 200, help_reply.text
        evidence = help_reply.json()
        preview = client.post(url + "preview", json=request, headers=auth)
        assert preview.status_code == 200, preview.text
        assert preview.json()["evaluation"] == evidence
        assert preview.json()["proposed"] == {"mood": "Upbeat"}

    async def check_help() -> None:
        async with Client(create_mcp_server(service)) as mcp:
            reply = await mcp.call_tool("library_mood_help", {})
            assert reply.is_error is False
            assert json.loads(getattr(reply.content[0], "text", "")) == evidence

    asyncio.run(check_help())
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: seeded.app_paths))
    capsys.readouterr()
    assert main(["automation", "call", "library.mood.help"]) == 0
    assert json.loads(capsys.readouterr().out) == evidence


def test_preview_stores_axes_at_the_current_source_and_preserves_existing_tags(library) -> None:
    service, seeded = library
    path = seeded.source_path
    original = path.read_bytes()
    preview = service.preview_mood(path)
    assert preview["energy"] == {"raw": 0.2, "band": "High", "confidence": 0.94}
    assert preview["valence"] == {"raw": 0.3, "band": None, "confidence": 0.62}

    with service.session_factory() as session:
        observation = MoodObservations(session).get(preview["track_id"])
        assert observation is not None
        assert observation.reading.energy.band == "High"
        assert observation.confirmed_energy is None
        assert observation.review_id == preview["review_id"]
    assert path.read_bytes() == original

    choice = service.invoke(
        "review.mood.confirm",
        {"track_id": preview["track_id"], "review_id": preview["review_id"], "energy": "Low"},
    )
    result = service.execute_mood(path, preview["confirmation_id"])
    carried = service.invoke("review.mood.get", {"track_id": preview["track_id"]})
    assert carried["source_sha256"] != choice["source_sha256"]
    # The measurement moved along with BeatNeat's own tag write, so it keeps its review.
    assert carried["review_id"] == choice["review_id"]
    assert carried["confirmed_energy"] == "Low"
    applied = path.read_bytes()
    assert applied != original
    with service.session_factory.begin() as session:
        session.execute(update(InventoryRecordModel).values(duration_seconds=12.0))
    existing = service.preview_mood(path)
    assert existing["measurement_status"] == "existing_mood"
    assert existing["energy"]["band"] == "High"
    assert existing["proposed"] == {}
    assert path.read_bytes() == applied
    service.invoke("review.undo", {"operation_id": result["operation_id"]})
    assert path.read_bytes() == original
    restored = service.invoke("review.mood.get", {"track_id": preview["track_id"]})
    assert restored["source_sha256"] == choice["source_sha256"]
    assert restored["confirmed_energy"] == "Low"


def test_mood_review_is_opt_in_for_low_confidence_and_corrections_are_exact(library) -> None:
    service, seeded = library
    source = seeded.source_path
    original = source.read_bytes()
    preview = service.preview_mood(source)

    with pytest.raises(ValueError, match="List unsure tracks under To confirm"):
        service.invoke("review.mood.list", {"low_confidence": True})
    service.update_settings({"mood_review_low_confidence": True})
    listing = service.invoke("review.mood.list", {"low_confidence": True})
    assert listing["next_after"] is None
    (row,) = listing["items"]
    assert row["reading"]["valence"]["band"] is None
    assert row["confirmed_valence"] is None
    request = {
        "track_id": preview["track_id"],
        "review_id": row["review_id"],
        "valence": "Positive",
    }
    updated = service.invoke("review.mood.confirm", request)
    assert updated["confirmed_valence"] == "Positive"
    assert updated["confirmed_energy"] is None
    assert updated["reading"] == row["reading"]
    assert service.invoke("review.mood.list", {"low_confidence": True})["items"] == []
    with pytest.raises(ValueError, match="updated or the file changed"):
        service.invoke("review.mood.confirm", request)

    cleared = service.invoke(
        "review.mood.confirm",
        request | {"review_id": updated["review_id"], "valence": "Unknown"},
    )
    assert cleared["confirmed_valence"] is None
    assert cleared["reading"] == row["reading"]
    assert service.invoke("review.mood.list", {"low_confidence": True})["items"] == [cleared]
    source.write_bytes(original + b"replace synthetic audio after exact review")
    with pytest.raises(ValueError, match="updated or the file changed"):
        service.invoke(
            "review.mood.confirm",
            {"track_id": preview["track_id"], "review_id": cleared["review_id"], "energy": "Low"},
        )


def test_beside_tempo_and_key_mood_takes_half_the_read_lanes(library, monkeypatch) -> None:
    """0.8.64: several tracks at once in worker processes; beside a running tempo and key
    measurement, mood takes half the share's read lanes; the workers end with the run."""

    from beatneat.automation import tempo_key_batch
    from beatneat.db.operation_run_repository import OperationRunRepository

    service, seeded = library
    _enable(service, seeded)
    monkeypatch.setattr(mood_batch, "mood_processes", lambda *_args, **_kwargs: 8)
    monkeypatch.setattr(tempo_key_batch, "file_read_processes", lambda _settings: 8)
    asked: list[int] = []
    ended: list[bool] = []

    def in_workers(tracks, roots, models, executable, processes, *, worker, **_options):  # type: ignore[no-untyped-def]
        asked.append(processes)
        detector, _executable = mood_operations.load_mood(service._settings())
        for track in tracks:
            yield mood_batch._track_mood(track, roots, detector, executable, lambda: False)

    monkeypatch.setattr(mood_batch, "measure_in_workers", in_workers)
    monkeypatch.setattr(mood_batch, "mood_runtime", lambda _s: ("fixture-ffmpeg", (Path(), Path())))
    monkeypatch.setattr(
        mood_batch, "MOOD_POOL", SimpleNamespace(shutdown=lambda: ended.append(True))
    )
    with service.session_factory.begin() as session:
        OperationRunRepository(session.connection()).insert(
            run_id="d" * 32,
            operation="library.tempo_key.batch.measure",
            lane="research",
            status="running",
            transport="schedule",
            arguments={"scope": {"library": True}},
            items=[],
            owner=None,
            owner_process_id=None,
            progress={},
        )
    scope = {"scope": {"paths": [str(seeded.source_path)]}}
    run = service.invoke("library.mood.batch.measure", scope)
    service.operation_runs.wait(run["run_id"], 15)
    finished = service.get_operation_run(run["run_id"])
    assert finished["status"] == "completed", finished
    assert finished["result"]["suggestion_count"] == 1
    assert asked == [4] and ended == [True]
