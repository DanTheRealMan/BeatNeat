"""An album read is evidence only, including for songs kept individually."""

from pathlib import Path

import pytest
from tests.unit.automation.cover_facts_support import track
from tests.unit.automation.test_v08xk_mixed_covers import MAIN, OTHER, _key, _open, _resized


def test_read_only_with_two_sizes_and_one_kept(tmp_path: Path) -> None:
    music = tmp_path / "Music"
    paths = [music / f"{i}.mp3" for i in range(4)]
    for i, data in enumerate([MAIN, _resized(MAIN, 300), OTHER, None]):
        track(paths[i], title=f"Song {i}", cover=data)
    service = _open(tmp_path, music)
    try:
        service.record_reviewer_decision(
            paths[2], kind="cover", note="Keep.", cover={"keep_current": True}
        )
        before = [p.read_bytes() for p in paths]
        result = service.invoke("artwork.album_covers", {"key": _key()})
        assert [p.read_bytes() for p in paths] == before
        assert result["read_only"] and result["complete"]
        same, other = result["covers"]
        assert same["width"] == 600 and same["bytes"] == len(MAIN)
        assert sorted(song["width"] for song in same["songs"]) == [300, 600]
        assert other["songs"][0]["kept"] is True
        assert result["without_picture"][0]["path"] == str(paths[3])
        assert "enlarged" not in str(result)
        with pytest.raises(ValueError):
            service.album_covers(key="unknown")
    finally:
        service.close()


def test_incomplete_facts_on_all_interfaces(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import json

    from pydantic import ValidationError
    from tests.unit.automation.test_v08xaf_cover_facts_interfaces import TOKEN, _seed

    from beatneat import cli
    from beatneat.automation.api import AlbumCoversRequest, create_api_app
    from beatneat.automation.mcp_server import create_mcp_server
    from beatneat.automation.service import AutomationService
    from beatneat.config import AppPaths

    paths = AppPaths.from_base(tmp_path / "app")
    _seed(paths, tmp_path / "Music")
    service = AutomationService.open(paths)
    request = {"key": _key()}
    try:
        # Exercise the registered functions directly. Windows asyncio opens sockets
        # for its own wake-up pipe, even with an in-process test client.
        app = create_api_app(service, api_token=TOKEN)
        route = next(r for r in app.routes if getattr(r, "path", "") == "/v1/artwork/album-covers")
        result = route.endpoint(AlbumCoversRequest(**request))
        assert not result["complete"] and not result["covers"]
        assert len(result["without_picture"]) == 2
        with pytest.raises(ValidationError):
            AlbumCoversRequest.model_validate(request | {"write": True})
        tool = create_mcp_server(service)._tool_manager.get_tool("artwork_album_covers")
        assert tool is not None and tool.fn(**request) == result
    finally:
        service.close()
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    file = tmp_path / "request.json"
    file.write_text(json.dumps(request))
    assert cli.main(["automation", "call", "artwork.album_covers", "--input-file", str(file)]) == 0
    assert json.loads(capsys.readouterr().out) == result
