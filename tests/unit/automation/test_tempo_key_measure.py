"""One exact inventory path reaches the local estimator through shared automation."""

import asyncio
import json
from hashlib import sha256
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mutagen.id3 import ID3, TBPM
from sqlalchemy import update

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio import quality_analysis, tempo_signal
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.models import InventoryRecordModel


@pytest.mark.allow_loopback
def test_estimates_use_an_exact_library_path_and_leave_file_bytes_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-musical-analysis")
    original = seeded.source_path.read_bytes()
    unknown = tmp_path / "outside.mp3"
    unknown.write_bytes(original)
    calls: list[tuple[Path, str, float | None]] = []

    def analyse(
        path: Path, *, ffmpeg: str, duration_seconds: float | None, runner: object
    ) -> tempo_signal.TempoKeyMeasurement:
        calls.append((path, ffmpeg, duration_seconds))
        return tempo_signal.TempoKeyMeasurement(
            "measured",
            125.1,
            "F# minor",
            45.0,
            windows_read=3,
            bpm_agreements=2,
            key_agreements=3,
            bpm_confidence="supported",
        )

    monkeypatch.setattr(quality_analysis, "resolve_ffmpeg", lambda _path: "fixture-ffmpeg")
    monkeypatch.setattr(tempo_signal, "analyse_file", analyse)

    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory.begin() as session:
            session.execute(update(InventoryRecordModel).values(duration_seconds=90.0))
        operation = "library.tempo_key.measure"
        with pytest.raises(ValueError, match="Unknown inventory path"):
            service.invoke(operation, {"path": str(unknown)})
        assert calls == []

        result = service.invoke(operation, {"path": str(seeded.source_path)})
        assert result == {
            "path": str(seeded.source_path),
            "status": "measured",
            "bpm": 125.1,
            "initial_key": "F# minor",
            "analysed_seconds": 45.0,
            "windows_read": 3,
            "bpm_agreements": 2,
            "key_agreements": 3,
            "bpm_confidence": "supported",
        }

        token = "fixture-tempo-key-access"
        with TestClient(create_api_app(service, api_token=token)) as client:
            response = client.post(
                "/v1/library/tempo-key/measure",
                json={"path": str(seeded.source_path)},
                headers={"Authorization": f"Bearer {token}"},
            )
        assert response.status_code == 200
        assert response.json() == result
        assert calls == [(seeded.source_path, "fixture-ffmpeg", 90.0)] * 2
        assert seeded.source_path.read_bytes() == original
        monkeypatch.setattr(quality_analysis, "resolve_ffmpeg", lambda _path: None)
        unavailable = service.invoke(operation, {"path": str(seeded.source_path)})
        assert unavailable["status"] == "unavailable"
        assert unavailable["bpm"] is None and unavailable["initial_key"] is None
        assert len(calls) == 2
    finally:
        service.close()


def test_tag_comparison_respects_policies_and_verifies_the_read_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-musical-tag-comparison")
    original = seeded.source_path.read_bytes()
    estimate = tempo_signal.TempoKeyMeasurement("measured", 125.5, "F# minor", 45.0)
    monkeypatch.setattr(quality_analysis, "resolve_ffmpeg", lambda _path: "fixture-ffmpeg")
    monkeypatch.setattr(tempo_signal, "analyse_file", lambda _path, **_options: estimate)
    service = AutomationService.open(seeded.app_paths)
    arguments = {"path": str(seeded.source_path), "compare_tags": True}
    try:
        result = service.invoke("library.tempo_key.measure", arguments)
        assert result["tag_comparison"]["current"] == {}
        assert result["tag_comparison"]["proposed"] == {"bpm": 126, "initial_key": "F#m"}
        assert result["tag_comparison"]["source_identity"]["size_bytes"] == len(original)
        assert (
            result["tag_comparison"]["source_identity"]["sha256_hex"]
            == sha256(original).hexdigest()
        )
        assert seeded.source_path.read_bytes() == original

        tags = ID3(seeded.source_path)
        tags.add(TBPM(encoding=3, text=["90", "92"]))
        tags.save(seeded.source_path, v2_version=4)
        service.update_settings({"field_policy_bpm": "propose"})
        ambiguous = service.invoke("library.tempo_key.measure", arguments)
        assert ambiguous["tag_comparison"]["current"] == {"bpm": ["90", "92"]}
        assert ambiguous["tag_comparison"]["proposed"] == {"initial_key": "F#m"}

        service.update_settings(
            {"field_policy_bpm": "never_change", "field_policy_initial_key": "strong_evidence_only"}
        )
        kept = service.invoke("library.tempo_key.measure", arguments)
        assert kept["tag_comparison"]["proposed"] == {}

        def change_during_decode(
            path: Path, **_options: object
        ) -> tempo_signal.TempoKeyMeasurement:
            path.write_bytes(original + b"changed by the synthetic reader")
            return estimate

        monkeypatch.setattr(tempo_signal, "analyse_file", change_during_decode)
        with pytest.raises(ValueError, match="changed during measurement"):
            service.invoke("library.tempo_key.measure", arguments)
    finally:
        service.close()


@pytest.mark.allow_loopback
def test_mcp_and_cli_execute_the_same_bounded_measurement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-tempo-key-transports")
    original = seeded.source_path.read_bytes()
    estimate = tempo_signal.TempoKeyMeasurement("measured", 122.0, "C major", 45.0)
    monkeypatch.setattr(quality_analysis, "resolve_ffmpeg", lambda _path: "fixture-ffmpeg")
    monkeypatch.setattr(tempo_signal, "analyse_file", lambda _path, **_options: estimate)
    arguments = {"path": str(seeded.source_path), "compare_tags": True}
    service = AutomationService.open(seeded.app_paths)

    async def exercise() -> None:
        async with Client(create_mcp_server(service)) as mcp:
            reply = await mcp.call_tool("library_tempo_key_measure", arguments)
            assert reply.is_error is False
            report = json.loads(getattr(reply.content[0], "text", ""))
            assert report["tag_comparison"]["proposed"] == {"bpm": 122, "initial_key": "C"}

    try:
        asyncio.run(exercise())
    finally:
        service.close()

    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: seeded.app_paths))
    capsys.readouterr()
    assert (
        main(["automation", "call", "library.tempo_key.measure", "--input", json.dumps(arguments)])
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["tag_comparison"]["proposed"] == {"bpm": 122, "initial_key": "C"}
    assert seeded.source_path.read_bytes() == original
