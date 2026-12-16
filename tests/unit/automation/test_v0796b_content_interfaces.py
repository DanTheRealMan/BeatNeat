"""0.7.96 part B: ``library.content_classes.audit`` and ``.groupings`` through HTTP,
MCP, the generic call and the terminal; the speech hook never downloads (application/
content_speech.py). The UAT sandbox only; no network request."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application.content_speech import (
    LocalWhisperTranscriber,
    cached_model_folder,
    transcriber_for,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths

pytestmark = pytest.mark.allow_loopback

TOKEN = "content-0796b-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0796b-content")
    opened = AutomationService.open(seeded.app_paths)
    try:
        yield opened
    finally:
        opened.close()


def _mcp(server: Any, name: str, arguments: dict[str, Any]) -> Any:
    async def call() -> Any:
        async with Client(server) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(call())


def _text(result: Any) -> str:
    return "".join(getattr(item, "text", "") for item in result.content)


def test_every_interface_runs_the_audit_and_the_groupings(service: AutomationService) -> None:
    generic = service.invoke(
        "library.content_classes.audit", {"include_music": True, "signal_limit": 0}
    )
    assert generic["files_read"] >= 1
    assert set(generic["counts"]) >= {"music", "clip", "personal", "test_signal"}
    path = generic["items"][0]["path"]
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        audit = client.post(
            "/v1/library/content-classes/audit",
            json={"include_music": True, "signal_limit": 0},
            headers=HEADERS,
        )
        assert audit.status_code == 200, audit.text
        assert audit.json()["files_read"] == generic["files_read"]
        bad = client.post(
            "/v1/library/content-classes/audit", json={"classes": ["podcast"]}, headers=HEADERS
        )
        assert bad.status_code == 400
        grouped = client.post(
            "/v1/library/content-classes/groupings",
            json={
                "rows": [
                    {
                        "path": path,
                        "content_class": "sound_bite",
                        "source": None,
                        "title": "Hello?",
                    }
                ]
            },
            headers=HEADERS,
        )
        assert grouped.status_code == 200, grouped.text
        (row,) = grouped.json()["rows"]
        assert row["values"]["album"] == "Sound Bites"
        assert row["values"]["artist"] == "[unknown]"
    server = create_mcp_server(service)
    result = _mcp(server, "library_content_classes_audit", {"include_music": True})
    assert not result.is_error and "files_read" in _text(result)
    grouping = _mcp(
        server,
        "library_content_classes_groupings",
        {"rows": [{"path": path, "content_class": "clip", "source": "Seinfeld"}]},
    )
    assert not grouping.is_error and "Comedy" in _text(grouping)


def test_the_terminal_runs_the_audit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0796b-terminal")
    paths = seeded.app_paths
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "audit.json"
    request.write_text(json.dumps({"include_music": True, "signal_limit": 0}), encoding="utf-8")
    assert (
        main(
            [
                "automation",
                "call",
                "library.content_classes.audit",
                "--input-file",
                str(request),
            ]
        )
        == 0
    )
    assert "counts" in json.loads(capsys.readouterr().out)


def test_the_speech_hook_never_downloads(tmp_path: Path) -> None:
    off = transcriber_for("off", "large-v3")
    assert off.availability().available is False
    missing_package = LocalWhisperTranscriber("large-v3", cache=tmp_path, find_spec=lambda _n: None)
    availability = missing_package.availability()
    assert not availability.available and "optional speech add-on" in availability.reason
    no_model = LocalWhisperTranscriber("large-v3", cache=tmp_path, find_spec=lambda _n: object())
    assert "is not in the local cache" in no_model.availability().reason
    with pytest.raises(RuntimeError):
        no_model.transcribe(tmp_path / "clip.mp3")
    snapshot = tmp_path / "models--Systran--faster-whisper-large-v3" / "snapshots" / "abc123"
    snapshot.mkdir(parents=True)
    (snapshot / "model.bin").write_bytes(b"synthetic")
    assert cached_model_folder("large-v3", cache=tmp_path) == snapshot
    ready = LocalWhisperTranscriber("large-v3", cache=tmp_path, find_spec=lambda _n: object())
    assert ready.availability().available and ready.availability().model == str(snapshot)
    folder = tmp_path / "converted"
    folder.mkdir()
    (folder / "model.bin").write_bytes(b"synthetic")
    assert cached_model_folder(str(folder), cache=tmp_path / "elsewhere") == folder
