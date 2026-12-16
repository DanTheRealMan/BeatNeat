"""Second independent check of 0.8.65's "one unreadable file" part, on the joined version.

Synthetic fixtures only, built in each test's own temporary folder.
"""

from __future__ import annotations

import ctypes
import shutil
import sys
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import update

from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.audio.synthetic_media import write_wav
from beatneat.audio.tempo_signal import TempoKeyMeasurement
from beatneat.automation import mood_batch, mood_operations, tempo_key_batch
from beatneat.automation.service import AutomationService
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.mood_measurements import AxisReading, MoodReading

needs_fpcalc = pytest.mark.skipif(
    shutil.which("fpcalc") is None, reason="fpcalc is needed for the real fingerprint"
)
TEMPO = "library.tempo_key.batch.measure"
MOOD = "library.mood.batch.measure"
RESULTS = {
    TEMPO: "library.tempo_key.batch.results",
    MOOD: "library.mood.batch.results",
}


@contextmanager
def _held_by_another_program(path: Path) -> Iterator[None]:
    """Open ``path`` without sharing, as a program writing or exclusively reading it does."""

    if sys.platform != "win32":
        pytest.skip("Windows sharing modes")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = ctypes.c_void_p
    handle = kernel32.CreateFileW(str(path), 0x80000000, 0, None, 3, 0x80, None)
    assert handle not in (None, ctypes.c_void_p(-1).value), ctypes.get_last_error()
    try:
        yield
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(handle))


def _statuses(service: AutomationService, operation: str, run_id: str) -> dict[Path, str]:
    page = service.invoke(RESULTS[operation], {"run_id": run_id})
    return {Path(item["path"]): item["status"] for item in page["items"]}


def _tempo_fakes(monkeypatch: pytest.MonkeyPatch, analyse) -> None:
    monkeypatch.setattr(tempo_key_batch, "analysis_available", lambda: True)
    monkeypatch.setattr(tempo_key_batch, "resolve_ffmpeg", lambda _value: "fixture-ffmpeg")
    monkeypatch.setattr(tempo_key_batch, "analyse_file", analyse)


def _mood_fakes(monkeypatch: pytest.MonkeyPatch) -> None:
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


def _tracks(service: AutomationService, seeded: UatSeedResult, count: int) -> list[Path]:
    source = seeded.source_path
    paths = [source.with_name(f"{index:02}-Track.mp3") for index in range(1, count + 1)]
    for path in paths:
        path.write_bytes(source.read_bytes())
    service.scan(roots=[source.parent])
    with service.session_factory.begin() as session:
        session.execute(update(InventoryRecordModel).values(duration_seconds=12.0))
    return paths


@pytest.fixture
def library(
    temporary_worker_limit: None, tmp_path: Path
) -> Iterator[tuple[AutomationService, UatSeedResult]]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-verify")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings(
            {"worker_processes": 1, "mood_model_directory": str(seeded.source_path.parent)}
        )
        yield service, seeded


@pytest.mark.parametrize("operation", [TEMPO, MOOD])
def test_a_paused_measurement_continues_after_an_outage_scan(
    library, monkeypatch, operation
) -> None:
    """The nightly run: paused at the window's end, continued the next night in the same run. A
    scan during a share outage in the day marks the folder unavailable; the share is back."""

    service, seeded = library
    first, second, third = _tracks(service, seeded, 3)
    monkeypatch.setattr(tempo_key_batch, "_CHECKPOINT_TRACKS", 1)
    monkeypatch.setattr(mood_batch, "_CHECKPOINT_TRACKS", 1)
    read: list[Path] = []

    def reading(path: Path) -> None:
        if not read:
            (run,) = service.list_operation_runs(operation=operation)["runs"]
            service.pause_operation_run(run["run_id"])
        read.append(path)

    def analyse(path: Path, **_options: object) -> TempoKeyMeasurement:
        reading(path)
        return TempoKeyMeasurement("measured", 120.0, "A minor", 45.0)

    def decode(path: Path, **_options: object) -> bytes:
        reading(path)
        return b"fixture pcm"

    _tempo_fakes(monkeypatch, analyse)
    _mood_fakes(monkeypatch)
    monkeypatch.setattr(mood_operations, "decode_window", decode)
    run = service.invoke(operation, {"scope": {"paths": [str(first), str(second), str(third)]}})
    assert run["status"] == "paused", run
    assert read == [first]

    root = seeded.source_path.parent
    away = root.with_name("Disconnected")
    root.rename(away)
    service.scan(roots=[root])  # during the outage
    away.rename(root)

    continued = service.resume_operation_run(run["run_id"])
    assert continued["status"] == "completed", continued
    assert _statuses(service, operation, continued["run_id"]) == {
        first: "measured",
        second: "measured",
        third: "measured",
    }
    # Mood sets the track it was asked to pause at aside (not saved) and reads it again.
    assert read == [first, *([first] if operation == MOOD else []), second, third]


@pytest.mark.parametrize("operation", [TEMPO, MOOD])
def test_a_share_that_blinks_during_a_decode_does_not_blame_the_file(
    library, monkeypatch, operation
) -> None:
    """The share drops during the decode and is back before the check after it."""

    service, seeded = library
    first, second = _tracks(service, seeded, 2)
    blinked: list[Path] = []

    def blink(path: Path) -> bool:
        if path == first and not blinked:
            blinked.append(path)
            return True
        return False

    _tempo_fakes(
        monkeypatch,
        lambda path, **_: (
            TempoKeyMeasurement("decode_failed")
            if blink(path)
            else TempoKeyMeasurement("measured", 120.0, "A minor", 45.0)
        ),
    )
    _mood_fakes(monkeypatch)
    monkeypatch.setattr(
        mood_operations, "decode_window", lambda path, **_: None if blink(path) else b"pcm"
    )
    run = service.invoke(operation, {"scope": {"paths": [str(first), str(second)]}})
    statuses = _statuses(service, operation, run["run_id"])
    assert statuses[second] == "measured"
    assert statuses[first] == "measured", run["result"]


def _real_good_file(tmp_path: Path, root: Path) -> Path:
    codec = FfmpegCodec()
    if not codec.availability().available:
        pytest.skip("FFmpeg is needed for the real decode.")
    wav = write_wav(tmp_path / "tone.wav", seconds=12, sample_rate=22_050)
    good = root / "50-Held.flac"
    codec.encode_flac(wav, good, sample_bits=16, compression_level=5, comments={})
    return good


def test_tempo_does_not_blame_a_file_another_program_holds(tmp_path, library) -> None:
    service, seeded = library
    good = _real_good_file(tmp_path, seeded.source_path.parent)
    service.scan(roots=[good.parent])
    with _held_by_another_program(good):
        run = service.invoke(TEMPO, {"scope": {"paths": [str(good)]}})
    item = service.invoke(RESULTS[TEMPO], {"run_id": run["run_id"]})["items"][0]
    assert run["status"] == "completed"
    assert item["status"] == "read_failed", item


def test_mood_does_not_blame_a_file_another_program_holds(tmp_path, library, monkeypatch) -> None:
    service, seeded = library
    _mood_fakes(monkeypatch)
    good = _real_good_file(tmp_path, seeded.source_path.parent)
    service.scan(roots=[good.parent])
    with _held_by_another_program(good):
        run = service.invoke(MOOD, {"scope": {"paths": [str(good)]}})
    item = service.invoke(RESULTS[MOOD], {"run_id": run["run_id"]})["items"][0]
    assert item["status"] == "read_failed", item


@needs_fpcalc
def test_fingerprinting_does_not_blame_a_file_another_program_holds(tmp_path, library) -> None:
    service, seeded = library
    good = _real_good_file(tmp_path, seeded.source_path.parent)
    copy = good.with_name("51-Copy.flac")
    copy.write_bytes(good.read_bytes())
    service.scan(roots=[good.parent])
    with _held_by_another_program(good):
        result = service.invoke(
            "library.fingerprint.missing", {"paths": [str(good), str(copy)], "include_failed": True}
        )
    listed = service.list_unreadable_files(paths=[good])
    assert result["by_state"] == {"failed": 1, "ready": 1}, result
    assert listed["count"] == 0, (listed["items"], result["failures"])


@needs_fpcalc
def test_fingerprinting_does_not_blame_files_while_the_share_is_away(tmp_path, library) -> None:
    service, seeded = library
    root = seeded.source_path.parent
    good = _real_good_file(tmp_path, root)
    service.scan(roots=[root])
    away = root.with_name("Disconnected")
    root.rename(away)
    try:
        result = service.invoke(
            "library.fingerprint.missing", {"paths": [str(good)], "include_failed": True}
        )
    finally:
        away.rename(root)
    listed = service.list_unreadable_files(paths=[good])
    assert listed["count"] == 0, (listed["items"], result["failures"])


def test_full_decode_does_not_blame_a_file_another_program_holds(tmp_path, library) -> None:
    service, seeded = library
    good = _real_good_file(tmp_path, seeded.source_path.parent)
    service.scan(roots=[good.parent])
    service.update_settings({"decode_verify_workers": 1})
    with _held_by_another_program(good):
        run = service.submit_operation_run(
            "library.decode_verify.audit", {"mode": "all", "paths": [str(good)]}
        )
    findings = service.decode_findings(statuses=["undecodable", "damaged"])
    assert [row["path"] for row in findings["items"]] == [], run


def test_a_tempo_decoder_that_cannot_start_stops_the_run_with_continue(
    library, monkeypatch
) -> None:
    """Mood stops and offers Continue when its decoder cannot start. Tempo and key?"""

    service, seeded = library
    paths = _tracks(service, seeded, 3)
    _tempo_fakes(monkeypatch, lambda _path, **_: TempoKeyMeasurement("unavailable"))
    run = service.invoke(TEMPO, {"scope": {"paths": [str(path) for path in paths]}})
    assert (run["status"], bool(run["controls"]["continue"])) == ("failed", True), run["result"]


@pytest.mark.parametrize("operation", [TEMPO, MOOD])
def test_choosing_a_working_decoder_then_continue_works(library, monkeypatch, operation) -> None:
    """The message says "Check the FFmpeg executable, then Continue". The owner corrects the
    FFmpeg path in Settings and presses Continue."""

    service, seeded = library
    first, second = _tracks(service, seeded, 2)
    broken = seeded.source_path.parent.parent / "gone" / "ffmpeg.exe"
    works = seeded.source_path.parent.parent / "works" / "ffmpeg.exe"
    service.update_settings({"ffmpeg_executable": str(broken)})
    _mood_fakes(monkeypatch)
    monkeypatch.setattr(mood_operations, "decode_window", lambda _path, **_: b"pcm")
    real = mood_operations.load_mood

    def load(settings):
        if settings.ffmpeg_executable != str(works):
            raise ValueError(mood_operations.MOOD_DECODER_UNAVAILABLE)
        return real(settings)

    monkeypatch.setattr(mood_batch, "load_mood", load)
    monkeypatch.setattr(tempo_key_batch, "analysis_available", lambda: True)
    monkeypatch.setattr(
        tempo_key_batch, "resolve_ffmpeg", lambda value: value if value == str(works) else None
    )
    monkeypatch.setattr(
        tempo_key_batch,
        "analyse_file",
        lambda _path, **_: TempoKeyMeasurement("measured", 120.0, "A minor", 45.0),
    )
    run = service.invoke(operation, {"scope": {"paths": [str(first), str(second)]}})
    assert run["status"] == "failed"
    message = run["error"]["message"]
    assert run["controls"]["continue"], message
    service.update_settings({"ffmpeg_executable": str(works)})
    continued = service.resume_operation_run(run["run_id"])
    assert continued["status"] == "completed", (message, continued["error"])


def _mp3_with_one_bad_spot(target: Path) -> None:
    """A minute of noise as an MP3 that plays to its end, 600 damaged bytes 15 seconds in."""

    import subprocess

    found = FfmpegCodec().availability()
    if not found.available:
        pytest.skip("FFmpeg is needed for the real decode.")
    source = ["-f", "lavfi", "-i", "anoisesrc=d=60:c=pink:a=0.3"]
    subprocess.run(
        [str(found.ffmpeg), "-v", "error", "-y", *source, "-b:a", "128k", str(target)], check=True
    )
    data = bytearray(target.read_bytes())
    spot = len(data) // 4
    data[spot : spot + 600] = bytes(600)
    target.write_bytes(bytes(data))


@needs_fpcalc
def test_a_file_that_plays_with_one_bad_spot_is_not_called_unreadable(library) -> None:
    """It fingerprints and plays to its end, yet Home and the list say it cannot be read."""

    from beatneat.application.unreadable_files import health_fingerprint_failures

    service, seeded = library
    damaged = seeded.source_path.with_name("60-One bad spot.mp3")
    _mp3_with_one_bad_spot(damaged)
    service.scan(roots=[damaged.parent])
    prints = service.invoke("library.fingerprint.missing", {"paths": [str(damaged)]})
    assert prints["by_state"] == {"ready": 1}, prints
    service.invoke(TEMPO, {"scope": {"paths": [str(damaged)]}})
    listed = service.list_unreadable_files(paths=[damaged])["measurement_failures"]
    home = health_fingerprint_failures(service.session_factory).unreadable_line
    # Listing it is fine with words that are true; Home must not count it as unreadable.
    assert home is None, (home, listed["items"])
    assert not any("no audio" in item["message"] for item in listed["items"]), listed["items"]


def _damaged(root: Path, good: Path, playable: Path) -> dict[Path, bytes]:
    import struct

    def box(kind: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", 8 + len(payload)) + kind + payload

    ftyp = box(b"ftyp", b"M4A \x00\x00\x02\x00M4A mp42isom\x00\x00\x00\x00")
    files = {
        root / "01-Zeros.m4a": bytes(256 * 1024),
        root / "02-Cut short.m4a": (ftyp + box(b"mdat", bytes(200 * 1024)))[: 51 * 1024],
        root / "03-Really an MP3.m4a": playable.read_bytes(),
        root / "04-Half.flac": good.read_bytes()[: good.stat().st_size // 2],
    }
    for suffix in (".mp3", ".m4a", ".flac", ".ogg", ".opus"):
        files[root / f"05-Empty{suffix}"] = b""
        files[root / f"06-Zeros{suffix}"] = bytes(8192)
        files[root / f"07-Ten bytes{suffix}"] = b"0123456789"
    for path, payload in files.items():
        path.write_bytes(payload)
    return files


@pytest.mark.parametrize(
    "job", [TEMPO, MOOD, pytest.param("fingerprint", marks=needs_fpcalc), "decode", "glitches"]
)
def test_no_damaged_file_stops_a_run(tmp_path, library, monkeypatch, job) -> None:
    """Real FFmpeg and fpcalc over every damaged file, one that vanished and one now a folder."""

    service, seeded = library
    root = seeded.source_path.parent
    good = _real_good_file(tmp_path, root)
    playable = root / "51-Good.mp3"
    _mp3_with_one_bad_spot(playable)
    bad = _damaged(root, good, playable)
    vanished, replaced = root / "08-Vanished.flac", root / "09-Now a folder.flac"
    for path in (vanished, replaced):
        path.write_bytes(good.read_bytes())
    service.scan(roots=[root])
    service.update_settings({"worker_processes": 2, "decode_verify_workers": 1})
    with service.session_factory.begin() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.duration_seconds.is_(None))
            .values(duration_seconds=12.0)
        )
    vanished.unlink()
    replaced.unlink()
    replaced.mkdir()
    named = [str(path) for path in [*bad, vanished, replaced, good, playable]]
    if job == MOOD:
        _mood_fakes(monkeypatch)
        ffmpeg = str(FfmpegCodec().availability().ffmpeg)
        detector = mood_operations.load_mood(None)[0]
        monkeypatch.setattr(mood_batch, "load_mood", lambda _settings: (detector, ffmpeg))
    if job in RESULTS:
        run = service.invoke(job, {"scope": {"paths": named}})
        assert run["status"] == "completed", run["error"]
        statuses = _statuses(service, job, run["run_id"])
        assert statuses[vanished] == statuses[replaced] == "source_changed"
        assert statuses[good] in {"measured", "insufficient_signal"}, statuses
    elif job == "fingerprint":
        result = service.invoke(
            "library.fingerprint.missing", {"paths": named, "include_failed": True}
        )
        assert result["status"] == "completed", result
        assert result["by_state"]["ready"] >= 2, result  # the half file fingerprints too
    else:
        mode = "all" if job == "decode" else "stream_only"
        run = service.submit_operation_run(
            "library.decode_verify.audit", {"mode": mode, "paths": named}
        )
        for _ in range(4):
            if run["status"] != "paused":
                break
            run = service.resume_operation_run(run["run_id"])
        assert run["status"] == "completed", run
    assert all(path.read_bytes() == payload for path, payload in bad.items())


def test_a_decoder_that_hangs_is_ended_and_the_run_goes_on(library, monkeypatch) -> None:
    import time

    from beatneat.audio import tempo_signal
    from beatneat.audio.lossless_codec import run_streaming

    service, seeded = library
    first, second = _tracks(service, seeded, 2)
    real = tempo_signal.analyse_file

    def hangs(command, *, timeout, on_stdout, is_cancelled):
        del command, timeout
        stuck = [sys.executable, "-c", "import time; time.sleep(60)"]
        return run_streaming(stuck, timeout=1.0, on_stdout=on_stdout, is_cancelled=is_cancelled)

    _tempo_fakes(
        monkeypatch,
        lambda path, **options: (
            # Replace the batch runner to exercise a real hanging subprocess.
            real(path, **{**options, "runner": hangs})
            if path == first
            else TempoKeyMeasurement("measured", 120.0, "A minor", 45.0)
        ),
    )
    started = time.monotonic()
    run = service.invoke(TEMPO, {"scope": {"paths": [str(first), str(second)]}})
    assert run["status"] == "completed" and time.monotonic() - started < 30
    assert _statuses(service, TEMPO, run["run_id"])[second] == "measured"
