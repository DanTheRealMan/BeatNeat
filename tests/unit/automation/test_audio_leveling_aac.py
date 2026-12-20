"""Lossless AAC gain through Audio leveling: preview, verified write, tags only, Undo, Continue."""

from __future__ import annotations

import hashlib
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from threading import Event

import pytest
from tests.unit.audio.aac_gain_support import (
    HE_AAC_CONFIG,
    decode_floats,
    encode_m4a,
    require_ffmpeg,
    with_decoder_config,
    write_wav,
)

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.aac_global_gain import AAC_GAIN_STEP_DB, HE_AAC_REFUSAL, plan_aac_gain
from beatneat.audio.lossless_codec import run_streaming
from beatneat.audio.loudness_tags import read_loudness_tags
from beatneat.audio.media import media_audio_payload_digest
from beatneat.automation import audio_leveling_operations, audio_leveling_writes
from beatneat.automation.service import AutomationService
from beatneat.domain.audio_leveling import frame_gain_peak_dbtp
from beatneat.domain.loudness import ALBUM_GAIN, TRACK_GAIN


@pytest.fixture(scope="module")
def ffmpeg() -> str:
    return require_ffmpeg()


def _library(tmp_path: Path):
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-aac-leveling")


def _album(folder: Path, ffmpeg: str, *, he_second: bool = False) -> tuple[Path, Path]:
    folder.mkdir()
    tracks = []
    for number, amplitude in ((1, 1.0), (2, 0.5)):
        path = folder / f"{number:02d} Synthetic track.m4a"
        encode_m4a(
            ffmpeg,
            path,
            clicks=False,
            amplitude=amplitude,
            tags={
                "title": f"Synthetic track {number}",
                "album": "Synthetic album",
                "artist": "Synthetic artist",
                "album_artist": "Synthetic artist",
                "track": f"{number}/2",
            },
        )
        tracks.append(path)
    if he_second:
        tracks[1].write_bytes(with_decoder_config(tracks[1].read_bytes(), HE_AAC_CONFIG))
    return tracks[0], tracks[1]


def _preview(service: AutomationService, paths, *, mode: str = "track"):
    service.scan(roots=[paths[0].parent])
    request = {
        "scope": {"paths": [str(path) for path in paths]},
        "method": "mp3",
        "mode": mode,
        "target_lufs": -18,
        "missing_only": False,
    }
    measured = service.invoke("library.leveling.measure", {"request": request})
    assert measured["status"] == "completed", measured
    assert measured["result"]["measured"] == len(paths), measured
    preview = service.invoke("library.leveling.preview", {"measurement_run_id": measured["run_id"]})
    return measured, preview


def _execute(service: AutomationService, preview):
    run = service.invoke(
        "library.leveling.execute", {"confirmation_id": preview["confirmation_id"]}
    )
    assert run["status"] == "completed", run
    return run["result"]["items"]


def test_track_mode_writes_verified_lossless_aac_gain_and_undo_restores_it(
    tmp_path: Path, ffmpeg: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_second_decode(*_arguments, **_keywords):
        raise AssertionError("A proven frame gain needs no second true-peak decode.")

    monkeypatch.setattr(audio_leveling_writes, "verify_leveling_true_peak", no_second_decode)
    seeded = _library(tmp_path)
    source = encode_m4a(ffmpeg, seeded.media_directory / "Synthetic.m4a", clicks=False)
    original = source.read_bytes()
    copy = tmp_path / "Original.m4a"
    copy.write_bytes(original)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.scan(roots=[source.parent])
        count = service.invoke(
            "library.leveling.plan",
            {"request": {"scope": {"paths": [str(source)]}, "method": "mp3"}},
        )
        assert count["potential_count"] == 1
        assert "AAC-LC" in count["notice"]
        _measured, preview = _preview(service, [source])
        (item,) = preview["items"]
        assert item["status"] == "ready", item
        assert item["gain_method"] == "aac_frame_gain"
        steps = item["aac_steps"]
        assert steps and item["mp3_steps"] is None
        assert item["applied_gain_db"] == pytest.approx(steps * AAC_GAIN_STEP_DB)
        assert source.read_bytes() == original

        (receipt,) = _execute(service, preview)
        assert receipt["state"] == "COMMITTED", receipt
        assert receipt["gain_method"] == "aac_frame_gain"
        written = source.read_bytes()
        # Only the global gains changed: the bytes are exactly the planned stage.
        assert hashlib.sha256(written).hexdigest() == plan_aac_gain(copy, steps).staged_sha256
        peak = receipt["outcome"]["output_true_peak_dbtp"]
        assert peak == pytest.approx(
            frame_gain_peak_dbtp(item["track_peak"], steps * AAC_GAIN_STEP_DB)
        )
        assert peak <= -1.0
        before, after = decode_floats(ffmpeg, copy), decode_floats(ffmpeg, source)
        factor = 2.0 ** (steps / 4)
        assert max(abs(b - a * factor) for a, b in zip(before, after, strict=True)) <= 2e-6

        undone = service.invoke("library.leveling.undo", {"operation_id": receipt["operation_id"]})
        assert undone["state"] == "UNDONE", undone
        assert source.read_bytes() == original


def test_both_mode_gives_an_aac_album_one_gain_then_measures_fresh_tags(
    tmp_path: Path, ffmpeg: str
) -> None:
    seeded = _library(tmp_path)
    tracks = _album(seeded.media_directory / "Synthetic album", ffmpeg)
    original = [path.read_bytes() for path in tracks]
    with closing(AutomationService.open(seeded.app_paths)) as service:
        _measured, preview = _preview(service, tracks, mode="both")
        assert preview["ready_count"] == 2, preview
        methods = {item["gain_method"] for item in preview["items"]}
        steps = {item["aac_steps"] for item in preview["items"]}
        assert methods == {"aac_frame_gain"} and len(steps) == 1 and steps != {0}, preview

        receipts = _execute(service, preview)
        assert [receipt["state"] for receipt in receipts] == ["COMMITTED", "COMMITTED"], receipts
        assert {receipt["gain_method"] for receipt in receipts} == {"aac_frame_gain"}
        for path, data in zip(tracks, original, strict=True):
            assert path.read_bytes() != data
            tags = read_loudness_tags(path)
            assert TRACK_GAIN in tags and ALBUM_GAIN in tags
        for receipt in receipts:
            undone = service.invoke(
                "library.leveling.undo", {"operation_id": receipt["operation_id"]}
            )
            assert undone["state"] == "UNDONE", undone
        assert [path.read_bytes() for path in tracks] == original


def test_he_aac_gets_tags_only_with_a_plain_reason_beside_a_gained_file(
    tmp_path: Path, ffmpeg: str
) -> None:
    seeded = _library(tmp_path)
    gained = encode_m4a(ffmpeg, seeded.media_directory / "Low complexity.m4a", clicks=False)
    he_aac = seeded.media_directory / "High efficiency.m4a"
    he_aac.write_bytes(with_decoder_config(gained.read_bytes(), HE_AAC_CONFIG))
    he_audio = media_audio_payload_digest(he_aac)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        _measured, preview = _preview(service, [gained, he_aac])
        items = {Path(item["source"]).name: item for item in preview["items"]}
        tagged = items[he_aac.name]
        assert tagged["status"] == "ready", tagged
        assert tagged["gain_method"] == "tags"
        assert tagged["reason"] == f"Tags only: {HE_AAC_REFUSAL}"
        assert tagged["applied_gain_db"] is None and tagged["aac_steps"] is None
        assert items[gained.name]["gain_method"] == "aac_frame_gain"

        receipts = {Path(item["scope"]).name: item for item in _execute(service, preview)}
        assert {item["state"] for item in receipts.values()} == {"COMMITTED"}
        assert receipts[he_aac.name]["gain_method"] == "tags"
        assert media_audio_payload_digest(he_aac) == he_audio
        assert TRACK_GAIN in read_loudness_tags(he_aac)


def test_an_album_with_one_he_aac_track_keeps_its_balance_with_tags_only(
    tmp_path: Path, ffmpeg: str
) -> None:
    seeded = _library(tmp_path)
    tracks = _album(seeded.media_directory / "Synthetic album", ffmpeg, he_second=True)
    audio = [media_audio_payload_digest(path) for path in tracks]
    with closing(AutomationService.open(seeded.app_paths)) as service:
        _measured, preview = _preview(service, tracks, mode="both")
        first, second = preview["items"]
        assert (first["status"], second["status"]) == ("ready", "ready"), preview
        assert first["gain_method"] == second["gain_method"] == "tags"
        assert first["reason"].startswith("Tags only: another track in this album")
        assert second["reason"].startswith(f"Tags only: {HE_AAC_REFUSAL}")
        assert first["album_gain_db"] == second["album_gain_db"] is not None

        receipts = _execute(service, preview)
        assert [receipt["state"] for receipt in receipts] == ["COMMITTED", "COMMITTED"], receipts
        assert [media_audio_payload_digest(path) for path in tracks] == audio
        assert all(ALBUM_GAIN in read_loudness_tags(path) for path in tracks)


def _refused(service: AutomationService, operation: str, arguments, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        run = service.invoke(operation, arguments)
        raise ValueError(str(run.get("error") or run))


def test_the_aac_setting_binds_to_the_preview_in_both_directions(
    tmp_path: Path, ffmpeg: str
) -> None:
    seeded = _library(tmp_path)
    source = encode_m4a(ffmpeg, seeded.media_directory / "Synthetic.m4a", clicks=False)
    audio = media_audio_payload_digest(source)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        # Measured for lossless gain, then set to Tags only: the same measurement previews tags.
        measured, gained = _preview(service, [source])
        assert gained["items"][0]["gain_method"] == "aac_frame_gain"
        service.update_settings({"audio_leveling_aac_gain": "tags_only"})
        _refused(
            service,
            "library.leveling.execute",
            {"confirmation_id": gained["confirmation_id"]},
            "AAC files with lossless gain setting changed. Make a new preview",
        )
        preview = service.invoke(
            "library.leveling.preview", {"measurement_run_id": measured["run_id"]}
        )
        (item,) = preview["items"]
        assert item["gain_method"] == "tags", item
        assert "AAC files with lossless gain setting is Tags only" in item["reason"]
        (receipt,) = _execute(service, preview)
        assert receipt["state"] == "COMMITTED" and receipt["gain_method"] == "tags", receipt
        assert media_audio_payload_digest(source) == audio
        assert TRACK_GAIN in read_loudness_tags(source)

        # Measured as Tags only, then set to Lossless gain: only a new measurement can gain it.
        count = service.invoke(
            "library.leveling.plan",
            {"request": {"scope": {"paths": [str(source)]}, "method": "mp3"}},
        )
        assert "AAC files get playback tags only" in count["notice"]
        measured, _tags_preview = _preview(service, [source])
        service.update_settings({"audio_leveling_aac_gain": "lossless_gain"})
        _refused(
            service,
            "library.leveling.preview",
            {"measurement_run_id": measured["run_id"]},
            "changed since measuring. Measure again.",
        )


def test_a_changed_physical_both_setting_asks_for_a_new_measurement(
    tmp_path: Path, ffmpeg: str
) -> None:
    seeded = _library(tmp_path)
    tracks = _album(seeded.media_directory / "Synthetic album", ffmpeg)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        measured, preview = _preview(service, tracks, mode="both")
        service.update_settings({"audio_leveling_physical_both": "tags_only"})
        for operation, arguments in (
            ("library.leveling.execute", {"confirmation_id": preview["confirmation_id"]}),
            ("library.leveling.preview", {"measurement_run_id": measured["run_id"]}),
        ):
            _refused(service, operation, arguments, "Both with audio gain setting changed")


def test_a_gain_beyond_the_scale_factor_headroom_gets_tags_only(
    tmp_path: Path, ffmpeg: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = _library(tmp_path)
    source = encode_m4a(ffmpeg, seeded.media_directory / "Synthetic.m4a", clicks=False)
    survey = audio_leveling_operations.survey_aac_gain

    def no_room(path: Path, **arguments):
        return replace(survey(path, **arguments), headroom_up=0, headroom_down=0)

    monkeypatch.setattr(audio_leveling_operations, "survey_aac_gain", no_room)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        _measured, preview = _preview(service, [source])
        (item,) = preview["items"]
        assert item["status"] == "ready" and item["gain_method"] == "tags", item
        assert item["reason"].startswith("Tags only: the AAC scale factors allow +0 to -0")
        assert item["applied_gain_db"] is None


def test_other_audio_in_an_m4a_is_left_unchanged(tmp_path: Path, ffmpeg: str) -> None:
    seeded = _library(tmp_path)
    source = seeded.media_directory / "Lossless.m4a"
    wave = write_wav(tmp_path / "Lossless.wav", rate=44_100, channels=2, seconds=1.0, clicks=False)
    done = run_streaming(
        [ffmpeg, "-nostdin", "-v", "error", "-i", str(wave), "-c:a", "alac", str(source)],
        timeout=30,
        on_stdout=None,
        is_cancelled=None,
    )
    assert done.returncode == 0 and not done.stderr, done
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.scan(roots=[source.parent])
        request = {"scope": {"paths": [str(source)]}, "method": "mp3", "missing_only": False}
        measured = service.invoke("library.leveling.measure", {"request": request})
        preview = service.invoke(
            "library.leveling.preview", {"measurement_run_id": measured["run_id"]}
        )
        (item,) = preview["items"]
        assert item["status"] == "skipped", item
        assert item["reason"] == (
            "Lossless gain works on MP3 and AAC audio, so this ALAC file is left unchanged."
        )
        assert preview["confirmation_id"] is None


def test_an_unparseable_aac_file_gets_tags_only(tmp_path: Path, ffmpeg: str, monkeypatch) -> None:
    seeded = _library(tmp_path)
    source = encode_m4a(ffmpeg, seeded.media_directory / "Synthetic.m4a", clicks=False)

    def refuse(path: Path, **_arguments):
        raise audio_leveling_operations.AacGainError(
            "Frame 3 of the AAC audio can't be checked exactly: unreadable spectral data."
        )

    monkeypatch.setattr(audio_leveling_operations, "survey_aac_gain", refuse)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        _measured, preview = _preview(service, [source])
        (item,) = preview["items"]
        assert item["status"] == "ready" and item["gain_method"] == "tags", item
        assert item["reason"].startswith("Tags only: Frame 3 of the AAC audio")


def test_stop_and_continue_keep_aac_measurement_and_writes_resumable(
    tmp_path: Path, ffmpeg: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = _library(tmp_path)
    first = encode_m4a(ffmpeg, seeded.media_directory / "First.m4a", clicks=False)
    second = encode_m4a(ffmpeg, seeded.media_directory / "Second.m4a", clicks=False, amplitude=0.4)
    survey = audio_leveling_operations.survey_aac_gain
    plan = audio_leveling_writes.plan_aac_gain
    surveyed: list[Path] = []
    planned: list[Path] = []
    started, release = Event(), Event()

    def observe_survey(path: Path, **arguments):
        surveyed.append(path)
        if len(surveyed) == 2:
            # Stop while the second file's frames are being checked.
            started.set()
            assert release.wait(timeout=20)
        return survey(path, **arguments)

    def observe_plan(path: Path, steps: int, **arguments):
        planned.append(path)
        if len(planned) == 1:
            started.set()
            assert release.wait(timeout=20)
        return plan(path, steps, **arguments)

    monkeypatch.setattr(audio_leveling_operations, "survey_aac_gain", observe_survey)
    monkeypatch.setattr(audio_leveling_writes, "plan_aac_gain", observe_plan)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.scan(roots=[first.parent])
        service.operation_runs.background = True
        request = {
            "scope": {"paths": [str(first), str(second)]},
            "method": "mp3",
            "missing_only": False,
        }
        run_id = service.invoke("library.leveling.measure", {"request": request})["run_id"]
        try:
            assert started.wait(timeout=20)
            # 0.8.61 (job controls): Pause keeps the progress (it was Stop); Cancel discards it.
            service.pause_operation_run(run_id)
        finally:
            release.set()
        paused = service.get_operation_run(run_id, wait_seconds=25)
        assert paused["status"] == "paused", paused
        assert paused["result"]["completed_count"] == 1
        service.resume_operation_run(run_id)
        measured = service.get_operation_run(run_id, wait_seconds=25)
        assert measured["status"] == "completed", measured
        assert measured["result"]["measured"] == 2
        assert len(surveyed) == 3

        started.clear()
        release.clear()
        preview = service.invoke("library.leveling.preview", {"measurement_run_id": run_id})
        assert preview["ready_count"] == 2, preview
        write_id = service.invoke(
            "library.leveling.execute", {"confirmation_id": preview["confirmation_id"]}
        )["run_id"]
        try:
            assert started.wait(timeout=20)
            service.pause_operation_run(write_id)
        finally:
            release.set()
        stopped = service.get_operation_run(write_id, wait_seconds=25)
        assert stopped["status"] == "paused", stopped
        assert stopped["result"]["completed_count"] == 1
        service.resume_operation_run(write_id)
        done = service.get_operation_run(write_id, wait_seconds=25)
        assert done["status"] == "completed", done
        states = [(item["state"], item["gain_method"]) for item in done["result"]["items"]]
        assert states == [("COMMITTED", "aac_frame_gain")] * 2
        assert len(planned) == 2
