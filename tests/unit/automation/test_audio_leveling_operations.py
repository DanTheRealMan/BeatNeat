"""Audio leveling counts, measurement and separately confirmed writes on synthetic media."""

from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.application.lossless_conversion_support import write_wav

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.automation.service import AutomationService


def _leveling_track(tmp_path: Path) -> tuple[object, Path]:
    codec = FfmpegCodec()
    if not codec.availability().available:
        pytest.skip("FFmpeg and FFprobe are needed for the synthetic loudness fixture")
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-leveling")
    waveform = tmp_path / "input.wav"
    write_wav(waveform, sample_count=88_200)
    source = seeded.media_directory / "Synthetic.flac"
    codec.encode_flac(waveform, source, sample_bits=16, compression_level=5, comments={})
    return seeded.app_paths, source


def test_measurement_precedes_preview_and_default_writes_only_tags(tmp_path: Path) -> None:
    from beatneat.audio.loudness_tags import read_loudness_tags
    from beatneat.audio.media import media_audio_payload_digest

    paths, source = _leveling_track(tmp_path)
    original = source.read_bytes()
    audio_digest = media_audio_payload_digest(source)
    with closing(AutomationService.open(paths)) as service:
        service.scan(roots=[source.parent])
        request = {"scope": {"paths": [str(source)]}}
        count = service.invoke("library.leveling.plan", {"request": request})
        assert (count["total"], count["potential_count"]) == (1, 1)
        measured = service.invoke("library.leveling.measure", {"request": request})
        assert measured["status"] == "completed", measured
        assert measured["result"]["measured"] == 1, measured
        assert source.read_bytes() == original
        preview = service.invoke(
            "library.leveling.preview", {"measurement_run_id": measured["run_id"]}
        )
        assert preview["ready_count"] == 1, preview
        assert source.read_bytes() == original
        confirmation = preview["confirmation_id"]
        run = service.invoke("library.leveling.execute", {"confirmation_id": confirmation})
        assert run["status"] == "completed", run
        (item,) = run["result"]["items"]
        assert item["state"] == "COMMITTED", item
        assert source.read_bytes() != original
        assert media_audio_payload_digest(source) == audio_digest
        assert "REPLAYGAIN_TRACK_GAIN" in read_loudness_tags(source)
        with pytest.raises(ValueError, match="already used"):
            service.invoke("library.leveling.execute", {"confirmation_id": confirmation})
        result = service.invoke("library.leveling.undo", {"operation_id": item["operation_id"]})
        assert result["state"] == "UNDONE", result
        assert source.read_bytes() == original


def test_stop_then_continue_reuses_the_exact_preview_without_rewriting_a_track(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from threading import Event

    from beatneat.automation import audio_leveling_writes

    paths, first = _leveling_track(tmp_path)
    second = first.with_name("Second.flac")
    second.write_bytes(first.read_bytes())
    started, release = Event(), Event()
    calls: list[Path] = []
    stage = audio_leveling_writes.stage_loudness_copy

    def wait_once(source, target, tags, **arguments):
        calls.append(source)
        if len(calls) == 1:
            started.set()
            assert release.wait(timeout=20)
        return stage(source, target, tags, **arguments)

    monkeypatch.setattr(audio_leveling_writes, "stage_loudness_copy", wait_once)
    with closing(AutomationService.open(paths)) as service:
        service.scan(roots=[first.parent])
        request = {"scope": {"paths": [str(first), str(second)]}}
        measured = service.invoke("library.leveling.measure", {"request": request})
        preview = service.invoke(
            "library.leveling.preview", {"measurement_run_id": measured["run_id"]}
        )
        assert preview["ready_count"] == 2, preview
        service.operation_runs.background = True
        run = service.invoke(
            "library.leveling.execute", {"confirmation_id": preview["confirmation_id"]}
        )
        run_id = run["run_id"]
        try:
            assert started.wait(timeout=20)
            service.stop_operation_run(run_id)
        finally:
            release.set()
        paused = service.get_operation_run(run_id, wait_seconds=25)
        assert paused["status"] == "paused", paused
        assert paused["result"]["completed_count"] == 1
        assert paused["result"]["stopped"] is True

        with pytest.raises(ValueError, match="original leveling scope"):
            service.resume_operation_run(run_id, arguments={"confirmation_id": "0" * 64})
        service.resume_operation_run(run_id)
        complete = service.get_operation_run(run_id, wait_seconds=25)
        assert complete["status"] == "completed", complete
        assert complete["result"]["completed_count"] == 2
        assert [item["state"] for item in complete["result"]["items"]] == ["COMMITTED", "COMMITTED"]
        assert len(calls) == 2


def test_measurement_continue_keeps_completed_evidence_and_both_setting(
    tmp_path: Path, monkeypatch
) -> None:
    from threading import Event

    from beatneat.automation import audio_leveling_operations

    paths, first = _leveling_track(tmp_path)
    second = first.with_name("Second.flac")
    second.write_bytes(first.read_bytes())
    before = {path: path.read_bytes() for path in (first, second)}
    started, release = Event(), Event()
    calls: list[Path] = []
    meter = audio_leveling_operations.measure_loudness

    def observe(source, **arguments):
        calls.append(source)
        if len(calls) == 2:
            started.set()
            assert release.wait(timeout=20)
        return meter(source, **arguments)

    monkeypatch.setattr(audio_leveling_operations, "measure_loudness", observe)
    with closing(AutomationService.open(paths)) as service:
        service.scan(roots=[first.parent])
        service.operation_runs.background = True
        request = {
            "scope": {"paths": [str(first), str(second)]},
            "method": "reencode",
            "mode": "both",
        }
        submitted = service.invoke("library.leveling.measure", {"request": request})
        run_id = submitted["run_id"]
        try:
            assert started.wait(timeout=20)
            service.stop_operation_run(run_id)
        finally:
            release.set()
        paused = service.get_operation_run(run_id, wait_seconds=25)
        assert paused["status"] == "paused", paused
        assert paused["result"]["completed_count"] == 1
        assert paused["result"]["stopped"] is True
        service.update_settings({"audio_leveling_physical_both": "tags_only"})
        service.resume_operation_run(run_id)
        finished = service.get_operation_run(run_id, wait_seconds=25)
        assert finished["status"] == "completed", finished
        assert finished["result"]["measured"] == 2
        assert finished["result"]["options"]["physical_both"] == "album_and_tags"
        assert calls == [second, first, first]
        assert {path: path.read_bytes() for path in before} == before


def test_execute_refuses_changed_bytes_after_a_confirmed_preview(tmp_path: Path) -> None:
    paths, source = _leveling_track(tmp_path)
    with closing(AutomationService.open(paths)) as service:
        service.scan(roots=[source.parent])
        request = {"scope": {"paths": [str(source)]}}
        measured = service.invoke("library.leveling.measure", {"request": request})
        preview = service.invoke(
            "library.leveling.preview", {"measurement_run_id": measured["run_id"]}
        )
        assert preview["ready_count"] == 1, preview
        changed = source.read_bytes() + b"synthetic concurrent change"
        source.write_bytes(changed)
        result = service.invoke(
            "library.leveling.execute", {"confirmation_id": preview["confirmation_id"]}
        )["result"]
        assert result["items"][0]["state"] == "FAILED", result
        assert source.read_bytes() == changed


def test_mp3_scope_reports_unsupported_tracks_without_a_decode(tmp_path: Path) -> None:
    paths, source = _leveling_track(tmp_path)
    with closing(AutomationService.open(paths)) as service:
        service.scan(roots=[source.parent])
        request = {"scope": {"paths": [str(source)]}, "method": "mp3"}
        assert service.invoke("library.leveling.plan", {"request": request})["potential_count"] == 0
        measured = service.invoke("library.leveling.measure", {"request": request})
        assert measured["result"]["measured"] == 0
        preview = service.invoke(
            "library.leveling.preview", {"measurement_run_id": measured["run_id"]}
        )
        assert preview["confirmation_id"] is None
