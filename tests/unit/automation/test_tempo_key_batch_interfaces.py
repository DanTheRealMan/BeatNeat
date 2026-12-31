"""Tempo and key batches use the same counted run through every automation surface."""

import asyncio
import json
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from threading import Event

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from tests.unit.application.lossless_conversion_support import write_wav

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.audio.tempo_signal import TempoKeyMeasurement
from beatneat.automation import tempo_key_batch
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths

_MEASURE = "library.tempo_key.batch.measure"


@pytest.mark.parametrize("stop", [False, True], ids=["pause", "stop"])
@pytest.mark.usefixtures("temporary_worker_limit")
def test_batch_control_keeps_completed_tracks(tmp_path, monkeypatch, stop: bool) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-batch-controls")
    first = seeded.source_path.with_name("01-before.mp3")
    first.write_bytes(seeded.source_path.read_bytes())
    second = seeded.source_path.with_name("02-paused.mp3")
    second.write_bytes(first.read_bytes())
    entered, resume = Event(), Event()
    calls: list[Path] = []

    def analyse(path, *, ffmpeg, is_cancelled, duration_seconds, runner):
        calls.append(path)
        if calls == [first, second]:
            entered.set()
            assert resume.wait(10)
            assert is_cancelled()
            return TempoKeyMeasurement("cancelled")
        return TempoKeyMeasurement(
            "measured", 123.0, "C major", 45.0, (sha256(b"fixture PCM").hexdigest(),)
        )

    monkeypatch.setattr(tempo_key_batch, "resolve_ffmpeg", lambda _value: "fixture-ffmpeg")
    monkeypatch.setattr(tempo_key_batch, "analyse_file", analyse)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.scan(roots=[first.parent])
        service.update_settings({"worker_processes": 1})
        service.operation_runs.background = True
        run = service.invoke(_MEASURE, {"scope": {"paths": [str(first), str(second)]}})
        run_id = run["run_id"]
        try:
            assert entered.wait(10)
            stop_run = service.stop_operation_run if stop else service.pause_operation_run
            stop_run(run_id)
        finally:
            resume.set()
        paused = service.get_operation_run(run_id, wait_seconds=10)
        assert paused["status"] == "paused", paused
        assert paused["result"]["completed_count"] == 1
        assert paused["progress"]["percent"] == 50.0
        with pytest.raises(ValueError, match="original tempo and key scope"):
            service.resume_operation_run(run_id, arguments={"scope": {"library": True}})
        service.resume_operation_run(run_id)
        completed = service.get_operation_run(run_id, wait_seconds=10)
        assert completed["status"] == "completed"
        assert completed["progress"]["percent"] == 100.0
        assert completed["result"]["suggestion_count"] == 2
        assert calls == [first, second, second]
        assert first.read_bytes() == second.read_bytes() == seeded.source_path.read_bytes()


@pytest.mark.allow_loopback
@pytest.mark.usefixtures("temporary_worker_limit")
def test_batch_estimates_cross_http_mcp_and_cli(tmp_path, monkeypatch, capsys) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-batch-transports")
    monkeypatch.setattr(tempo_key_batch, "resolve_ffmpeg", lambda _value: "fixture-ffmpeg")
    monkeypatch.setattr(
        tempo_key_batch,
        "analyse_file",
        lambda _path, **_options: TempoKeyMeasurement(
            "measured", 123.0, "C major", 45.0, (sha256(b"fixture PCM").hexdigest(),)
        ),
    )
    request = {"scope": {"paths": [str(seeded.source_path)]}}
    auth = {"Authorization": "Bearer fixture-tempo-batch-access"}

    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings({"worker_processes": 1})
        with TestClient(create_api_app(service, api_token="fixture-tempo-batch-access")) as client:
            url = "/v1/library/tempo-key/batch/"
            plan = client.post(url + "plan", json=request, headers=auth)
            assert plan.status_code == 200, plan.text
            assert plan.json() == {
                "total": 1,
                "potential_count": 1,
                "out_of_reach_count": 0,
                "gone_count": 0,
            }
            measured = client.post(url + "measure", json=request, headers=auth)
            assert measured.status_code == 200, measured.text
            run = measured.json()
            assert run["status"] == "completed", run
            page = {"run_id": run["run_id"], "suggestions_only": True}
            response = client.post(url + "results", json=page, headers=auth)
            assert response.status_code == 200, response.text
            expected = response.json()
            selected = {"run_id": run["run_id"], "paths": [str(seeded.source_path)]}
            before = seeded.source_path.read_bytes()
            preview = client.post(url + "preview", json=selected, headers=auth)
            assert preview.status_code == 200, preview.text
            assert preview.json()["ready_count"] == 1
            confirmation = preview.json()["confirmation_id"]
            assert seeded.source_path.read_bytes() == before

        async def read_mcp() -> None:
            async with Client(create_mcp_server(service)) as mcp:
                reply = await mcp.call_tool("library_tempo_key_batch_results", page)
                assert reply.is_error is False
                assert json.loads(getattr(reply.content[0], "text", "")) == expected
                apply = await mcp.call_tool(
                    "library_tempo_key_batch_execute", {"confirmation_id": confirmation}
                )
                assert apply.is_error is False
                applied = json.loads(getattr(apply.content[0], "text", ""))
                assert applied["status"] == "completed"
                assert applied["result"]["written_count"] == 1

        asyncio.run(read_mcp())
        assert seeded.source_path.read_bytes() != before

    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: seeded.app_paths))
    capsys.readouterr()
    assert (
        main(["automation", "call", "library.tempo_key.batch.results", "--input", json.dumps(page)])
        == 0
    )
    assert json.loads(capsys.readouterr().out) == expected
    assert (
        main(
            [
                "automation",
                "call",
                "library.tempo_key.batch.preview",
                "--input",
                json.dumps(selected),
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["ready_count"] == 0
    assert expected["total"] == 1
    assert expected["items"][0]["tag_comparison"]["proposed"] == {"bpm": 123, "initial_key": "C"}


def test_safe_mode_blocks_persisted_batch_submission(tmp_path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-batch-safe-mode")
    request = {"scope": {"paths": [str(seeded.source_path)]}}
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.derived_writes_gate = lambda: False
        assert service.invoke("library.tempo_key.batch.plan", request)["potential_count"] == 1
        with pytest.raises(ValueError, match="inventory writer"):
            service.invoke(_MEASURE, request)
        assert service.list_operation_runs(operation=_MEASURE)["runs"] == []


@pytest.mark.usefixtures("temporary_worker_limit")
def test_parallel_measurements_keep_serial_order_and_exact_evidence(tmp_path) -> None:
    codec = FfmpegCodec()
    if not codec.availability().available:
        pytest.skip("Synthetic decode needs FFmpeg and FFprobe.")
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-batch-workers")
    waveform = tmp_path / "fixture.wav"
    write_wav(waveform, sample_count=88_200)
    first = seeded.source_path.with_name("01-first.flac")
    codec.encode_flac(waveform, first, sample_bits=16, compression_level=5, comments={})
    second = seeded.source_path.with_name("02-second.flac")
    second.write_bytes(first.read_bytes())
    request = {"scope": {"paths": [str(second), str(first)]}}
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.scan(roots=[first.parent])
        pages = []
        for workers in (1, 2):
            service.update_settings({"worker_processes": workers, "nas_read_lanes": 2})
            run = service.invoke(_MEASURE, request)
            assert run["status"] == "completed", run
            assert run["result"]["completed_count"] == 2
            page = service.invoke("library.tempo_key.batch.results", {"run_id": run["run_id"]})
            assert [item["path"] for item in page["items"]] == [str(first), str(second)]
            assert all(item["analysed_seconds"] > 0 for item in page["items"]), page
            assert all(item["tag_comparison"]["measurement_revision"] for item in page["items"])
            pages.append(page["items"])
        assert pages[0] == pages[1]
