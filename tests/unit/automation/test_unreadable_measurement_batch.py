"""Unreadable tracks leave evidence without interrupting a measurement batch."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.application.unreadable_files import health_fingerprint_failures
from beatneat.audio.tempo_signal import TempoKeyMeasurement
from beatneat.automation import tempo_key_batch
from beatneat.automation.service import AutomationService
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.tempo_key_batch_repository import TempoKeyBatchRepository

MEASURE = "library.tempo_key.batch.measure"
RESULTS = "library.tempo_key.batch.results"


def _decoder(monkeypatch: pytest.MonkeyPatch, good: set[Path]) -> list[Path]:
    calls: list[Path] = []

    def analyse(path: Path, **_options: object) -> TempoKeyMeasurement:
        calls.append(path)
        if path in good:
            return TempoKeyMeasurement("measured", 123.4, "F# minor", 45.0)
        return TempoKeyMeasurement("decode_failed")

    monkeypatch.setattr(tempo_key_batch, "analysis_available", lambda: True)
    monkeypatch.setattr(tempo_key_batch, "resolve_ffmpeg", lambda _value: "fixture-ffmpeg")
    monkeypatch.setattr(tempo_key_batch, "analyse_file", analyse)
    return calls


@pytest.mark.usefixtures("temporary_worker_limit")
def test_corrupt_containers_are_reported_and_the_next_track_is_measured(tmp_path, monkeypatch):
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-measurement")
    source = seeded.source_path
    good = source.with_name("99-Readable.mp3")
    good.write_bytes(source.read_bytes())
    corrupt = {}
    excluded = []
    for suffix in (".m4a", ".mp4", ".flac", ".mp3", ".ogg", ".wav"):
        for name, payload in (("zero", bytes(8192)), ("short", b"0123456789")):
            path = source.with_name(f"01-{name}{suffix}")
            path.write_bytes(payload)
            if suffix == ".wav":
                excluded.append(path)
            else:
                corrupt[path] = payload
    renamed = source.with_name("02-Renamed.m4a")
    corrupt[renamed] = source.read_bytes()
    renamed.write_bytes(corrupt[renamed])
    vanished = source.with_name("03-Vanished.mp3")
    vanished.write_bytes(good.read_bytes())
    folder = source.with_name("04-Folder.mp3")
    folder.write_bytes(good.read_bytes())
    _decoder(monkeypatch, {good, renamed})

    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.scan(roots=[source.parent])
        service.update_settings({"worker_processes": 1})
        vanished.unlink()
        folder.unlink()
        folder.mkdir()

        scope = {"paths": [str(path) for path in [*corrupt, *excluded, vanished, folder, good]]}
        run = service.invoke(MEASURE, {"scope": scope})
        assert run["status"] == "completed", run["error"]
        assert run["result"]["measured"] == 1
        assert run["result"]["unreadable_count"] == len(corrupt)
        activity = service.activity_rows()["entries"]
        assert any(
            f"{len(corrupt)} files had measurement failures. Open the measurement results"
            in str(entry)
            for entry in activity
        )
        page = service.invoke(RESULTS, {"run_id": run["run_id"]})
        items = {Path(item["path"]): item for item in page["items"]}
        assert items[good]["status"] == "measured"
        assert items[vanished]["status"] == items[folder]["status"] == "source_changed"
        assert all(path not in items for path in excluded)
        for path, original in corrupt.items():
            if path == renamed:
                assert items[path]["status"] == "tag_read_failed"
                assert "tags could not be read" in items[path]["reason"]
            else:
                assert items[path]["status"] == "decode_failed"
                expected = (
                    "The decoder reported an error. The file may still play."
                    if path.suffix == ".mp3"
                    else "The library scan and the decoder could not read the file."
                )
                assert items[path]["reason"] == expected
            assert path.read_bytes() == original

        unreadable = {str(path) for path in corrupt if path.suffix != ".mp3" and path != renamed}
        health = health_fingerprint_failures(service.session_factory)
        assert health.unreadable == 0
        assert health.measurement_unreadable == len(unreadable) == 8
        assert health.unreadable_line == "8 files BeatNeat can't read"
        with service.session_factory() as session:
            open_files = session.query(InventoryRecordModel).filter(
                InventoryRecordModel.fingerprint_state != "ready",
                InventoryRecordModel.status != "unavailable",
            )
            # Each is told once: the scan failed on some of the eight, too.
            assert health.unread + health.never == open_files.count() - 8 > 0
        with service.session_factory.begin() as session:
            InventoryRepository(session).mark_fingerprint_ready(
                renamed, fingerprint="synthetic result", duration_seconds=180.0
            )
        listed = service.list_unreadable_files(paths=[*corrupt, good])
        assert listed["measurement_failures"]["count"] == len(unreadable)
        assert {item["path"] for item in listed["measurement_failures"]["items"]} == unreadable
        assert listed["removable_count"] == 0


@pytest.mark.usefixtures("temporary_worker_limit")
def test_explicit_no_audio_reaches_both_checkpoint_paths(tmp_path, monkeypatch) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-no-audio")
    source = seeded.source_path
    unreadable_tags = source.with_name("Unreadable tags.flac")
    unreadable_tags.write_bytes(b"synthetic input without FLAC tags")
    _decoder(monkeypatch, set())
    monkeypatch.setattr(
        tempo_key_batch,
        "analyse_file",
        lambda *args, **kwargs: TempoKeyMeasurement("decode_failed", failure_kind="no_audio"),
    )

    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.scan(roots=[source.parent])
        service.update_settings({"worker_processes": 1})
        run = service.invoke(MEASURE, {"scope": {"paths": [str(source), str(unreadable_tags)]}})
        assert run["status"] == "completed", run["error"]
        page = service.invoke(RESULTS, {"run_id": run["run_id"]})

    assert len(page["items"]) == 2
    assert {item["status"] for item in page["items"]} == {"decode_failed"}
    assert {item["failure_kind"] for item in page["items"]} == {"no_audio"}


@pytest.mark.parametrize("failure", ["inventory", "library_folder"])
@pytest.mark.usefixtures("temporary_worker_limit")
def test_failed_measurement_continues_after_its_durable_checkpoint(tmp_path, monkeypatch, failure):
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-measurement")
    source = seeded.source_path
    first = source.with_name("01-First.mp3")
    second = source.with_name("02-Second.mp3")
    for path in (first, second):
        path.write_bytes(source.read_bytes())
    measured_paths = _decoder(monkeypatch, {first, second})
    monkeypatch.setattr(tempo_key_batch, "_CHECKPOINT_TRACKS", 1)
    pending = TempoKeyBatchRepository.pending
    disconnected = source.parent.with_name("Disconnected")

    def unavailable_after_one(repository, run_id, *, after, limit):
        if after == 1:
            if failure == "inventory":
                raise RuntimeError("The test inventory became unavailable.")
            source.parent.rename(disconnected)
        return pending(repository, run_id, after=after, limit=limit)

    monkeypatch.setattr(TempoKeyBatchRepository, "pending", unavailable_after_one)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.scan(roots=[source.parent])
        service.update_settings({"worker_processes": 1})
        run = service.invoke(MEASURE, {"scope": {"paths": [str(first), str(second)]}})
        assert run["status"] == "failed"
        assert run["controls"]["continue"]
        assert run["progress"]["done"] == 1
        assert measured_paths == [first]
        (_,) = service.invoke(RESULTS, {"run_id": run["run_id"]})["items"]

        monkeypatch.setattr(TempoKeyBatchRepository, "pending", pending)
        if failure == "library_folder":
            disconnected.rename(source.parent)
        continued = service.resume_operation_run(run["run_id"])
        assert continued["status"] == "completed", continued
        assert continued["result"]["completed_count"] == 2
        assert measured_paths == [first, second]
        assert service.resume_operation_run(run["run_id"])["run_id"] == continued["run_id"]
