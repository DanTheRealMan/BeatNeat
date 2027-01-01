"""Lossless WAV/SHN -> FLAC conversion through the shared automation service (0.7.42).

The synthetic UAT sandbox supplies a scan root, a backup folder and an inventory MP3; ffmpeg is
replaced by the test double, so these tests run anywhere. They pin the operations and their
parity across the HTTP API, MCP and the CLI, the settings, the registration hook (a Library scan
of the new FLAC, stubbed here as FLAC-capable), Full Auto's conversion-first integration,
library.process' conversion_pending report, History and startup recovery.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from tests.unit.application.lossless_conversion_support import FakeCodec, write_wav

from beatneat.application import volume_reachability
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.lossless_codec import LosslessCodec
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.lossless_conversion_repository import LosslessConversionEventStore
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.lossless_conversion import (
    CONVERSION_DISABLED_REASON,
    FFMPEG_UNAVAILABLE_REASON,
)

HEADERS = {"Authorization": "Bearer test-token"}


@pytest.fixture
def codec(monkeypatch: pytest.MonkeyPatch) -> FakeCodec:
    fake = FakeCodec()

    def factory(self: AutomationService, executable: str) -> LosslessCodec:
        del self, executable
        return fake

    monkeypatch.setattr(AutomationService, "_lossless_codec", factory)
    return fake


@pytest.fixture
def sandbox(tmp_path: Path, codec: FakeCodec) -> Iterator[tuple[UatSeedResult, AutomationService]]:
    del codec
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-lossless")
    service = AutomationService.open(seeded.app_paths)
    yield seeded, service
    service.close()


def _wav(seeded: UatSeedResult, name: str, **options: Any) -> Path:
    path = seeded.media_directory / name
    write_wav(path, **options)
    return path


def test_settings_default_on_and_are_validated(sandbox: Any) -> None:
    _seeded, service = sandbox

    settings = service.get_settings()

    assert settings["lossless_conversion_enabled"] is True
    assert settings["lossless_conversion_replace_originals"] is True
    assert settings["flac_compression_level"] == 8
    assert settings["ffmpeg_executable"] == "ffmpeg"
    updated = service.invoke(
        "settings.update",
        {"changes": {"flac_compression_level": 5, "ffmpeg_executable": "C:/Tools/ffmpeg.exe"}},
    )
    assert (updated["flac_compression_level"], updated["ffmpeg_executable"]) == (
        5,
        "C:/Tools/ffmpeg.exe",
    )
    with pytest.raises(ValueError):
        service.update_settings({"flac_compression_level": 9})
    with pytest.raises(ValueError):
        service.update_settings({"ffmpeg_executable": ""})


def test_candidates_preview_execute_undo_and_history(sandbox: Any) -> None:
    seeded, service = sandbox
    source = _wav(seeded, "Live Set.wav", info={"INAM": "Opener"})
    original = source.read_bytes()

    candidates = service.invoke("library.convert_lossless.candidates", {})
    preview = service.invoke("library.convert_lossless.preview", {"paths": [str(source)]})
    result = service.invoke(
        "library.convert_lossless.execute",
        {"paths": [str(source)], "confirmation_id": preview["confirmation_id"]},
    )

    assert [item["path"] for item in candidates["items"]] == [str(source)]
    assert candidates["roots"] == [str(seeded.media_directory)]
    assert preview["items"][0]["status"] == "ready"
    assert preview["recovery_capacity"]["allowed"] is True
    item = result["items"][0]
    assert item["outcome"] == "converted" and item["original_replaced"] is True
    # The new FLAC joins the Library through a scan of that one file (0.7.41 FLAC support).
    assert item["registration"]["status"] == "registered"
    flac_record = service.get_inventory(seeded.media_directory / "Live Set.flac")
    assert flac_record["id"] == item["registration"]["inventory_record_id"]
    assert flac_record["title"] == "Opener"
    assert not source.exists() and (seeded.media_directory / "Live Set.flac").is_file()
    recovery = Path(item["original_recovery_path"])
    assert recovery.is_relative_to(seeded.backup_directory / "lossless-conversion-recovery")
    assert recovery.read_bytes() == original
    history = service.invoke("library.convert_lossless.history", {"limit": 5})
    assert history["items"][0]["undo_available"] is True
    assert service.history(limit=5)["lossless_conversions"][0]["state"] == "COMPLETED"

    undone = service.invoke("library.convert_lossless.undo", {"operation_id": item["operation_id"]})

    assert undone["outcome"] == "undone"
    assert source.read_bytes() == original
    assert not (seeded.media_directory / "Live Set.flac").exists()
    with pytest.raises(ValueError, match="confirmation_id"):
        service.invoke("library.convert_lossless.execute", {"paths": [str(source)]})


def test_the_new_flac_is_inventoried_with_its_tags_and_retired_by_undo(sandbox: Any) -> None:
    """The one registration hook: a Library scan of the converted FLAC (0.7.41 support)."""

    seeded, service = sandbox
    source = _wav(seeded, "Track.wav", info={"INAM": "Green Onions", "IART": "Roy Buchanan"})
    preview = service.preview_lossless_conversion([source])

    item = service.execute_lossless_conversion(
        [source], confirmation_id=preview["confirmation_id"]
    )["items"][0]

    target = seeded.media_directory / "Track.flac"
    record = service.get_inventory(target)
    assert item["registration"] == {
        "status": "registered",
        "message": "The FLAC was added to the Library.",
        "inventory_record_id": record["id"],
    }
    assert (record["title"], record["artist"], record["status"]) == (
        "Green Onions",
        "Roy Buchanan",
        "ok",
    )
    assert record["channels"] == 2 and record["sample_rate"] == 44_100
    service.undo_lossless_conversion(item["operation_id"])
    with service.session_factory() as session:
        retired = InventoryRepository(session).get_by_path(target)
    assert retired is not None and retired.status == "unavailable"


def test_a_format_the_library_does_not_inventory_is_reported(
    sandbox: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = sandbox
    source = _wav(seeded, "Track.wav")
    scanned: list[Any] = []
    monkeypatch.setattr("beatneat.audio.media.is_library_media_path", lambda path: False)
    monkeypatch.setattr(AutomationService, "scan", lambda self, **kwargs: scanned.append(kwargs))
    preview = service.preview_lossless_conversion([source])

    item = service.execute_lossless_conversion(
        [source], confirmation_id=preview["confirmation_id"]
    )["items"][0]

    assert item["registration"]["status"] == "not_inventoried"
    assert "not a Library format" in item["registration"]["message"]
    assert scanned == []


def test_process_lists_wav_and_shn_as_conversion_pending(
    sandbox: Any, codec: FakeCodec, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = sandbox
    wav = _wav(seeded, "a.wav")
    shn = seeded.media_directory / "b.shn"
    shn.write_bytes(b"ajkg")

    result = service.invoke("library.process", {"paths": [str(wav), str(shn)]})

    assert result["requested"] == 2 and result["conversion_pending_count"] == 2
    assert [item["status"] for item in result["conversion_pending"]] == ["conversion_pending"] * 2
    assert "Convert WAV and SHN files to FLAC" in result["conversion_pending"][0]["reason"]
    assert result["conversion_pending"][1]["target_path"] == str(seeded.media_directory / "b.flac")
    assert wav.is_file() and shn.is_file()
    codec.available = False
    missing = service.process_library([wav])
    assert missing["conversion_pending"][0]["reason"] == FFMPEG_UNAVAILABLE_REASON
    service.update_settings({"lossless_conversion_enabled": False})
    disabled = service.process_library([wav])
    assert disabled["conversion_pending"][0]["reason"] == CONVERSION_DISABLED_REASON


def _enable_full_auto(service: AutomationService) -> None:
    service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
        }
    )


def test_full_auto_converts_wav_and_shn_first(sandbox: Any) -> None:
    seeded, service = sandbox
    _enable_full_auto(service)
    source = _wav(seeded, "Encore.wav")
    events: list[dict[str, Any]] = []

    preview = service.invoke("library.full_auto.preview", {"paths": [str(source)]})
    with pytest.raises(ValueError, match="does not match"):
        service.execute_full_auto([source], confirmation_id="0" * 64)
    result = service.execute_full_auto(
        [source], confirmation_id=preview["confirmation_id"], event_callback=events.append
    )

    plan = preview["preview"]["lossless_conversion"]
    assert plan["paths"] == [str(source)]
    assert preview["preview"]["full_auto"] is None
    assert preview["lossless_conversion"]["ready_count"] == 1
    assert "first converts 1 WAV/SHN file(s)" in preview["warning"]
    assert result["lossless_conversion"]["converted_count"] == 1
    assert result["count"] == 0 and result["conversion_pending"] == []
    assert (seeded.media_directory / "Encore.flac").is_file() and not source.exists()
    assert [event["event"] for event in events] == [
        "lossless_conversion_started",
        "lossless_conversion_progress",
        "lossless_conversion_progress",
        "lossless_conversion_finished",
    ]


def test_full_auto_binds_the_conversion_and_the_library_batch_together(sandbox: Any) -> None:
    seeded, service = sandbox
    _enable_full_auto(service)
    source = _wav(seeded, "Opener.wav")

    combined = service.preview_full_auto([seeded.source_path, source])
    alone = service.preview_full_auto([seeded.source_path])

    assert combined["preview"]["full_auto_preview_id"] == alone["preview_id"]
    assert combined["preview"]["full_auto"] == alone["preview"]
    assert combined["count"] == 2
    service.update_settings({"flac_compression_level": 3})
    assert (
        service.preview_full_auto([seeded.source_path, source])["preview_id"]
        != (combined["preview_id"])
    )
    with pytest.raises(ValueError, match="Artwork choices apply to Library tracks"):
        service.preview_full_auto([source], artwork_choices={str(source): {"keep_current": True}})


def test_full_auto_leaves_wav_and_shn_alone_when_conversion_is_off(sandbox: Any) -> None:
    seeded, service = sandbox
    _enable_full_auto(service)
    service.update_settings({"lossless_conversion_enabled": False})
    source = _wav(seeded, "Kept.wav")

    preview = service.preview_full_auto([source])
    result = service.execute_full_auto([source], confirmation_id=preview["confirmation_id"])

    assert preview["preview"]["lossless_conversion"] is None
    assert preview["conversion_pending"][0]["reason"] == CONVERSION_DISABLED_REASON
    assert result["lossless_conversion"] is None
    assert [item["path"] for item in result["conversion_pending"]] == [str(source)]
    assert source.is_file() and not (seeded.media_directory / "Kept.flac").exists()


def test_startup_recovery_closes_an_interrupted_conversion(sandbox: Any) -> None:
    seeded, service = sandbox
    source = _wav(seeded, "a.wav")
    store = LosslessConversionEventStore(service.session_factory)
    staging = seeded.media_directory / f".a.{'a' * 32}.convert-stage.flac"
    store.append(
        operation_id="a" * 32,
        event_type="STARTED",
        source_path=source,
        message="started",
        details={"target_path": str(source.with_suffix(".flac")), "staging_path": str(staging)},
    )
    staging.write_bytes(b"partial")

    summary = recover_media_transactions(service.session_factory)

    assert summary.lossless_conversions_examined == 1
    assert summary.lossless_conversions_recovery_required == 0
    assert not staging.exists() and source.is_file()


def test_replacing_needs_a_backup_folder_and_capacity(sandbox: Any) -> None:
    seeded, service = sandbox
    source = _wav(seeded, "a.wav")
    service.update_settings({"recovery_limit_mode": "file_count", "recovery_max_file_count": 1})
    (seeded.backup_directory / "occupied.bin").write_bytes(b"x")
    preview = service.preview_lossless_conversion([source])

    assert preview["recovery_capacity"]["allowed"] is False
    with pytest.raises(ValueError, match="Recovery location limit reached"):
        service.execute_lossless_conversion([source], confirmation_id=preview["confirmation_id"])
    assert source.is_file()
    service.update_settings({"backup_directory": None})
    with pytest.raises(ValueError, match="choose a backup folder"):
        service.preview_lossless_conversion([source])
    service.update_settings({"lossless_conversion_replace_originals": False})
    assert service.preview_lossless_conversion([source])["recovery_capacity"] is None


@pytest.mark.allow_loopback
def test_http_mcp_and_cli_match_the_shared_service(
    sandbox: Any, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = sandbox
    sources = [_wav(seeded, f"{name}.wav", seed=index) for index, name in enumerate("abcd")]
    direct_candidates = service.lossless_conversion_candidates()
    direct_preview = service.preview_lossless_conversion([sources[0]])

    with TestClient(create_api_app(service, api_token="test-token")) as client:
        http_candidates = client.post(
            "/v1/library/convert-lossless/candidates", json={}, headers=HEADERS
        )
        http_preview = client.post(
            "/v1/library/convert-lossless/preview",
            json={"paths": [str(sources[0])]},
            headers=HEADERS,
        )
        http_execute = client.post(
            "/v1/library/convert-lossless/execute",
            json={"paths": [str(sources[0])], "confirmation_id": direct_preview["confirmation_id"]},
            headers=HEADERS,
        )
        http_missing = client.post(
            "/v1/library/convert-lossless/execute",
            json={"paths": [str(sources[1])]},
            headers=HEADERS,
        )
        operation_id = http_execute.json()["items"][0]["operation_id"]
        http_history = client.get("/v1/library/convert-lossless/history?limit=5", headers=HEADERS)
        http_undo = client.post(
            "/v1/library/convert-lossless/undo",
            json={"operation_id": operation_id},
            headers=HEADERS,
        )
    assert http_candidates.status_code == 200
    candidates = http_candidates.json()
    candidates.pop("elapsed_seconds")
    direct_candidates.pop("elapsed_seconds")
    assert candidates == direct_candidates
    assert http_preview.json() == direct_preview
    assert http_execute.json()["items"][0]["outcome"] == "converted"
    assert http_missing.status_code == 400
    assert http_history.json()["items"][0]["operation_id"] == operation_id
    assert http_undo.json()["outcome"] == "undone"

    async def call_mcp() -> list[dict[str, Any]]:
        async with Client(create_mcp_server(service)) as mcp:
            preview = await mcp.call_tool(
                "library_convert_lossless_preview", {"paths": [str(sources[1])]}
            )
            payload = dict(preview.structured_content or {})
            executed = await mcp.call_tool(
                "library_convert_lossless_execute",
                {"paths": [str(sources[1])], "confirmation_id": payload["confirmation_id"]},
            )
            history = await mcp.call_tool("library_convert_lossless_history", {"limit": 5})
            candidates = await mcp.call_tool("library_convert_lossless_candidates", {})
            undone = await mcp.call_tool(
                "library_convert_lossless_undo",
                {
                    "operation_id": dict(executed.structured_content or {})["items"][0][
                        "operation_id"
                    ]
                },
            )
            return [
                payload,
                dict(executed.structured_content or {}),
                dict(history.structured_content or {}),
                dict(candidates.structured_content or {}),
                dict(undone.structured_content or {}),
            ]

    mcp_preview, mcp_execute, mcp_history, mcp_candidates, mcp_undo = asyncio.run(call_mcp())
    assert mcp_preview == service.preview_lossless_conversion([sources[1]])
    assert mcp_execute["items"][0]["outcome"] == "converted"
    assert mcp_history["items"][0]["state"] == "COMPLETED"
    # b.wav is in recovery while its conversion stands; a, c and d are listed.
    assert len(mcp_candidates["items"]) == 3
    assert mcp_undo["outcome"] == "undone"
    direct_history = service.lossless_conversion_history(limit=5)
    service.close()

    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: seeded.app_paths))
    assert (
        main(
            [
                "automation",
                "call",
                "library.convert_lossless.history",
                "--input",
                '{"limit":5}',
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out) == direct_history
    assert (
        main(
            [
                "automation",
                "call",
                "library.convert_lossless.preview",
                "--input",
                json.dumps({"paths": [str(sources[2])]}),
            ]
        )
        == 0
    )
    cli_preview = json.loads(capsys.readouterr().out)
    assert cli_preview["items"][0]["status"] == "ready"
    assert (
        main(
            [
                "automation",
                "call",
                "library.convert_lossless.execute",
                "--input",
                json.dumps(
                    {"paths": [str(sources[2])], "confirmation_id": cli_preview["confirmation_id"]}
                ),
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["converted_count"] == 1

    reopened = AutomationService.open(seeded.app_paths)
    try:
        capabilities = {item["name"]: item for item in reopened.capabilities()["operations"]}
    finally:
        reopened.close()
    assert capabilities["library.convert_lossless.execute"]["mutates_media"] is True
    assert capabilities["library.convert_lossless.execute"]["confirmation"] == "preview_id"
    assert capabilities["library.convert_lossless.undo"]["confirmation"] == "operation_id"
    for read_only in ("candidates", "preview", "history"):
        capability = capabilities[f"library.convert_lossless.{read_only}"]
        assert capability["mutates_media"] is False and capability["mutates_database"] is False


def test_wav_preset_reviews_playlist_and_undo_restores_exact_bytes(sandbox: Any) -> None:
    seeded, service = sandbox
    source = _wav(seeded, "Track.wav")
    original = source.read_bytes()
    playlist = seeded.media_directory / "Order.m3u8"
    before = b"\xef\xbb\xbf#EXTM3U\r\n./Track.wav\r\n"
    playlist.write_bytes(before)
    preview = service.preview_lossless_conversion([source])
    assert preview["playlist_edits"][0]["entries"] == [
        {"line": 2, "before": "./Track.wav", "after": "./Track.flac"}
    ]
    assert playlist.read_bytes() == before
    playlist.write_bytes(before + b"# edited")
    with pytest.raises(ValueError, match="changed since the preview"):
        service.execute_lossless_conversion([source], confirmation_id=preview["confirmation_id"])
    assert source.read_bytes() == original
    assert not source.with_suffix(".flac").exists()
    playlist.write_bytes(before)
    preview = service.preview_lossless_conversion([source])
    result = service.execute_lossless_conversion(
        [source], confirmation_id=preview["confirmation_id"]
    )
    (item,) = result["items"]
    assert item["original_replaced"] is True, item
    assert not source.exists()
    assert playlist.read_bytes() == before.replace(b".wav", b".flac")
    service.undo_lossless_conversion(item["operation_id"])
    assert source.read_bytes() == original
    assert not source.with_suffix(".flac").exists()
    assert playlist.read_bytes() == before


def test_full_auto_holds_only_wav_conversions_that_need_local_playlist_review(sandbox: Any) -> None:
    seeded, service = sandbox
    _enable_full_auto(service)
    held = _wav(seeded, "Referenced.wav")
    allowed = _wav(seeded, "Unreferenced.wav")
    playlist = seeded.media_directory / "Order.m3u8"
    playlist.write_bytes(b"Referenced.wav\n")
    preview = service.preview_full_auto([held, allowed])
    assert preview["preview"]["lossless_conversion"]["paths"] == [str(allowed)]
    assert [item["path"] for item in preview["conversion_pending"]] == [str(held)]
    assert "local playlist" in preview["conversion_pending"][0]["reason"]

    result = service.execute_full_auto([held, allowed], confirmation_id=preview["confirmation_id"])
    assert result["lossless_conversion"]["converted_count"] == 1
    assert held.is_file() and not held.with_suffix(".flac").exists()
    assert allowed.with_suffix(".flac").is_file() and not allowed.exists()
    assert playlist.read_bytes() == b"Referenced.wav\n"


@pytest.mark.parametrize("direction", ["forward", "undo"])
def test_wav_preset_replays_a_durable_playlist_cutpoint(
    sandbox: Any,
    monkeypatch: pytest.MonkeyPatch,
    direction: str,
) -> None:
    from beatneat.application import lossless_conversion

    class PowerLoss(BaseException):
        pass

    seeded, service = sandbox
    source = _wav(seeded, "Track.wav")
    audio = source.read_bytes()
    target = source.with_suffix(".flac")
    playlist = seeded.media_directory / "Order.m3u"
    before = b"#EXTM3U\nTrack.wav\n"
    playlist.write_bytes(before)
    preview = service.preview_lossless_conversion([source])
    forward = None
    if direction == "undo":
        forward = service.execute_lossless_conversion(
            [source], confirmation_id=preview["confirmation_id"]
        )["items"][0]
        assert forward["original_replaced"]
    with monkeypatch.context() as stopped:

        def interrupt(_factory, swaps, _operation_id, *, backups, commit):
            assert swaps and commit
            raise PowerLoss()

        stopped.setattr(lossless_conversion, "settle_or_keep", interrupt)
        with pytest.raises(PowerLoss):
            if forward is None:
                service.execute_lossless_conversion(
                    [source], confirmation_id=preview["confirmation_id"]
                )
            else:
                service.undo_lossless_conversion(forward["operation_id"])
    with monkeypatch.context() as away:  # 0.8.67: a start without the drive judges nothing
        away.setattr(volume_reachability, "volume_answers", lambda *_a, **_kw: False)
        summary = recover_media_transactions(service.session_factory)
    assert summary.lossless_conversions_recovery_required == 1
    summary = recover_media_transactions(service.session_factory)
    assert summary.lossless_conversions_examined == 1
    assert summary.lossless_conversions_recovery_required == 0
    if direction == "forward":
        assert not source.exists() and target.is_file()
        assert playlist.read_bytes() == before.replace(b".wav", b".flac")
        operation = service.lossless_conversion_history()["items"][0]
        service.undo_lossless_conversion(operation["operation_id"])
    assert source.read_bytes() == audio and not target.exists()
    assert playlist.read_bytes() == before
