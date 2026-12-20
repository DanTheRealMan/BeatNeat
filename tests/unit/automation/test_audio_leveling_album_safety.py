"""Confirmed Audio leveling writes on isolated synthetic albums."""

from __future__ import annotations

import hashlib
import json
from contextlib import closing
from pathlib import Path

import pytest

from beatneat.application import format_conversion_transactions as transactions
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.decoded_audio import decode_audio
from beatneat.audio.format_conversion_verification import ConversionVerificationError
from beatneat.audio.lossless_codec import FfmpegCodec, run_streaming
from beatneat.audio.loudness import LoudnessMeasurement, combine_loudness, measure_loudness
from beatneat.audio.loudness_tags import read_loudness_tags
from beatneat.automation import audio_leveling_writes
from beatneat.automation.service import AutomationService
from beatneat.db.repositories import normalize_path
from beatneat.domain.audio_leveling import LevelingOptions, plan_leveling_gain
from beatneat.domain.loudness import (
    ALBUM_GAIN,
    ALBUM_MEMBERSHIP,
    ALBUM_PEAK,
    TRACK_GAIN,
    TRACK_PEAK,
)


@pytest.fixture(scope="module")
def ffmpeg() -> str:
    available = FfmpegCodec().availability()
    if available.ffmpeg is None or not available.available:
        pytest.skip("FFmpeg and FFprobe are required for the synthetic leveling album")
    return available.ffmpeg


def _write_track(executable: str, path: Path, *, number: int, total: int = 2) -> Path:
    codec = "libmp3lame" if path.suffix == ".mp3" else "flac"
    command = [
        executable,
        "-nostdin",
        "-v",
        "error",
        "-n",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency={443 if number == 1 else 997}:sample_rate=44100:duration=2",
        "-af",
        f"volume={1 if number == 1 else 0.5}",
        "-ac",
        "2",
        "-c:a",
        codec,
        "-metadata",
        f"title=Synthetic track {number}",
        "-metadata",
        "album=Synthetic album",
        "-metadata",
        "artist=Synthetic artist",
        "-metadata",
        "album_artist=Synthetic artist",
        "-metadata",
        f"track={number}/{total}",
        str(path),
    ]
    done = run_streaming(command, timeout=20, on_stdout=None, is_cancelled=None)
    assert not (done.returncode or done.stderr or done.timed_out), done
    return path


def _album(tmp_path: Path, ffmpeg: str, *, suffix: str = ".mp3"):
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-leveling-album")
    folder = seeded.media_directory / "Synthetic album"
    folder.mkdir()
    tracks = tuple(
        _write_track(ffmpeg, folder / f"{number:02d} Synthetic track{suffix}", number=number)
        for number in (1, 2)
    )
    return seeded, tracks


def _preview(service: AutomationService, tracks: tuple[Path, ...], method: str = "mp3"):
    service.scan(roots=[tracks[0].parent])
    request = {
        "scope": {"paths": [str(path) for path in tracks]},
        "method": method,
        "mode": "both",
        "target_lufs": -18,
        "missing_only": False,
    }
    measured = service.invoke("library.leveling.measure", {"request": request})
    assert measured["status"] == "completed", measured
    assert measured["result"]["measured"] == len(tracks), measured
    preview = service.invoke("library.leveling.preview", {"measurement_run_id": measured["run_id"]})
    assert preview["ready_count"] == len(tracks), preview
    assert preview["confirmation_id"], preview
    return preview


def _write_album(service: AutomationService, preview):
    run = service.invoke(
        "library.leveling.execute", {"confirmation_id": preview["confirmation_id"]}
    )
    assert run["status"] == "completed", run
    return run["result"]["items"]


@pytest.mark.parametrize(("method", "suffix"), [("mp3", ".mp3"), ("reencode", ".flac")])
def test_physical_both_applies_one_album_gain_and_tags_real_staged_audio(
    tmp_path: Path, ffmpeg: str, monkeypatch: pytest.MonkeyPatch, method: str, suffix: str
) -> None:
    seeded, tracks = _album(tmp_path, ffmpeg, suffix=suffix)
    original = [path.read_bytes() for path in tracks]
    before = [measure_loudness(path, ffmpeg=ffmpeg, true_peak=True) for path in tracks]
    observed: list[tuple[Path, LoudnessMeasurement]] = []

    def record_output(path: Path, **kwargs):
        output = measure_loudness(path, **kwargs)
        observed.append((path, output))
        return output

    monkeypatch.setattr(audio_leveling_writes, "measure_loudness", record_output)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        preview = _preview(service, tracks, method)
        planned = [item["applied_gain_db"] for item in preview["items"]]
        assert planned[0] == planned[1] and planned[0] != 0, preview
        assert [path.read_bytes() for path in tracks] == original
        receipts = _write_album(service, preview)
        assert [receipt["state"] for receipt in receipts] == ["COMMITTED", "COMMITTED"], receipts
        assert len(observed) == 2 and all(path not in tracks for path, _ in observed)
        after = [measure_loudness(path, ffmpeg=ffmpeg, true_peak=True) for path in tracks]
        assert [measurement for _, measurement in observed] == after
        assert [
            item.integrated_lufs - old.integrated_lufs
            for item, old in zip(after, before, strict=True)
        ] == pytest.approx(planned, abs=0.12)
        assert all(path.read_bytes() != data for path, data in zip(tracks, original, strict=True))
        assert after[0].integrated_lufs - after[1].integrated_lufs == pytest.approx(
            before[0].integrated_lufs - before[1].integrated_lufs, abs=0.05
        )

        tags = [read_loudness_tags(path) for path in tracks]
        assert tags[0][TRACK_GAIN] != tags[1][TRACK_GAIN]
        combined = combine_loudness(after)
        membership = hashlib.sha256(
            json.dumps(
                sorted(normalize_path(path) for path in tracks),
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        options = LevelingOptions(target_lufs=-18)
        album_gain = plan_leveling_gain(options, combined.integrated_lufs, combined.peak).gain_db
        for path, track_tags, measurement, receipt in zip(
            tracks, tags, after, receipts, strict=True
        ):
            track_gain = plan_leveling_gain(
                options, measurement.integrated_lufs, measurement.peak
            ).gain_db
            assert track_tags[TRACK_GAIN] == (f"{track_gain:+.2f} dB",)
            assert track_tags[TRACK_PEAK] == (f"{measurement.peak:.6f}",)
            assert track_tags[ALBUM_GAIN] == (f"{album_gain:+.2f} dB",)
            assert track_tags[ALBUM_PEAK] == (f"{combined.peak:.6f}",)
            assert track_tags[ALBUM_MEMBERSHIP] == (membership,)
            assert receipt["outcome"]["output_true_peak_dbtp"] <= -1.0
            assert hashlib.sha256(path.read_bytes()).hexdigest() == receipt["outcome"]["sha256"]
            pcm = decode_audio(
                path,
                ffmpeg=ffmpeg,
                sample_format="f32le",
                channels=2,
                sample_rate=44_100,
                local_audio_only=True,
            )
            assert pcm.clean
            assert pcm.sha256 == receipt["outcome"]["output_pcm_sha256"]

        for receipt in receipts:
            undone = service.invoke(
                "library.leveling.undo", {"operation_id": receipt["operation_id"]}
            )
            assert undone["state"] == "UNDONE", undone
        assert [path.read_bytes() for path in tracks] == original


@pytest.mark.parametrize("phase", ["verify", "retag"])
def test_a_second_album_stage_failure_publishes_neither_member(
    tmp_path: Path, ffmpeg: str, monkeypatch: pytest.MonkeyPatch, phase: str
) -> None:
    seeded, tracks = _album(tmp_path, ffmpeg)
    original = [path.read_bytes() for path in tracks]
    tx = transactions.FormatConversionTransactions
    method = "stage_prepared" if phase == "verify" else "retag_prepared"
    checked = getattr(tx, method)
    injected = []

    def refuse_second(self, candidate, prepare):
        work = candidate if phase == "verify" else candidate.work
        if work.paths.source != tracks[1]:
            return checked(self, candidate, prepare)

        def prepare_and_refuse(source: Path, stage: Path):
            prepare(source, stage)

            def refuse():
                injected.append(stage)
                raise ConversionVerificationError("Synthetic second-track verification failure.")

            return refuse

        return checked(self, candidate, prepare_and_refuse)

    monkeypatch.setattr(tx, method, refuse_second)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        receipts = _write_album(service, _preview(service, tracks))
        assert len(injected) == 1
        assert [item["state"] for item in receipts] == ["FAILED", "FAILED"], receipts
        assert any("Synthetic second-track" in item["message"] for item in receipts)
        assert [path.read_bytes() for path in tracks] == original
        assert not list(tracks[0].parent.glob(".convert-*"))


def test_album_membership_is_rechecked_after_all_stages_and_tags(
    tmp_path: Path, ffmpeg: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, tracks = _album(tmp_path, ffmpeg)
    original = [path.read_bytes() for path in tracks]
    inventory_newcomer = tracks[0].parent / "03 Synthetic track.mp3"
    tx = transactions.FormatConversionTransactions
    checked = tx.retag_prepared
    newcomer = []

    def add_track_after_last_retag(self, stage, prepare):
        retagged = checked(self, stage, prepare)
        if stage.work.paths.source == tracks[1]:
            assert retagged.error is None, retagged
            # An external rip lands after the first membership check and all verified stage work.
            _write_track(ffmpeg, inventory_newcomer, number=3, total=3)
            newcomer.append(inventory_newcomer.read_bytes())
        return retagged

    monkeypatch.setattr(tx, "retag_prepared", add_track_after_last_retag)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        receipts = _write_album(service, _preview(service, tracks))
        assert len(newcomer) == 1
        assert [item["state"] for item in receipts] == ["FAILED", "FAILED"], receipts
        assert all("membership" in item["message"].lower() for item in receipts)
        assert [path.read_bytes() for path in tracks] == original
        assert inventory_newcomer.read_bytes() == newcomer[0]


def test_later_album_promotion_failure_restores_the_first_original(
    tmp_path: Path, ffmpeg: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, tracks = _album(tmp_path, ffmpeg)
    original = [path.read_bytes() for path in tracks]
    promote = transactions._publish_without_replace
    failed = []

    def refuse_second(stage: Path, target: Path) -> None:
        if target == tracks[1] and stage.name == ".audio.mp3":
            assert tracks[0].read_bytes() != original[0]
            assert not target.exists()
            failed.append(target)
            raise OSError("Synthetic second-track promotion interruption.")
        promote(stage, target)

    monkeypatch.setattr(transactions, "_publish_without_replace", refuse_second)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        receipts = _write_album(service, _preview(service, tracks))
        assert failed == [tracks[1]]
        assert [item["state"] for item in receipts] == ["UNDONE", "FAILED"], receipts
        assert [path.read_bytes() for path in tracks] == original
        assert not list(tracks[0].parent.glob(".convert-*"))
