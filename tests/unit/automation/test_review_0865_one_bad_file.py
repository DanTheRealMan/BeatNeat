"""Independent review probes for 0.8.65 "one unreadable file never stops a measuring run".

Each test fails on the part's head (145a3288a) and states what a fix must guarantee.
Synthetic fixtures only, built in each test's own temporary folder.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import update

from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio import mood_signal
from beatneat.audio.tempo_signal import TempoKeyMeasurement
from beatneat.automation import mood_batch, mood_operations, tempo_key_batch
from beatneat.automation.service import AutomationService
from beatneat.db.models import InventoryRecordModel
from beatneat.db.tempo_key_batch_repository import TempoKeyBatchRepository
from beatneat.domain.mood_measurements import AxisReading, MoodReading

TEMPO = "library.tempo_key.batch.measure"
TEMPO_RESULTS = "library.tempo_key.batch.results"
MOOD = "library.mood.batch.measure"
MOOD_RESULTS = "library.mood.batch.results"


@pytest.fixture
def mood_library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[AutomationService, UatSeedResult]]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-mood-review")
    monkeypatch.setattr(mood_operations, "mood_addon_available", lambda: True)
    reading = MoodReading(
        AxisReading(0.2, "High", 0.94), AxisReading(0.3, None, 0.62), "Upbeat", 0.87
    )
    monkeypatch.setattr(
        mood_operations,
        "load_mood",
        lambda _settings: (SimpleNamespace(estimate=lambda _pcm: reading), "fixture-ffmpeg"),
    )
    monkeypatch.setattr(mood_batch, "load_mood", mood_operations.load_mood)
    monkeypatch.setattr(mood_batch, "mood_processes", lambda *_args, **_kwargs: 1)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings({"mood_model_directory": str(seeded.source_path.parent)})
        yield service, seeded


def _two_tracks(service: AutomationService, seeded: UatSeedResult) -> tuple[Path, Path]:
    source = seeded.source_path
    first = source.with_name("01-First.mp3")
    second = source.with_name("02-Second.mp3")
    for path in (first, second):
        path.write_bytes(source.read_bytes())
    service.scan(roots=[source.parent])
    with service.session_factory.begin() as session:
        session.execute(update(InventoryRecordModel).values(duration_seconds=12.0))
    return first, second


def test_mood_decoder_that_cannot_start_does_not_make_every_file_unreadable(
    mood_library, monkeypatch
) -> None:
    """FFmpeg that cannot be started (missing, quarantined, out of memory) is not a property of
    the file. Tempo and key calls it ``unavailable`` (tempo_signal.py:133-134); mood's
    ``measure_mood`` now turns ``decode_window``'s ``None`` (mood_signal.py:182-183) into
    ``decode_failed`` (mood_operations.py:161-162), "The file has no audio the program can
    read", for every file in the run, and lists them all in Unreadable files.

    A fix must keep "the decoder could not run" apart from "this file has no readable audio":
    never counted or listed as unreadable, and a decoder that fails for every file stops the run
    with Continue rather than finishing it."""

    service, seeded = mood_library
    first, second = _two_tracks(service, seeded)

    def cannot_start(*_args: object, **_kwargs: object) -> object:
        raise FileNotFoundError(2, "The decoder could not be started")

    monkeypatch.setattr(mood_operations, "decode_window", mood_signal.decode_window)
    monkeypatch.setattr(mood_signal, "run_streaming", cannot_start)

    run = service.invoke(MOOD, {"scope": {"paths": [str(first), str(second)]}})

    listed = service.list_unreadable_files(paths=[first, second])
    assert (run["result"] or {}).get("unreadable_count", 0) == 0, run["result"]
    assert listed["measurement_failures"]["count"] == 0
    assert run["status"] == "failed"
    assert run["controls"]["continue"]
    assert "audio decoder could not start" in run["error"]["message"]


def test_mood_share_lost_during_a_decode_is_not_recorded_as_an_unreadable_file(
    mood_library, monkeypatch
) -> None:
    """The share goes away while a track is being decoded. Mood records the healthy track as
    ``decode_failed`` with no check of its source or Library folder (mood_operations.py:161-162),
    unlike tempo and key, which checks the source identity after its decode
    (tempo_key_batch.py:790) and so reaches ``require_reachable_root``. After Continue the
    healthy file stays in the run's unreadable count and in Unreadable files. One segment per
    track stands for the last decodes of a segment (or of the run) still in flight when the
    share drops (up to 8 mood workers at once).

    A fix must check the source (and so the Library folder) after a failed decode, as tempo and
    key does, so a lost share stops the run and the in-flight tracks are measured on Continue."""

    service, seeded = mood_library
    first, second = _two_tracks(service, seeded)
    root = seeded.source_path.parent
    disconnected = root.with_name("Disconnected")
    monkeypatch.setattr(mood_batch, "_CHECKPOINT_TRACKS", 1)

    dropped = False

    def decode(path: Path, **_options: object) -> bytes | None:
        nonlocal dropped
        if path == first and not dropped:
            dropped = True
            root.rename(disconnected)  # the share drops mid-read; the decoder gets nothing
            return None
        return b"fixture pcm"

    monkeypatch.setattr(mood_operations, "decode_window", decode)
    run = service.invoke(MOOD, {"scope": {"paths": [str(first), str(second)]}})
    assert run["status"] == "failed"
    assert run["controls"]["continue"]
    disconnected.rename(root)

    continued = service.resume_operation_run(run["run_id"])
    assert continued["status"] == "completed", continued
    page = service.invoke(MOOD_RESULTS, {"run_id": continued["run_id"]})
    statuses = {Path(item["path"]): item["status"] for item in page["items"]}
    assert statuses[second] == "measured"
    assert statuses[first] == "measured", (
        "Continue did not measure the track interrupted by the outage"
    )
    assert service.list_unreadable_files(paths=[first])["measurement_failures"]["count"] == 0


@pytest.mark.usefixtures("temporary_worker_limit")
def test_continue_after_the_share_returns_measures_the_rest(tmp_path, monkeypatch) -> None:
    """The share drops, the run fails and offers Continue. A scan during the outage (a nightly
    one, or intake) marks the Library folder unavailable; the share comes back. Continue then
    measures nothing: every remaining track is ``source_changed`` (tempo_key_batch.py:769-770;
    the folder is left out of ``available_mutation_roots`` until the next scan,
    tempo_key_batch.py:226 and 364-366) and the run ends ``completed`` with no word about the
    tracks it did not measure (the result has no count of them).

    A fix must never let Continue finish a failed measurement by setting its remaining tracks
    aside because a folder is flagged unavailable: it checks the folder itself, or stops with
    plain words (scan or reconnect, then Continue), or at least counts and says what was left."""

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-review-share")
    source = seeded.source_path
    root = source.parent
    first, second = root / "01-First.mp3", root / "02-Second.mp3"
    for path in (first, second):
        path.write_bytes(source.read_bytes())
    measured: list[Path] = []

    def analyse(path: Path, **_options: object) -> TempoKeyMeasurement:
        measured.append(path)
        return TempoKeyMeasurement("measured", 120.0, "A minor", 45.0)

    monkeypatch.setattr(tempo_key_batch, "analysis_available", lambda: True)
    monkeypatch.setattr(tempo_key_batch, "resolve_ffmpeg", lambda _value: "fixture-ffmpeg")
    monkeypatch.setattr(tempo_key_batch, "analyse_file", analyse)
    monkeypatch.setattr(tempo_key_batch, "_CHECKPOINT_TRACKS", 1)
    pending = TempoKeyBatchRepository.pending
    disconnected = root.with_name("Disconnected")

    dropped = False

    def share_drops_after_one(repository, run_id, *, after, limit):
        nonlocal dropped
        if after == 1 and not dropped:
            dropped = True
            root.rename(disconnected)
        return pending(repository, run_id, after=after, limit=limit)

    monkeypatch.setattr(TempoKeyBatchRepository, "pending", share_drops_after_one)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.scan(roots=[root])
        service.update_settings({"worker_processes": 1})
        run = service.invoke(TEMPO, {"scope": {"paths": [str(first), str(second)]}})
        assert run["status"] == "failed"
        assert run["controls"]["continue"]
        service.scan(roots=[root])  # during the outage
        blocked = service.resume_operation_run(run["run_id"])
        assert blocked["status"] == "failed"
        assert blocked["controls"]["continue"]
        assert "The library folder isn't reachable yet." in blocked["error"]["message"]
        disconnected.rename(root)  # the share is back

        continued = service.resume_operation_run(blocked["run_id"])
        assert continued["status"] == "completed", continued
        page = service.invoke(TEMPO_RESULTS, {"run_id": continued["run_id"]})
        statuses = {Path(item["path"]): item["status"] for item in page["items"]}
        assert statuses == {first: "measured", second: "measured"}
        assert measured == [first, second]


def test_incomplete_measurement_offers_start_over(mood_library, monkeypatch) -> None:
    service, seeded = mood_library
    first, _second = _two_tracks(service, seeded)
    monkeypatch.setattr(TempoKeyBatchRepository, "pending", lambda *_args, **_kwargs: [])
    run = service.invoke(MOOD, {"scope": {"paths": [str(first)]}})
    assert run["status"] == "failed"
    assert "checkpoint is incomplete" in run["error"]["message"]
    assert not run["controls"]["resume"]
    with pytest.raises(ValueError, match="checkpoint is incomplete"):
        service.resume_operation_run(run["run_id"])
