"""Persist only readings that still belong to the library track at checkpoint time."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import closing
from hashlib import sha256
from pathlib import Path

import pytest
from sqlalchemy import select

from beatneat.application.mutation_plan import SourceIdentity
from beatneat.application.source_revision import source_revision
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.measurement_windows import DecoderWindow
from beatneat.audio.tempo_signal import TempoKeyMeasurement
from beatneat.automation import mood_operations
from beatneat.automation.service import AutomationService
from beatneat.automation.tempo_key_batch import TempoKeyBatchOperations, TempoKeyScope
from beatneat.db.models import (
    InventoryRecordModel,
    MeasurementDecoderEvidenceModel,
    TrackMoodObservationModel,
)
from beatneat.db.mood_observations import MoodObservations
from beatneat.db.repositories import InventoryRepository
from beatneat.db.track_measurements import TrackMeasurements

from .test_tempo_key_batch import _Controls, _record_run
from .test_verify_0865_one_bad_file import MOOD, RESULTS, TEMPO, _mood_fakes, _tempo_fakes, _tracks


@pytest.fixture
def library(
    temporary_worker_limit: None, tmp_path: Path
) -> Iterator[tuple[AutomationService, UatSeedResult]]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-batch-measure")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings(
            {
                "worker_processes": 1,
                "mood_model_directory": str(seeded.source_path.parent),
            }
        )
        yield service, seeded


def _reading() -> TempoKeyMeasurement:
    return TempoKeyMeasurement(
        status="measured",
        bpm=123.0,
        initial_key="A minor",
        analysed_seconds=12.0,
        pcm_sha256=(sha256(b"fixture pcm").hexdigest(),),
        windows_read=1,
        bpm_agreements=1,
        key_agreements=1,
        bpm_confidence="lower",
        decoder_windows=(DecoderWindow(0, 132300, 132300, 1.0, 0, True, True),),
    )


def _track_id(service: AutomationService, path: Path) -> int:
    with service.session_factory() as session:
        return session.scalars(
            select(InventoryRecordModel.id).where(InventoryRecordModel.path == str(path))
        ).one()


@pytest.mark.parametrize("operation", [TEMPO, MOOD])
@pytest.mark.parametrize("failed", [False, True], ids=["estimate", "no-audio"])
def test_replacement_while_the_next_track_decodes_cannot_inherit_a_measurement(
    library, monkeypatch: pytest.MonkeyPatch, operation: str, failed: bool
) -> None:
    service, seeded = library
    first, second = _tracks(service, seeded, 2)
    old = source_revision(first)
    order = []

    def replace_after_read(path: Path) -> None:
        order.append(path)
        if path == second:
            replacement = first.with_suffix(".tmp")
            content = bytearray(first.read_bytes())
            content[-1] ^= 1
            replacement.write_bytes(content)
            os.utime(replacement, ns=(old[1], old[1]))
            replacement.replace(first)
            current = source_revision(first)
            assert current[:2] == old[:2] and current[3] != old[3]

    def analyse(path: Path, **_options: object) -> TempoKeyMeasurement:
        replace_after_read(path)
        if failed and path == first:
            return TempoKeyMeasurement(
                "decode_failed",
                failure_kind="no_audio",
                decoder_windows=(DecoderWindow(0, 132300, 0, 0.0, 1, False, False, no_audio=True),),
            )
        return _reading()

    def decode(path: Path, *, evidence: list[DecoderWindow], **_options: object) -> bytes:
        replace_after_read(path)
        if failed and path == first:
            evidence.append(DecoderWindow(0, 480000, 0, 0.0, 1, False, None, no_audio=True))
            raise mood_operations.MoodNoAudioStream
        return b"fixture pcm"

    _tempo_fakes(monkeypatch, analyse)
    _mood_fakes(monkeypatch)
    monkeypatch.setattr(mood_operations, "decode_window", decode)
    run = service.invoke(operation, {"scope": {"paths": [str(first), str(second)]}})
    assert run["status"] == "completed", run
    assert order == [first, second]
    page = service.invoke(RESULTS[operation], {"run_id": run["run_id"]})
    stale, good = page["items"]
    assert stale["status"] == "source_changed" and not stale.get("tag_comparison")
    assert good["status"] == "measured"
    service.scan(roots=[first.parent])
    kind = "tempo_key" if operation == TEMPO else "mood"
    changed = _track_id(service, first)
    unchanged = _track_id(service, second)
    with service.session_factory() as session:
        store = TrackMeasurements(session)
        assert store.get(unchanged, kind).outcome == "measured"
        assert store.get(changed, kind) is None
        proof = session.get(MeasurementDecoderEvidenceModel, (changed, kind))
        assert proof is None or proof.failure_kind == "interrupted"
        assert session.get(TrackMoodObservationModel, changed) is None


@pytest.mark.parametrize("operation", [TEMPO, MOOD])
def test_continue_after_an_outage_scan_saves_the_reading_for_the_library(
    library, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    service, seeded = library
    first, second = _tracks(service, seeded, 2)
    calls = []

    def pause_once(path: Path) -> None:
        if not calls:
            (run,) = service.list_operation_runs(operation=operation)["runs"]
            service.pause_operation_run(run["run_id"])
        calls.append(path)

    def analyse(path: Path, **_options: object) -> TempoKeyMeasurement:
        pause_once(path)
        return _reading()

    def decode(path: Path, **_options: object) -> bytes:
        pause_once(path)
        return b"fixture pcm"

    _tempo_fakes(monkeypatch, analyse)
    _mood_fakes(monkeypatch)
    monkeypatch.setattr(mood_operations, "decode_window", decode)
    scope = {"paths": [str(first), str(second)]}
    run = service.invoke(operation, {"scope": scope})
    assert run["status"] == "paused" and calls == [first]
    folder = first.parent
    disconnected = folder.with_name("Disconnected")
    folder.rename(disconnected)
    try:
        service.scan(roots=[folder])
    finally:
        disconnected.rename(folder)
    resumed = service.resume_operation_run(run["run_id"])
    assert resumed["status"] == "completed", resumed
    assert resumed["result"]["measured"] == 2
    kind = "tempo_key" if operation == TEMPO else "mood"
    track = _track_id(service, second)
    with service.session_factory() as session:
        status = session.get(InventoryRecordModel, track).status
        assert status == "unavailable"
        assert TrackMeasurements(session).get(track, kind) is not None
        assert TrackMeasurements(session).tempo_for_path(second) is None
        assert MoodObservations(session).get(track) is None
        if operation == MOOD:
            observed = session.get(TrackMoodObservationModel, track)
            assert observed is not None
            source = SourceIdentity(
                second, observed.size_bytes, observed.modified_time_ns, observed.sha256
            )
            with pytest.raises(ValueError, match="updated"):
                MoodObservations(session).confirm(track, observed.review_id, source, energy="Low")
    service.scan(roots=[folder])
    assert _track_id(service, second) == track
    with service.session_factory() as session:
        assert TrackMeasurements(session).get(track, kind) is not None
        if operation == MOOD:
            assert MoodObservations(session).get(track) is not None
        else:
            assert TrackMeasurements(session).tempo_for_path(second).bpm == 123


def test_continue_does_not_measure_a_retired_song_that_is_still_on_disk(
    library, monkeypatch
) -> None:
    service, seeded = library
    first, second = _tracks(service, seeded, 2)
    reads = []

    def estimate(path, **kwargs):
        reads.append(path)
        return _reading()

    _tempo_fakes(monkeypatch, estimate)
    operations = TempoKeyBatchOperations(service)
    scope = TempoKeyScope(paths=[first, second])
    controls = _Controls("b" * 32, operations.arguments_for_measurement(scope), stop_after=1)
    _record_run(service, controls)
    assert operations.measure(scope, controls)["stopped"]
    with service.session_factory.begin() as session:
        InventoryRepository(session).mark_source_unavailable(
            path=second, reason="Moved to managed recovery."
        )
    result = operations.measure(scope, _Controls(controls.run_id, controls.arguments, segment=2))
    assert reads == [first]
    assert result["measured"] == 1 and result["source_changed_count"] == 1
    with service.session_factory() as session:
        assert TrackMeasurements(session).get(_track_id(service, second), "tempo_key") is None


def test_drive_lost_at_pause_leaves_an_unverified_page_pending(library, monkeypatch) -> None:
    service, seeded = library
    first, second = _tracks(service, seeded, 2)
    _tempo_fakes(monkeypatch, lambda *_a, **_kw: _reading())
    operations = TempoKeyBatchOperations(service)
    scope = TempoKeyScope(paths=[first, second])
    folder = first.parent
    away = folder.with_name("Away")

    class PauseAndDisconnect(_Controls):
        def position_progress(self, done: int, total: int, current: str = "") -> None:
            super().position_progress(done, total, current)
            if done == 1 and current:
                folder.rename(away)

    controls = PauseAndDisconnect(
        "a" * 32, operations.arguments_for_measurement(scope), stop_after=1
    )
    _record_run(service, controls)
    try:
        paused = operations.measure(scope, controls)
    finally:
        if away.exists():
            away.rename(folder)
    assert paused["stopped"] and paused["completed_count"] == 0
    assert operations.store.counts(controls.run_id).completed_count == 0
    resumed = operations.measure(scope, _Controls(controls.run_id, controls.arguments, segment=2))
    assert resumed["measured"] == 2
