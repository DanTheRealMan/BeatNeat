"""Run the read-only audio tools over valid synthetic audio beside damaged containers."""

from base64 import b64encode
from contextlib import closing
from pathlib import Path

import pytest

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.audio.synthetic_media import write_wav
from beatneat.audio.tempo_signal import TempoKeyMeasurement
from beatneat.automation import tempo_key_batch
from beatneat.automation.decode_verify_runs import MAX_READ_TRIES
from beatneat.automation.service import AutomationService
from beatneat.db.repositories import InventoryRepository


@pytest.mark.usefixtures("temporary_worker_limit")
def test_mixed_library_read_jobs_keep_the_results_from_good_audio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    codec = FfmpegCodec()
    if not codec.availability().available:
        pytest.skip("FFmpeg and FFprobe are needed to decode the synthetic fixtures.")
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-read-jobs")
    root = seeded.media_directory
    good_wav = write_wav(root / "98-Readable.wav", seconds=4, sample_rate=44_100)
    good = root / "99-Readable.flac"
    codec.encode_flac(good_wav, good, sample_bits=16, compression_level=5, comments={})
    corrupt = {}
    for suffix in (".m4a", ".mp4", ".flac", ".mp3", ".ogg", ".wav"):
        for name, payload in (("zero", bytes(8192)), ("short", b"0123456789")):
            path = root / f"01-{name}-{suffix[1:]}{suffix}"
            path.write_bytes(payload)
            corrupt[path] = payload
    disguised = root / "02-Disguised.m4a"
    corrupt[disguised] = seeded.source_path.read_bytes()
    disguised.write_bytes(corrupt[disguised])
    vanished = root / "03-Vanished.flac"
    vanished.write_bytes(good.read_bytes())
    directory = root / "04-Directory.flac"
    directory.write_bytes(good.read_bytes())
    paths = [*corrupt, vanished, directory, good_wav, good]
    named = [str(path) for path in paths]
    monkeypatch.setattr(tempo_key_batch, "analysis_available", lambda: True)
    monkeypatch.setattr(
        tempo_key_batch,
        "analyse_file",
        lambda path, **_: (
            TempoKeyMeasurement("measured", 120.0)
            if path == good
            else TempoKeyMeasurement("decode_failed")
        ),
    )

    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings({"decode_verify_workers": 1, "worker_processes": 1})
        scan = service.scan(roots=[root])
        assert not scan["cancelled"]
        with service.session_factory() as session:
            inventory = InventoryRepository(session)
            assert inventory.get_by_path(good).duration_seconds == pytest.approx(4.0)
            needs_attention = inventory.get_by_path(root / "01-zero-m4a.m4a")
            assert needs_attention.status == "error"
        vanished.unlink()
        directory.unlink()
        directory.mkdir()
        tempo = service.invoke("library.tempo_key.batch.measure", {"scope": {"paths": named}})
        assert tempo["status"] == "completed", tempo["error"]
        assert tempo["result"]["measured"] == 1
        assert tempo["result"]["unreadable_count"] == len(corrupt) - 2  # WAV stays out of scope.
        covers = service.read_cover_facts(paths=paths, reread=True, include_unreadable=True)
        assert covers["status"] == "completed"
        assert covers["by_outcome"]["unavailable"] == 1
        assert covers["by_outcome"]["changed_since_scan"] == 1
        decode = service.submit_operation_run(
            "library.decode_verify.audit", {"mode": "all", "paths": named, "include_failed": True}
        )
        for _ in range(MAX_READ_TRIES - 1):
            if decode["status"] != "paused":
                break
            assert decode["controls"]["continue"]
            decode = service.resume_operation_run(decode["run_id"])
        assert decode["status"] == "completed", decode
        findings = service.decode_findings(statuses=["verified", "undecodable", "damaged"])
        verdicts = {Path(row["path"]): row["status"] for row in findings["items"]}
        assert verdicts[good] == "verified"
        assert verdicts[root / "01-zero-mp3.mp3"] == "undecodable"
        assert verdicts[root / "01-short-mp3.mp3"] == "undecodable"
        leveling = service.invoke(
            "library.leveling.measure", {"request": {"scope": {"paths": named}}}
        )
        assert leveling["status"] == "completed"
        assert leveling["result"]["measured"] >= 1
        assert leveling["result"]["completed_count"] > leveling["result"]["measured"]
        conversion = service.invoke(
            "library.convert_formats.preview",
            {
                "request": {"scope": {"paths": named}, "target": "flac"},
            },
        )
        converted = {Path(item["source"]): item["status"] for item in conversion["items"]}
        assert converted[good_wav] == "ready"
        assert converted[disguised] == "unreadable"
        assert all(converted.get(path) != "ready" for path in corrupt)
        audit = service.audit_loudness_tags()
        audited = {Path(item["path"]): item["findings"] for item in audit["items"]}
        assert good in audited
        assert audited[vanished]
        assert audited[directory]
        data = "File,New tag\n" + "".join(f'"{p}",New title\n' for p in paths)
        tagged = service.invoke(
            "library.tags.import.preview",
            {
                "csv_base64": b64encode(data.encode()).decode("ascii"),
                "encoding": "utf-8-sig",
                "identity_column": "File",
                "identity_kind": "path",
                "field_columns": {"New tag": "title"},
            },
        )
        assert tagged["status"] == "ready"
        assert {Path(item["path"]) for item in tagged["items"]} == {good, good_wav}
        assert len(tagged["refusals"]) == len(corrupt) + 2
        assert all(path.read_bytes() == payload for path, payload in corrupt.items())


def test_read_job_plans_explain_files_the_scan_could_not_inspect(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-scan-errors")
    source = seeded.source_path
    corrupt = source.with_name("zero-filled.m4a")
    corrupt.write_bytes(bytes(8192))
    good = source.with_name("second-readable.mp3")
    good.write_bytes(source.read_bytes())
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.scan(roots=[source.parent])
        paths = [good, corrupt]
        fingerprint = service.fingerprint_missing(paths=paths, count_only=True)
        assert fingerprint["selected"] == 1
        assert fingerprint["scan_errors"] == 1
        assert "could not inspect" in fingerprint["scan_error_note"]
        decode = service.invoke(
            "library.decode_verify.audit",
            {"paths": [str(path) for path in paths], "mode": "all", "count_only": True},
        )
        assert decode["selected"] == 1
        assert decode["scan_errors"] == 1
        assert "could not inspect" in decode["scan_error_note"]
