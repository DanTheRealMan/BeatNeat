"""0.7.97 part A: P3-4 source checks inside the tranche and the fingerprint decode
fallback; P3-5 replacement copies for damaged sources.

Follow-up g: 117 rows refused ``source_recovery_required`` (102 untagged FLAC clips
never integrity-audited) until a manual ``library.integrity_audit`` and a retry tranche, about 40
minutes. Follow-up i finding 4: fpcalc stopped at a file's first corrupt frame (57
sub-fingerprints). Analysis 2.7: 16 damaged files at write time kept on a hand list. Synthetic
seed, fake fpcalc/ffmpeg runners only."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from beatneat.application.fingerprint_service import FingerprintService, fingerprint_is_short
from beatneat.application.replacement_copies import replacement_candidates
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.fingerprint import (
    ChromaprintAdapter,
    FingerprintAvailability,
    FingerprintDecodeError,
    FingerprintGenerationError,
    FingerprintResult,
)
from beatneat.audio.synthetic_media import write_flac
from beatneat.automation.service import AutomationService
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.chromaprint import compress_fingerprint

LONG = compress_fingerprint([(index * 2654435761) & 0xFFFFFFFF for index in range(900)])
CUT = compress_fingerprint([(index * 2654435761) & 0xFFFFFFFF for index in range(57)])


class _Adapter:
    """fpcalc that fails (or stops early) on the raw file; the decode gives the whole print."""

    decode_fallback = True

    def __init__(self, *, raw: str | None) -> None:
        self.raw = raw
        self.decoded: list[Path] = []

    @staticmethod
    def availability() -> FingerprintAvailability:
        return FingerprintAvailability(True, "fake", "fake")

    def fingerprint(self, path: Path) -> FingerprintResult:
        if self.raw is None:
            raise FingerprintDecodeError("Error reading from the audio source")
        return FingerprintResult(self.raw, 200.0)

    def fingerprint_decoded(self, path: Path) -> FingerprintResult:
        self.decoded.append(path)
        return FingerprintResult(LONG, 200.0, decoded=True)


def _seeded(tmp_path: Path, name: str) -> tuple[Any, AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    return seeded, AutomationService.open(seeded.app_paths)


def _set_duration(service: AutomationService, path: Path, seconds: float) -> None:
    with service.session_factory.begin() as session:
        record = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
        )
        assert record is not None
        record.duration_seconds = seconds


def test_a_short_or_failed_fpcalc_print_is_taken_from_the_decode(tmp_path: Path) -> None:
    seeded, service = _seeded(tmp_path, "decode-fallback")
    try:
        _set_duration(service, seeded.source_path, 200.0)
        assert fingerprint_is_short(FingerprintResult(CUT, 200.0), 200.0)
        assert not fingerprint_is_short(FingerprintResult(LONG, 200.0), 200.0)
        short = _Adapter(raw=CUT)
        after_short = FingerprintService(service.session_factory, short).fingerprint_file(
            seeded.source_path
        )
        failing = _Adapter(raw=None)
        after_failure = FingerprintService(service.session_factory, failing).fingerprint_file(
            seeded.source_path
        )
        raw_only = _Adapter(raw=CUT)
        raw_only.decode_fallback = False
        kept = FingerprintService(service.session_factory, raw_only).fingerprint_file(
            seeded.source_path
        )
    finally:
        service.close()

    assert after_short.fingerprint == LONG and short.decoded == [seeded.source_path]
    assert after_failure.fingerprint == LONG
    assert getattr(after_failure.fingerprint_state, "value", after_failure.fingerprint_state) == (
        "ready"
    )
    assert kept.fingerprint == CUT and raw_only.decoded == []


def test_the_adapter_decodes_with_ffmpeg_and_deletes_the_copy(tmp_path: Path) -> None:
    calls: list[list[str]] = []
    written: list[Path] = []

    def runner(command: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        if command[0].endswith("ffmpeg"):
            out = Path(command[-1])
            out.write_bytes(b"RIFF" + b"\x00" * 200)
            written.append(out)
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(
            command, 0, stdout=json.dumps({"fingerprint": LONG, "duration": 200.5}), stderr=""
        )

    source = tmp_path / "damaged.mp3"
    source.write_bytes(b"\xff\xfb" * 100)
    adapter = ChromaprintAdapter(
        which=lambda name: f"C:/tools/{name}",
        runner=runner,  # type: ignore[arg-type]
        decode_fallback=True,
    )
    result = adapter.fingerprint_decoded(source)
    off = ChromaprintAdapter(which=lambda name: name, runner=runner)  # type: ignore[arg-type]
    with pytest.raises(FingerprintGenerationError):
        off.fingerprint_decoded(source)

    assert result.decoded and result.fingerprint == LONG
    assert "-err_detect" in calls[0] and "ignore_err" in calls[0]
    assert written and not written[0].exists()
    assert str(source) in adapter.decoded_paths


def _untagged_flac(service: AutomationService, seeded: Any) -> Path:
    path = write_flac(seeded.media_directory / "Clips" / "untitled.flac", seconds=3.0)
    service.scan(selected_files=[path])
    return path


@pytest.mark.parametrize("setting", ["run_missing", "refuse"])
def test_an_untagged_never_audited_flac_is_audited_in_the_freeze(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, setting: str
) -> None:
    from tests.unit.automation.test_v0782_full_auto_plan import enable

    seeded, service = _seeded(tmp_path, f"source-checks-{setting}")
    try:
        enable(service, seeded, monkeypatch)
        service.update_settings(
            {
                "tranche_pilot_size": 1,
                "tranche_source_checks": setting,
                "fingerprint_executable": "no-such-fpcalc-for-this-test",
            }
        )
        path = _untagged_flac(service, seeded)
        items = [
            {
                "path": str(path),
                "decision": "values",
                "values": {"title": "Jingle", "artist": "Budweiser", "album": "Commercials"},
                "note": "An untagged clip named by its folder and length.",
            }
        ]
        preview = service.preview_tranche(items, name="clips")
        result = service.execute_tranche(
            items,
            confirmation_id=preview["confirmation_id"],
            name=preview["name"],
            continue_after_gate=True,
        )
    finally:
        service.close()

    (item,) = result["items"]
    if setting == "run_missing":
        assert item["state"] == "written", item
        assert item["detail"]["source_checks"]["audited"] is True
        assert result["steps"]["freeze"]["summary"]["source_audited"] == 1
    else:
        assert item["state"] != "written"
        assert item["outcome"] == "source_recovery_required", item
        assert "source_checks" not in item["detail"]
        assert result["receipt"]["needs_good_copy_count"] == 1


def test_a_damaged_source_lists_its_fingerprint_twin_and_copies(tmp_path: Path) -> None:
    seeded, service = _seeded(tmp_path, "replacements")
    try:
        damaged = seeded.source_path
        twin = seeded.media_directory / "Elsewhere" / "Disco Lady.flac"
        write_flac(twin, seconds=2.0)
        same_song = seeded.media_directory / "Elsewhere" / "Disco Lady (copy).mp3"
        same_song.write_bytes(damaged.read_bytes())
        service.scan(selected_files=[twin, same_song])
        with service.session_factory.begin() as session:
            for record in session.scalars(select(InventoryRecordModel)):
                record.duration_seconds = 200.0
                record.title = "Disco Lady"
                record.artist = "Johnnie Taylor"
                if record.path == str(damaged):
                    record.fingerprint = LONG
                    record.audio_integrity_state = "fail"
                    record.audio_integrity_summary = "Audio stream is damaged."
                elif record.path == str(twin):
                    record.fingerprint = LONG
                    record.audio_integrity_state = "pass"
                    record.bitrate = 900
                else:
                    record.fingerprint = None
                    record.audio_integrity_state = "pass"
                    record.bitrate = 128
        entries = replacement_candidates(service.session_factory, [damaged])
        listed = replacement_candidates(service.session_factory, [damaged], with_candidates=False)
    finally:
        service.close()

    (entry,) = entries
    assert [candidate["path"] for candidate in entry["candidates"]] == [str(twin), str(same_song)]
    assert entry["candidates"][0]["proof"] == "fingerprint_twin"
    assert entry["candidates"][0]["lossless"] is True
    assert entry["candidates"][1]["proof"] == "same_title_and_length"
    assert entry["follow_up"]["arguments"]["paths"] == [str(damaged), str(twin)]
    assert "candidates" not in listed[0] and listed[0]["damage"] == "Audio stream is damaged."
