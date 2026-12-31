"""0.9.10: the older FLAC operation (``audio.rebuild_flac``) keeps the rule of Repair files.

A FLAC that has to be encoded again and does not match its own checksum loses what no longer
decodes, and its new checksum hides that. The older operation called such a file ready and repaired
it on the confirmation alone. Now it waits for the person's choice, on every way in.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from tests.unit.audio import duration_header_fixtures as fx
from tests.unit.automation.test_repair_files import _cut_flac, _other_checksum
from tests.unit.automation.test_repair_files import opened as opened
from tests.unit.automation.test_v08xd_audio_repairs import _service

from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths

pytestmark = pytest.mark.skipif(not fx.has_ffmpeg(), reason="ffmpeg is not installed")

PREVIEW, EXECUTE = "audio.rebuild_flac.preview", "audio.rebuild_flac.execute"
UNDO = "audio.lossless_repairs.undo"


def test_a_cut_flac_waits_for_the_choice_and_is_refused_without_it(
    tmp_path: Path, opened: Callable[..., AutomationService]
) -> None:
    music = tmp_path / "Music"
    cut, fine = _cut_flac(music / "cut.flac"), fx.stray_padding_flac(music / "padding.flac")
    originals = {path: path.read_bytes() for path in (cut, fine)}
    service = opened()
    both: dict[str, Any] = {"paths": [str(cut), str(fine)]}
    accepted = {**both, "accept_possible_loss": [str(cut)]}

    asked = service.invoke(PREVIEW, both)
    waiting, ready = asked["items"]
    assert (waiting["status"], waiting["reason"]) == ("needs_choice", "may_lose_audio")
    assert waiting["plan"]["dropped_seconds"] > 0  # what the person has to know
    assert f"({waiting['plan']['dropped_seconds']} s)" in waiting["plan"]["message"]
    assert ready["status"] == "ready" and asked["ready_count"] == 1

    alone = service.invoke(PREVIEW, {"paths": [str(cut)]})
    assert (alone["executable"], alone["confirmation_id"]) == (False, None)

    chosen = service.invoke(PREVIEW, accepted)
    assert chosen["ready_count"] == 2
    assert chosen["confirmation_id"] != asked["confirmation_id"]
    # The confirmation of the choice is worth nothing without the choice itself.
    with pytest.raises(ValueError, match="confirmation does not match"):
        service.invoke(EXECUTE, {**both, "confirmation_id": chosen["confirmation_id"]})
    with pytest.raises(ValueError, match="confirmation does not match"):
        service.invoke(EXECUTE, {**accepted, "confirmation_id": asked["confirmation_id"]})
    assert {path: path.read_bytes() for path in originals} == originals

    result = service.invoke(EXECUTE, {**accepted, "confirmation_id": chosen["confirmation_id"]})
    assert [item["state"] for item in result["results"]] == ["REPAIRED", "REPAIRED"]
    service.invoke(UNDO, {"run_id": result["run_id"]})
    assert {path: path.read_bytes() for path in originals} == originals


@pytest.mark.parametrize("checksum", [b"\x5a" * 16, bytes(16)], ids=["another one", "none"])
def test_a_flac_without_a_matching_checksum_waits_too(
    tmp_path: Path, opened: Callable[..., AutomationService], checksum: bytes
) -> None:
    """Every sample decodes, so nothing seems lost, but nothing proves that they are right."""

    music = tmp_path / "Music"
    odd = _other_checksum(music / "odd.flac", checksum)
    proven = _other_checksum(music / "proven.flac", None)
    items = opened().invoke(PREVIEW, {"paths": [str(odd), str(proven)]})["items"]
    assert [item["status"] for item in items] == ["needs_choice", "ready"]
    assert items[0]["plan"]["dropped_samples"] == 0
    assert "may already be damaged" in items[0]["plan"]["message"]


def test_a_choice_names_one_of_the_songs_once_and_one_that_needs_it(
    tmp_path: Path, opened: Callable[..., AutomationService]
) -> None:
    music = tmp_path / "Music"
    cut, fine = _cut_flac(music / "cut.flac"), fx.stray_padding_flac(music / "padding.flac")
    service = opened()
    for chosen in ([fine], [cut, cut], [music / "unknown.flac"]):
        more = {"accept_possible_loss": [str(path) for path in chosen]}
        with pytest.raises(ValueError, match="possible audio loss"):
            service.invoke(PREVIEW, {"paths": [str(cut), str(fine)], **more})


@pytest.mark.allow_loopback
def test_the_choice_crosses_http_mcp_and_the_command_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cut = _cut_flac(tmp_path / "Music" / "cut.flac")
    original = cut.read_bytes()
    plain: dict[str, Any] = {"paths": [str(cut)]}
    args = {**plain, "accept_possible_loss": [str(cut)]}
    headers = {"Authorization": "Bearer fixture-rebuild-flac"}
    url = "/v1/audio/rebuild-flac/"
    with closing(_service(tmp_path)) as service:
        with TestClient(create_api_app(service, api_token="fixture-rebuild-flac")) as client:
            asked = client.post(url + "preview", json=plain, headers=headers).json()
            assert asked["items"][0]["status"] == "needs_choice" and not asked["executable"]
            preview = client.post(url + "preview", json=args, headers=headers).json()
            confirmed = {"confirmation_id": preview["confirmation_id"]}
            refused = client.post(url + "execute", json={**plain, **confirmed}, headers=headers)
            assert refused.status_code == 400 and cut.read_bytes() == original
            done = client.post(url + "execute", json={**args, **confirmed}, headers=headers)
            assert done.status_code == 200, done.text
        service.invoke(UNDO, {"run_id": done.json()["run_id"]})

        async def typed() -> str:
            async with Client(create_mcp_server(service)) as client:

                async def call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
                    answer = await client.call_tool(f"audio_rebuild_flac_{name}", arguments)
                    assert answer.is_error is False, answer
                    return dict(answer.structured_content or {})

                assert (await call("preview", plain))["items"][0]["status"] == "needs_choice"
                preview = await call("preview", args)
                confirmed = {**args, "confirmation_id": preview["confirmation_id"]}
                return str((await call("execute", confirmed))["run_id"])

        service.invoke(UNDO, {"run_id": asyncio.run(typed())})
    assert cut.read_bytes() == original
    app = AppPaths.from_base(tmp_path / "app")
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: app))
    capsys.readouterr()
    for arguments, count in ((plain, 0), (args, 1)):
        assert main(["automation", "call", PREVIEW, "--input", json.dumps(arguments)]) == 0
        assert json.loads(capsys.readouterr().out)["ready_count"] == count
