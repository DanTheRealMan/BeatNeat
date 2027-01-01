"""0.7.47: library.play and plex.track.links through the API, MCP, CLI and generic call."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from mcp import Client

import beatneat.audio.playback as playback_module
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import _wait_for_cli_playback, main
from beatneat.config import AppPaths

pytestmark = pytest.mark.allow_loopback

_METHODS = (
    "play_library_track",
    "stop_playback",
    "pause_playback",
    "resume_playback",
    "playback_status",
    "plex_track_links",
)
TRACK = r"M:\Music\Main Library\Toto - Africa.mp3"


def _mock_service() -> Mock:
    service = Mock(spec=AutomationService)
    for name in _METHODS:
        getattr(service, name).return_value = {"method": name}
    return service


def test_api_routes_delegate_to_the_shared_facade() -> None:
    service = _mock_service()
    app = create_api_app(service, api_token="test-token")
    headers = {"Authorization": "Bearer test-token"}
    with TestClient(app) as client:
        assert client.post("/v1/library/play", json={"path": TRACK}).status_code == 401
        assert client.get("/v1/library/play/status").status_code == 401
        play = client.post(
            "/v1/library/play",
            json={"path": TRACK, "preview_seconds": 30, "player": "builtin"},
            headers=headers,
        )
        by_key = client.post(
            "/v1/library/play", json={"rating_key": "275862", "start_seconds": 60}, headers=headers
        )
        for route in ("/v1/library/play/stop", "/v1/library/play/pause", "/v1/library/play/resume"):
            assert client.post(route, headers=headers).status_code == 200, route
        status = client.get("/v1/library/play/status", headers=headers)
        links = client.post(
            "/v1/plex/track-links",
            json={"paths": [TRACK], "rating_keys": ["275862"]},
            headers=headers,
        )
        too_long = client.post(
            "/v1/library/play", json={"path": TRACK, "preview_seconds": 601}, headers=headers
        )
        bad_player = client.post(
            "/v1/library/play", json={"path": TRACK, "player": "vlc"}, headers=headers
        )
        extra = client.post("/v1/library/play", json={"path": TRACK, "token": "x"}, headers=headers)
        service.play_library_track.side_effect = ValueError("outside the saved library roots")
        refused = client.post("/v1/library/play", json={"path": "C:\\x.mp3"}, headers=headers)
        service.pause_playback.side_effect = ValueError("Nothing to pause: the player is idle.")
        conflict = client.post("/v1/library/play/pause", headers=headers)
        service.plex_track_links.side_effect = ValueError("Give 1-500 library paths")
        empty = client.post("/v1/plex/track-links", json={}, headers=headers)
        schema = client.get("/openapi.json").json()
    assert play.status_code == by_key.status_code == status.status_code == links.status_code == 200
    assert (too_long.status_code, bad_player.status_code, extra.status_code) == (422, 422, 422)
    assert refused.status_code == 400 and "outside" in refused.json()["detail"]
    assert conflict.status_code == 409 and empty.status_code == 400
    assert {"/v1/library/play", "/v1/library/play/status", "/v1/plex/track-links"} <= set(
        schema["paths"]
    )
    first, second, _third = service.play_library_track.call_args_list
    assert first.kwargs == {
        "path": TRACK,
        "rating_key": None,
        "start_seconds": None,
        "preview_seconds": 30.0,
        "player": "builtin",
    }
    assert second.kwargs["rating_key"] == "275862" and second.kwargs["start_seconds"] == 60.0
    service.plex_track_links.assert_any_call(paths=[TRACK], rating_keys=["275862"])
    service.playback_status.assert_called_once_with()


def test_mcp_tools_delegate_with_honest_annotations() -> None:
    service = _mock_service()
    server = create_mcp_server(service)

    async def exercise() -> None:
        async with Client(server) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            assert tools["library_play_status"].annotations.read_only_hint is True
            assert tools["plex_track_links"].annotations.read_only_hint is True
            for name in ("library_play", "library_play_stop", "library_play_pause"):
                annotations = tools[name].annotations
                assert annotations.read_only_hint is False, name
                assert annotations.destructive_hint is False, name
            assert "rating_key" in tools["library_play"].input_schema["properties"]
            calls = {
                "library_play": {"path": TRACK, "preview_seconds": 30},
                "library_play_stop": {},
                "library_play_pause": {},
                "library_play_resume": {},
                "library_play_status": {},
                "plex_track_links": {"rating_keys": ["275862"]},
            }
            for name, arguments in calls.items():
                result = await client.call_tool(name, arguments)
                assert result.is_error is False, name

    asyncio.run(exercise())
    service.play_library_track.assert_called_once_with(
        path=TRACK, rating_key=None, start_seconds=None, preview_seconds=30.0, player=None
    )
    service.plex_track_links.assert_called_once_with(paths=None, rating_keys=["275862"])
    service.stop_playback.assert_called_once_with()
    service.resume_playback.assert_called_once_with()


@pytest.fixture
def cli_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(
        AppPaths, "from_platform", classmethod(lambda cls: AppPaths.from_base(tmp_path / "app"))
    )
    monkeypatch.setattr(playback_module, "_SHARED", None)
    return tmp_path


def test_cli_generic_calls_and_the_capability_catalog(
    cli_paths: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    outside = cli_paths / "Elsewhere" / "x.mp3"
    outside.parent.mkdir()
    outside.write_bytes(b"audio")

    assert main(["automation", "call", "library.play.status", "--input", "{}"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["state"] == "idle" and status["default_player"] == "builtin"
    # The CLI closes the process's engine before it exits.
    assert playback_module._SHARED is not None and playback_module._SHARED.closed

    arguments = json.dumps({"path": str(outside), "preview_seconds": 30})
    assert main(["automation", "call", "library.play", "--input", arguments]) == 2
    assert "outside the saved library roots" in capsys.readouterr().err

    assert main(["automation", "call", "library.play", "--input", '{"volume": 3}']) == 2
    assert 'There is no argument "volume"' in capsys.readouterr().err

    assert main(["automation", "call", "library.play.pause", "--input", "{}"]) == 2
    assert "Nothing to pause" in capsys.readouterr().err

    links = json.dumps({"rating_keys": ["1"]})
    assert main(["automation", "call", "plex.track.links", "--input", links]) == 2
    assert "Enable Plex integration" in capsys.readouterr().err

    assert main(["automation", "call", "system.capabilities", "--input", "{}"]) == 0
    operations = {item["name"]: item for item in json.loads(capsys.readouterr().out)["operations"]}
    for name in (
        "library.play",
        "library.play.stop",
        "library.play.pause",
        "library.play.resume",
        "library.play.status",
        "plex.track.links",
    ):
        assert operations[name]["mutates_media"] is False, name
        assert operations[name]["mutates_database"] is False, name
        assert operations[name]["confirmation"] == "none", name
    assert operations["library.play"]["uses_network"] is True
    assert operations["plex.track.links"]["uses_network"] is True
    assert operations["plex.track.links"]["group"] == "plex"
    assert operations["library.play.status"]["uses_network"] is False


def test_generic_invoke_matches_the_typed_call(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    calls: list[dict[str, Any]] = []
    try:
        service.play_library_track = lambda **kwargs: calls.append(kwargs) or {}  # type: ignore[method-assign]
        service.plex_track_links = lambda **kwargs: calls.append(kwargs) or {}  # type: ignore[method-assign]
        service.invoke("library.play", {"rating_key": 275862, "preview_seconds": 30})
        service.invoke("plex.track.links", {"paths": [TRACK], "rating_keys": [7, "8"]})
        with pytest.raises(ValueError, match='"start_seconds" must be a number'):
            service.invoke("library.play", {"path": TRACK, "start_seconds": "10"})
        with pytest.raises(ValueError, match='"paths" must be a list'):
            service.invoke("plex.track.links", {"paths": TRACK})
    finally:
        service.close()
    assert calls == [
        {
            "path": None,
            "rating_key": "275862",
            "start_seconds": None,
            "preview_seconds": 30.0,
            "player": None,
        },
        {"paths": [TRACK], "rating_keys": ["7", "8"]},
    ]


def test_cli_builtin_playback_waits_for_the_track_and_ctrl_c_stops_it() -> None:
    states = iter(["playing", "playing", "finished"])
    service = Mock()
    service.wait_for_playback.side_effect = lambda _timeout: {"state": next(states)}
    _wait_for_cli_playback(service, {"state": "playing", "path": TRACK})
    assert service.wait_for_playback.call_count == 3
    service.stop_playback.assert_not_called()

    interrupted = Mock()
    interrupted.wait_for_playback.side_effect = KeyboardInterrupt
    _wait_for_cli_playback(interrupted, {"state": "loading", "path": TRACK})
    interrupted.stop_playback.assert_called_once_with()

    finished = Mock()
    _wait_for_cli_playback(finished, {"state": "error", "path": TRACK})
    finished.wait_for_playback.assert_not_called()
