"""0.9.10: the choices of Audio leveling and of BPM and key reach their previews through the HTTP
API, MCP and an operation run."""

from __future__ import annotations

import asyncio
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, call

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from tests.unit.automation.tempo_key_songs import TempoSongs
from tests.unit.automation.test_v0910r_leveling_review import _Run

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService

pytestmark = pytest.mark.allow_loopback

_CHOICE = {"method": "tags", "mode": "both", "target_lufs": -14, "missing_only": True}
_CHOSEN = {r"D:\Music\Mara Quill\01 Song.flac": "0123456789abcdef"}
_ARGUMENTS = {"measurement_run_id": "a" * 32, **_CHOICE, "chosen": _CHOSEN}


def test_the_choice_and_the_ticks_pass_through_http_and_mcp() -> None:
    service = Mock(spec=AutomationService)
    service.invoke.return_value = {"recorded": True}
    headers = {"Authorization": "Bearer test-token"}
    with TestClient(create_api_app(service, api_token="test-token")) as http:
        route = "/v1/library/leveling/preview"
        assert http.post(route, json=_ARGUMENTS, headers=headers).status_code == 200
        wrong = {**_ARGUMENTS, "target_lufs": -17}
        assert http.post(route, json=wrong, headers=headers).status_code == 422
        assert (
            http.post(route, json={**_ARGUMENTS, "chosen": {}}, headers=headers).status_code == 422
        )

    async def exercise() -> None:
        async with Client(create_mcp_server(service)) as mcp:
            result = await mcp.call_tool(
                "library_leveling_preview",
                {"measurement_run_id": "a" * 32, **_CHOICE, "chosen": _CHOSEN},
            )
            assert result.is_error is False

    asyncio.run(exercise())
    assert service.invoke.call_args_list == [call("library.leveling.preview", _ARGUMENTS)] * 2


def test_a_preview_run_has_progress_and_ends_with_its_confirmation(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-leveling-run")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        run = _Run(service, seeded.media_directory)
        track = run.track("01 Song.flac", -12.0)
        run.finish()
        listed = service.invoke(
            "library.leveling.preview", {"measurement_run_id": run.run_id, "target_lufs": -14}
        )
        chosen = {str(track): listed["items"][0]["change"]}
        planned = service.submit_operation_run(
            "library.leveling.preview",
            {"measurement_run_id": run.run_id, "target_lufs": -14, "chosen": chosen},
        )
        assert planned["status"] == "completed", planned
        assert planned["progress"]["done"] == planned["progress"]["total"] == 1
        assert planned["result"]["ready_count"] == 1 and planned["result"]["left_out"] == {}
        assert planned["result"]["confirmation_id"]


def test_the_tags_and_what_happens_to_a_value_pass_through_http_and_mcp() -> None:
    service = Mock(spec=AutomationService)
    service.invoke.return_value = {"recorded": True}
    headers = {"Authorization": "Bearer test-token"}
    paths = [r"D:\Music\Mara Quill\01 Song.mp3"]
    plain = {"run_id": "c" * 32, "paths": paths}
    chosen = {**plain, "tags": ["bpm"], "existing": "replace"}
    with TestClient(create_api_app(service, api_token="test-token")) as http:
        route = "/v1/library/tempo-key/batch/preview"
        for arguments in (plain, chosen):
            assert http.post(route, json=arguments, headers=headers).status_code == 200
        for wrong in ({"tags": []}, {"tags": ["mood"]}, {"existing": "always"}):
            answer = http.post(route, json={**plain, **wrong}, headers=headers)
            assert answer.status_code == 422, wrong

    async def exercise() -> None:
        async with Client(create_mcp_server(service)) as mcp:
            for arguments in (plain, chosen):
                result = await mcp.call_tool("library_tempo_key_batch_preview", arguments)
                assert result.is_error is False

    asyncio.run(exercise())
    asked = [call("library.tempo_key.batch.preview", arguments) for arguments in (plain, chosen)]
    assert service.invoke.call_args_list == asked * 2


def test_a_tag_preview_run_has_progress_and_plans_the_chosen_tag(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-tempo-run")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        songs = TempoSongs(service, seeded.source_path)
        songs.song("01 Song.mp3", bpm=124.0, key="C minor", tags=("90", ""))
        songs.finish()
        planned = service.submit_operation_run(
            "library.tempo_key.batch.preview",
            {
                "run_id": songs.run_id,
                "paths": songs.paths,
                "tags": ["bpm"],
                "existing": "replace",
            },
        )
        assert planned["status"] == "completed", planned
        assert planned["progress"]["done"] == planned["progress"]["total"] == 1
        assert planned["result"]["items"][0]["proposed"] == {"bpm": 124}
        assert planned["result"]["confirmation_id"]
