"""Full Auto keeps cue references intact and asks again when companion paths change."""

# ruff: noqa: F811 -- reuse the synthetic lossless conversion fixtures
from __future__ import annotations

import asyncio
import json
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from shutil import copyfile
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from sqlalchemy import select
from tests.unit.automation.test_v0742_lossless_conversion import (
    HEADERS,
    _enable_full_auto,
    _wav,
    codec,  # noqa: F401
    sandbox,  # noqa: F401
)
from tests.unit.automation.test_v08xc_content_mismatch_rename import (
    _aac_under_mp3,
    needs_ffmpeg,
)
from tests.unit.automation.test_v08xc_content_mismatch_rename import (
    _service as mismatched,
)

from beatneat.application import cue_sheets
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.models import InventoryRecordModel

_TEMPLATE = "{artist} - {title}.mp3"


def test_album_preview_only_reads_each_sheet_once_and_only_holds_affected_tracks(tmp_path):
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-cue-albums")
    paths = []
    for album in range(10):
        folder = seed.source_path.parent / f"Album {album:02}"
        folder.mkdir()
        tracks = [folder / f"Track {track:02}.mp3" for track in range(1, 11)]
        paths.extend(tracks)
        for track in tracks:
            copyfile(seed.source_path, track)
        sheet = folder / "Album.cue"
        if album == 0:
            sheet.write_text(
                "\n".join(f'FILE "{track.name}" MP3' for track in tracks), encoding="utf-16"
            )
        elif album == 1:
            sheet.write_bytes(b'FILE "Track 04.mp3" MP3\nFILE "disc/track 10.mp3" MP3')
        elif album in {2, 3}:
            sheet.write_bytes(b'FILE "One long album.wav" WAVE')
        elif album == 4:
            sheet.write_bytes(b'FILE "Incomplete')

    with closing(AutomationService.open(seed.app_paths)) as service:
        _enable_full_auto(service)
        service.update_settings({"path_update_mode": "standardized", "naming_template": _TEMPLATE})
        assert service.scan(selected_files=paths)["files_seen"] == len(paths)
        with patch.object(cue_sheets, "_read_sheet", wraps=cue_sheets._read_sheet) as read:
            preview = service.preview_full_auto(paths)["preview"]
            assert read.call_count == 5
        held = {Path(row["path"]) for row in preview["cue_sheet_holds"]}
        assert held == {*paths[:10], paths[13], paths[19], *paths[40:50]}
        assert not service.preview_full_auto(paths, path_update_mode="keep_current")["preview"].get(
            "cue_sheet_holds"
        )
        service.update_settings({"full_auto_cue_sheets": "change_anyway"})
        assert not service.preview_full_auto(paths)["preview"].get("cue_sheet_holds")


@pytest.mark.parametrize("tags", [False, True])
@pytest.mark.parametrize("late", [False, True])
def test_full_auto_rechecks_before_moving_and_only_holds_the_path(
    tmp_path, monkeypatch, tags, late
):
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-cue")
    source = seed.source_path
    original = source.read_bytes()
    sheet = source.with_name("Album.CuE")
    lyrics = source.with_suffix(".lrc")
    lyrics.write_bytes(b"synthetic lyrics")
    raw = f'FILE "{source.name}" MP3'.encode("utf-16")
    sheet.write_bytes(b'FILE "Disc.wav" WAVE' if late else raw)
    reason = "Album.CuE names this file. Moving or renaming the song would break the cue sheet."
    with closing(AutomationService.open(seed.app_paths)) as service:
        _enable_full_auto(service)
        service.update_settings({"path_update_mode": "standardized", "naming_template": _TEMPLATE})
        if tags:
            service.approve(source, seed.candidate_id, lock_album=True)
            review = replace(service._review_queue_item(source), current_artwork_count=1)
            monkeypatch.setattr(service, "_full_auto_review_selection", lambda _: (review, True))
            monkeypatch.setattr(service, "discover_artwork", lambda *_a, **_k: {})
        else:
            with service.session_factory.begin() as session:
                row = session.scalar(select(InventoryRecordModel))
                row.review_state = "not_ready"
                row.identification_state = "identified"
                row.provider_lookup_state = "completed"
            monkeypatch.setattr(service, "_review_queue_item", lambda _: None)

        def research(*_a, **_kw):
            if late:
                sheet.write_bytes(raw)
            return {"requested": 1}

        monkeypatch.setattr(service, "process_library", research)
        preview = service.preview_full_auto([source])
        if late:
            assert not preview["preview"].get("cue_sheet_holds")
            assert preview["preview"]["companion_moves"]
        else:
            assert preview["preview"]["cue_sheet_holds"] == [
                {"path": str(source), "reason": reason}
            ]
            assert not preview["preview"].get("companion_moves")
            assert not service.preview_full_auto([source], path_update_mode="keep_current")[
                "preview"
            ].get("cue_sheet_holds")
            if tags:
                item = service.plan_full_auto([source])["items"][0]
                assert item["filename"]["rename"] is False
                assert reason in item["notes"]

        events = []
        result = service.execute_full_auto(
            [source], confirmation_id=preview["confirmation_id"], event_callback=events.append
        )
        assert result["failed_count"] == 0
        (held,) = result["items"]
        assert held["requires_attention"] and held["path_change_hold"] == reason
        assert held["cue_sheet_hold"] == reason
        assert result["cue_sheet_hold_count"] == 1
        assert result["cue_sheet_hold_paths"] == [str(source)]
        assert any(row.get("cue_sheet_hold") == reason for row in events)
        assert held["applied"] is tags
        if tags:
            assert Path(held["target_path"]) == source
            assert source.read_bytes() != original
            service.undo_review_apply(held["metadata_operation_id"])
        assert source.read_bytes() == original
        assert sheet.read_bytes() == raw and lyrics.read_bytes() == b"synthetic lyrics"


@pytest.mark.allow_loopback
def test_http_mcp_and_cli_preview_the_same_cue_hold_and_companion(tmp_path, monkeypatch, capsys):
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-cue-surfaces")
    first = seed.source_path
    second = copyfile(first, first.with_name("Unlisted.mp3"))
    first.with_suffix(".cue").write_bytes(f'FILE "{first.name}" MP3'.encode())
    second.with_suffix(".lrc").write_bytes(b"Synthetic lyrics")
    arguments = {"paths": [str(first), str(second)]}
    with closing(AutomationService.open(seed.app_paths)) as service:
        _enable_full_auto(service)
        service.update_settings({"path_update_mode": "standardized", "naming_template": _TEMPLATE})
        service.scan(selected_files=[second])
        reference = service.preview_full_auto([first, second])
        assert reference["preview"]["cue_sheet_holds"][0]["path"] == str(first)
        assert reference["preview"]["companion_moves"][0]["path"] == str(second)
        with TestClient(create_api_app(service, api_token="test-token")) as client:
            response = client.post("/v1/library/full-auto/preview", json=arguments, headers=HEADERS)
            assert response.json() == reference

        async def mcp_preview():
            async with Client(create_mcp_server(service)) as client:
                return await client.call_tool("library_full_auto_preview", arguments)

        assert asyncio.run(mcp_preview()).structured_content == reference

    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: seed.app_paths))
    capsys.readouterr()
    call = ["automation", "call", "library.full_auto.preview", "--input", json.dumps(arguments)]
    assert main(call) == 0
    assert json.loads(capsys.readouterr().out) == reference


def test_batch_carries_cue_hold_and_binds_explicit_opt_out(tmp_path, monkeypatch):
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-cue-batch")
    source = seed.source_path
    sheet = source.with_name("Old.cue")
    sheet.write_bytes(b'FILE "broken')
    with closing(AutomationService.open(seed.app_paths)) as service:
        _enable_full_auto(service)
        service.update_settings({"path_update_mode": "standardized", "naming_template": _TEMPLATE})
        with service.session_factory.begin() as session:
            row = session.scalar(select(InventoryRecordModel))
            row.review_state = "not_ready"
            row.identification_state = "identified"
            row.provider_lookup_state = "completed"
        monkeypatch.setattr(service, "_review_queue_item", lambda _: None)
        monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {"requested": 1})
        preview = service.preview_full_auto_batches([source])
        assert "Old.cue" in preview["batches"][0]["cue_sheet_holds"][0]["reason"]
        held = service.execute_full_auto_batches(
            preview["batches"], confirmation_id=preview["confirmation_id"]
        )
        assert held["cue_sheet_hold_count"] == 1
        assert "Old.cue" in held["items"][0]["cue_sheet_hold"]
        before = service.preview_full_auto([source])
        service.update_settings({"full_auto_cue_sheets": "change_anyway"})
        with pytest.raises(ValueError, match="current exact batch"):
            service.execute_full_auto([source], confirmation_id=before["confirmation_id"])
        allowed = service.preview_full_auto([source])
        assert not allowed["preview"].get("cue_sheet_holds")
        result = service.execute_full_auto([source], confirmation_id=allowed["confirmation_id"])
        assert result["applied_count"] == 1
        assert not source.exists() and sheet.read_bytes() == b'FILE "broken'


def test_full_auto_replacing_conversion_preserves_cue_source(sandbox):
    seed, service = sandbox
    _enable_full_auto(service)
    source = _wav(seed, "Part.wav")
    sheet = source.with_name("album.cue")
    sheet.write_text("FILE Part.wav WAVE")
    preview = service.preview_full_auto([source])
    assert preview["preview"]["lossless_conversion"] is None
    assert "album.cue" in preview["conversion_pending"][0]["reason"]
    assert (
        service.plan_full_auto([source])["items"][0]["expected_outcome"]
        == "cue_sheet_review_required"
    )
    result = service.execute_full_auto([source], confirmation_id=preview["confirmation_id"])
    assert result["cue_sheet_hold_paths"] == [str(source)]
    assert source.exists() and not source.with_suffix(".flac").exists()
    service.update_settings({"lossless_conversion_replace_originals": False})
    permitted = service.preview_full_auto([source])
    assert permitted["preview"]["lossless_conversion"]["paths"] == [str(source)]
    assert sheet.read_text() == "FILE Part.wav WAVE"


@needs_ffmpeg
def test_codec_extension_correction_respects_cues(tmp_path, monkeypatch):
    source = _aac_under_mp3(tmp_path / "Music" / "Act" / "Song.mp3")
    service, _, _ = mismatched(tmp_path, monkeypatch)
    with closing(service):
        sheet = source.with_name("Disc.cue")
        sheet.write_text("FILE SONG.MP3 MP3")
        refused = {
            source: {
                "outcome": "write_refused",
                "requires_attention": True,
                "message": "refused",
                "write_refusal": {"reason": "not_writable_codec_mismatch"},
            }
        }
        assert service._full_auto_rename_content_mismatches(refused) is None
        assert source.exists() and not source.with_suffix(".m4a").exists()
        assert "Disc.cue" in refused[source]["message"]
