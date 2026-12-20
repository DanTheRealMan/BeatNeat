from __future__ import annotations

import base64
import wave
from pathlib import Path
from threading import Event
from typing import Any

import pytest

from beatneat.application.audio_quality import AnalysisSettings, QualityProfiles
from beatneat.application.library_analytics import compute_metrics
from beatneat.automation import lossy_origin_operations as origin
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.domain.audio_quality import DecodedFacts, HeaderFacts, QualityProfile
from beatneat.domain.scope import ScanRoot


def _profile(cutoff: int = 16_000) -> QualityProfile:
    return QualityProfile(
        HeaderFacts(codec="flac", lossless=True, sample_rate=44_100, bits_per_sample=16),
        DecodedFacts(
            seconds=12, rms_dbfs=-20, cutoff_hz=cutoff, cutoff_sharpness_db=30, effective_bits=16
        ),
        status="analysed",
    )


def test_audit_caches_current_results_and_ignores_changed_measurements(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    invalid = tmp_path / "Changed.flac"
    current = tmp_path / "Keep.flac"
    settings = UserSettings(decode_verify_workers=1)
    monkeypatch.setattr(service, "_settings", lambda: settings)
    monkeypatch.setattr(origin, "resolve_ffmpeg", lambda _configured: "test-ffmpeg")
    attempted: list[str] = []

    def measure(path: str, **_kwargs: Any) -> tuple[str, dict[str, Any], tuple[int, int], None]:
        attempted.append(path)
        return path, _profile().document(), (100, 75 if path == str(invalid) else 70), None

    monkeypatch.setattr(origin, "analyse_detached", measure)
    try:
        with service.session_factory.begin() as session:
            for path in (invalid, current):
                InventoryRepository(session).upsert_discovered_file(
                    path=path, size_bytes=100, modified_time_ns=70, status="ok"
                )
        outcome = service.invoke("library.lossy_origin.audit")
        assert outcome["counts"] == {"probably_lossy_origin": 1}
        assert outcome["changed_or_unavailable"] == 1
        assert attempted == [str(invalid), str(current)]
        attempted.clear()
        outcome = service.invoke("library.lossy_origin.audit")
        assert attempted == [str(invalid)]
        assert outcome["reused"] == 1
        results = service.invoke("library.lossy_origin.list", {"flagged_only": True})
        assert [row["path"] for row in results["items"]] == [str(current)]
        assert results["items"][0]["cutoff_hz"] == 16_000
        normal = QualityProfiles(service.session_factory, AnalysisSettings(on_preview="off"))
        assert normal.profile(str(current), 100, 70) is None
        opted_in = settings.model_copy(update={"lossy_origin_duplicate_ranking": True})
        measured = QualityProfiles(
            service.session_factory,
            AnalysisSettings.from_user_settings(opted_in),
        )
        assert measured.profile(str(current), 100, 70) == _profile()
        assert "origin_audit_sensitivity" in measured.settings.document()
        result = compute_metrics(service.session_factory, ["audio_origin"]).metrics[0]
        assert [(row.label, row.values) for row in result.rows] == [
            ("Probably lossy origin", (1.0,))
        ]

        settings = settings.model_copy(update={"duplicate_copies_transcode_sensitivity": "off"})
        attempted.clear()
        new_outcome = service.invoke("library.lossy_origin.audit")
        assert new_outcome["counts"] == {"uncertain": 1}
        assert attempted == [str(invalid)]
    finally:
        service.close()


def test_audit_limits_saved_scope_and_discards_a_concurrent_inventory_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    root = tmp_path / "Music"
    changed, current = root / "Changed.flac", root / "Current.flac"
    hidden, outside = root / ".Hidden.flac", tmp_path / "Outside.flac"
    monkeypatch.setattr(service, "_settings", lambda: UserSettings(decode_verify_workers=1))
    monkeypatch.setattr(origin, "resolve_ffmpeg", lambda _configured: "test-ffmpeg")
    measured: list[str] = []

    def measure(path: str, **_kwargs: Any) -> tuple[str, dict[str, Any], tuple[int, int], None]:
        measured.append(path)
        if path == str(changed):
            with service.session_factory.begin() as session:
                InventoryRepository(session).upsert_discovered_file(
                    path=changed, size_bytes=101, modified_time_ns=71, status="ok"
                )
        return path, _profile().document(), (100, 70), None

    monkeypatch.setattr(origin, "analyse_detached", measure)
    try:
        with service.session_factory.begin() as session:
            RootRepository(session).upsert_root(ScanRoot(root, recursive=True), available=True)
            for path in (changed, hidden, current, outside):
                InventoryRepository(session).upsert_discovered_file(
                    path=path, size_bytes=100, modified_time_ns=70, status="ok"
                )
        outcome = service.invoke("library.lossy_origin.audit")
        assert measured == [str(changed), str(current)]
        assert outcome["scope_count"] == 2
        assert outcome["measured"] == 1
        assert outcome["changed_or_unavailable"] == 1
        assert outcome["counts"] == {"probably_lossy_origin": 1}
        assert service.invoke("library.lossy_origin.list")["total"] == 1
    finally:
        service.close()


def test_stopped_audit_continues_with_saved_measurements(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    service.operation_runs.background = True
    started, release = Event(), Event()
    attempted: list[str] = []
    first, second = tmp_path / "A.flac", tmp_path / "B.flac"
    monkeypatch.setattr(service, "_settings", lambda: UserSettings(decode_verify_workers=1))
    monkeypatch.setattr(origin, "resolve_ffmpeg", lambda _configured: "test-ffmpeg")

    def measure(path: str, **_kwargs: Any) -> tuple[str, dict[str, Any], tuple[int, int], None]:
        attempted.append(path)
        if path == str(first):
            started.set()
            assert release.wait(10)
        return path, _profile().document(), (100, 70), None

    monkeypatch.setattr(origin, "analyse_detached", measure)
    try:
        with service.session_factory.begin() as session:
            for path in (first, second):
                InventoryRepository(session).upsert_discovered_file(
                    path=path, size_bytes=100, modified_time_ns=70, status="ok"
                )
        run = service.submit_operation_run("library.lossy_origin.audit")
        run_id = run["run_id"]
        assert started.wait(10)
        service.stop_operation_run(run_id)
        release.set()
        stopped = service.get_operation_run(run_id, wait_seconds=10)
        assert stopped["status"] == "paused"
        assert stopped["stop_reason"] == "paused"
        assert stopped["controls"]["resume"]
        assert attempted == [str(first)]
        service.resume_operation_run(run_id)
        completed = service.get_operation_run(run_id, wait_seconds=10)
        assert completed["status"] == "completed"
        assert completed["result"]["reused"] == 1
        assert attempted == [str(first), str(second)]
    finally:
        release.set()
        service.close()


def test_spectrogram_uses_a_current_inventory_snapshot(tmp_path: Path) -> None:
    if origin.resolve_ffmpeg(None) is None:
        pytest.skip("ffmpeg is unavailable")
    source = tmp_path / "Tone.wav"
    with wave.open(str(source), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8_000)
        audio.writeframes(b"\x90\x1a" * 10 + b"\x70\xe5" * 10)
        audio.writeframes((b"\x90\x1a" * 10 + b"\x70\xe5" * 10) * 800)
    original = source.read_bytes()
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        facts = source.stat()
        with service.session_factory.begin() as session:
            InventoryRepository(session).upsert_discovered_file(
                path=source,
                size_bytes=facts.st_size,
                modified_time_ns=facts.st_mtime_ns,
                status="ok",
            )
        result = service.invoke("library.lossy_origin.spectrogram", {"path": str(source)})
        assert result["media_type"] == "image/png"
        assert base64.b64decode(result["image_base64"]).startswith(b"\x89PNG\r\n\x1a\n")
        assert source.read_bytes() == original
        source.write_bytes(original + b"changed")
        with pytest.raises(ValueError, match="Scan this file again"):
            service.invoke("library.lossy_origin.spectrogram", {"path": str(source)})
    finally:
        service.close()
