from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from beatneat.application.filename_rename import FilenameRenameError
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.media_server_operations import (
    MediaServerOperations,
    after_duplicates_write,
    after_media_write,
)
from beatneat.automation.service import AutomationService

FIRST = "1" * 32
SECOND = "2" * 32
UNFINISHED = "3" * 32
CHANGE = (r"M:\Music\Song.mp3", "modified")


class FakeRefresh:
    def __init__(self, *, enabled: bool = True) -> None:
        self.enabled = enabled
        self.batches: list[tuple[tuple[str, str], ...]] = []

    def any_integration_enabled(self) -> bool:
        return self.enabled

    def preview_changes(self, changes: list[tuple[str, str]]):
        from beatneat.application.media_server_refresh import MediaServerPreview

        return MediaServerPreview({}, {})

    def refresh_changes(self, changes: list[tuple[str, str]]) -> dict[str, dict[str, object]]:
        self.batches.append(tuple(changes))
        return {"emby": {"status": "accepted", "requested": len(changes)}}

    def check_lidarr(self, paths: list[str]) -> dict[str, object]:
        return {"status": "disabled"}

    def navidrome_client(self, _connection: Any) -> Any:
        raise AssertionError("Navidrome is disabled in this test.")


class Writes:
    def __init__(self, refresh: FakeRefresh) -> None:
        self.read: list[str] = []

        def receipt(operation_id: str) -> tuple[tuple[str, str], ...]:
            self.read.append(operation_id)
            return (CHANGE,) if operation_id in {FIRST, SECOND} else ()

        self.media_server_operations = MediaServerOperations(refresh, receipt)

    @after_media_write
    def one(self) -> dict[str, Any]:
        return {"operation_id": FIRST}

    @after_media_write
    def batch(self, *, refuse_tail: bool = False) -> dict[str, Any]:
        result = self.one()
        if refuse_tail:
            raise RuntimeError("Original write failure")
        return {"items": [result, {"operation_ids": [FIRST, SECOND, UNFINISHED]}]}

    @after_media_write
    def full_auto(self) -> dict[str, Any]:
        return {"items": [{"metadata_operation_id": FIRST, "artwork_operation_ids": [SECOND]}]}


class Program:
    """JRiver or Kodi: records whether each write's follow-up may be sent at once."""

    def __init__(self) -> None:
        self.sent_at_once: list[bool] = []

    def enabled(self) -> bool:
        return True

    def follow_receipts(self, _receipts: object, *, automatic: bool) -> dict[str, Any]:
        self.sent_at_once.append(automatic)
        return {"status": "waiting"}


class DuplicatesWrites:
    def __init__(self, refresh: FakeRefresh, program: Program) -> None:
        self.media_server_operations = MediaServerOperations(
            refresh,
            lambda operation_id: (CHANGE,) if operation_id == FIRST else (),
            jriver=program,  # type: ignore[arg-type]
            kodi=program,  # type: ignore[arg-type]
        )

    @after_duplicates_write
    def remove(self) -> dict[str, Any]:
        return {"operation_id": FIRST}

    @after_media_write
    def rename(self) -> dict[str, Any]:
        return {"operation_id": FIRST}

    @after_media_write
    def batch_with_a_removal(self) -> dict[str, Any]:
        return {"items": [self.rename(), self.remove()]}


@pytest.mark.parametrize(
    ("write", "sent_at_once"),
    [
        ("rename", [True, True]),
        ("remove", [False, False]),
        ("batch_with_a_removal", [False, False]),
    ],
)
def test_a_duplicates_removal_only_queues_jriver_and_kodi(
    write: str, sent_at_once: list[bool]
) -> None:
    """0.8.64 (T1018): Duplicates never waits for JRiver or Kodi, even nested in another write;
    the other servers' refresh still goes."""

    refresh, program = FakeRefresh(), Program()
    getattr(DuplicatesWrites(refresh, program), write)()
    assert program.sent_at_once == sent_at_once
    assert refresh.batches == [(CHANGE,)]


def test_nested_writes_batch_confirmed_events_once() -> None:
    refresh = FakeRefresh()
    service = Writes(refresh)
    result = service.batch()
    assert service.read == [FIRST, SECOND, UNFINISHED]
    assert refresh.batches == [(CHANGE,)]
    assert result["media_server_refresh"]["status"] == "reported"
    assert result["media_server_refresh"]["receipt_count"] == 2
    assert "media_server_refresh" not in result["items"][0]


def test_accepted_inner_write_gets_refresh_even_when_later_step_fails() -> None:
    refresh = FakeRefresh()
    service = Writes(refresh)
    with pytest.raises(RuntimeError, match="Original write failure"):
        service.batch(refuse_tail=True)
    assert refresh.batches == [(CHANGE,)]


def test_disabled_integrations_preserve_write_shape_and_avoid_receipt_reads() -> None:
    refresh = FakeRefresh(enabled=False)
    service = Writes(refresh)
    assert service.one() == {"operation_id": FIRST}
    assert service.read == []
    assert refresh.batches == []


def test_full_auto_includes_named_metadata_and_artwork_receipts() -> None:
    refresh = FakeRefresh()
    service = Writes(refresh)
    result = service.full_auto()
    assert set(service.read) == {FIRST, SECOND}
    assert refresh.batches == [(CHANGE,)]
    assert result["media_server_refresh"]["receipt_count"] == 2


def test_manual_refresh_checks_scope_before_contacting_servers() -> None:
    refresh = FakeRefresh()
    service = Writes(refresh)
    with pytest.raises(ValueError):
        service.media_server_operations.refresh_receipts(["not-a-receipt"])
    assert service.read == []
    assert service.media_server_operations.refresh_receipts([UNFINISHED])["status"] == "no_changes"
    assert refresh.batches == []


def test_refresh_preview_lists_verified_receipts_without_contacting_servers() -> None:
    refresh = FakeRefresh()
    service = Writes(refresh)
    result = service.media_server_operations.preview_receipts([FIRST, UNFINISHED, SECOND, FIRST])
    assert result["status"] == "ready"
    assert result["operation_ids"] == [FIRST, SECOND]
    assert result["change_count"] == 1
    assert (result["left_out"], result["in_other_folders"]) == (1, 0)
    assert service.read == [FIRST, UNFINISHED, SECOND]
    assert refresh.batches == []


def test_refresh_preview_and_send_can_narrow_verified_changes_to_one_folder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from beatneat.application.media_server_refresh import MediaServerRefresh
    from beatneat.application.media_server_settings import (
        MediaServerConnection,
        MediaServerPathMapping,
    )
    from beatneat.config import UserSettings

    jazz = (r"M:\Music\Jazz\Blue.mp3", "modified")
    nearby = (r"M:\Music\Jazzed\Blue.mp3", "modified")
    without_mapping = (r"M:\Unknown\Track.mp3", "modified")
    config = UserSettings(
        media_server_emby=MediaServerConnection(
            enabled=True,
            url="https://emby.example.test",
            mappings=(
                MediaServerPathMapping(local_root=r"M:\Music\Jazz", server_root="/audio/jazz"),
            ),
        )
    )
    client = MediaServerRefresh(lambda: config)
    called = FakeRefresh()
    monkeypatch.setattr(client, "refresh_changes", called.refresh_changes)
    requests = {
        FIRST: (jazz, nearby),
        SECOND: (without_mapping,),
    }
    operations = MediaServerOperations(client, lambda receipt: requests[receipt])

    overall = operations.preview_receipts([FIRST, SECOND])
    assert overall["mapped_change_count"] == 1
    assert overall["items"][0]["mapped_servers"] == ["Emby"]
    assert overall["items"][1]["mapped_servers"] == []
    assert overall["targets"]["Emby"]["request_count"] == 1
    assert overall["targets"]["Emby"]["mapped_change_count"] == 1

    scoped = operations.preview_receipts([FIRST, SECOND], folder=r"m:\music\JAZZ")
    assert scoped["operation_ids"] == [FIRST]
    assert scoped["change_count"] == 1
    assert scoped["folder_count"] == 1
    assert scoped["targets"]["Emby"]["last_reply"] is None
    # SECOND changed a file, but none in this folder: it isn't one that can't be read.
    assert (scoped["left_out"], scoped["in_other_folders"]) == (1, 1)
    assert (overall["left_out"], overall["in_other_folders"]) == (0, 0)
    assert called.batches == []

    operations.refresh_receipts(scoped["operation_ids"], folder=r"m:\music\JAZZ")
    assert called.batches == [(jazz,)]
    for invalid in (r"M:\Music\Jazz\..\Jazzed", r"Jazz", r"\\?\M:\Music"):
        with pytest.raises(ValueError, match="safe absolute folder"):
            operations.refresh_receipts([FIRST], folder=invalid)
    assert called.batches == [(jazz,)]


def test_confirmed_rename_and_undo_notify_only_the_verified_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-media-server-rename")
    backup = tmp_path / "known-recovery"
    backup.mkdir()
    refresh = FakeRefresh()
    monkeypatch.setattr(
        "beatneat.automation.media_server_operations.MediaServerRefresh",
        lambda _settings, **_options: refresh,
    )
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings(
            {
                "path_update_mode": "standardized",
                "naming_template": "{artist}/{title}.mp3",
                "backup_directory": str(backup),
            }
        )
        args = {"paths": [str(seeded.source_path)]}
        preview = service.invoke("library.rename.preview", args)
        target = preview["changes"][0]["target"]
        assert refresh.batches == []
        with pytest.raises(FilenameRenameError):
            service.invoke("library.rename.execute", {**args, "confirmation_id": "invalid"})
        assert refresh.batches == []

        applied = service.invoke(
            "library.rename.execute", {**args, "confirmation_id": preview["confirmation_id"]}
        )
        assert applied["media_server_refresh"]["servers"]["emby"]["status"] == "accepted"
        assert refresh.batches == [
            ((str(seeded.source_path), "deleted"), (target, "created")),
        ]
        undone = service.invoke("library.rename.undo", {"operation_id": applied["operation_id"]})
        assert undone["media_server_refresh"]["change_count"] == 2
        assert refresh.batches[-1] == (
            (target, "deleted"),
            (str(seeded.source_path), "created"),
        )

        repeated = service.invoke(
            "media_servers.refresh", {"operation_ids": [undone["operation_id"]]}
        )
        assert repeated["change_count"] == 2
        assert refresh.batches[-1] == refresh.batches[-2]
        assert service.invoke("media_servers.lidarr.check", {})["status"] == "disabled"
    finally:
        service.close()


@pytest.mark.allow_loopback
def test_folder_argument_remains_exact_across_refresh_transports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import asyncio
    import json
    from contextlib import closing

    from fastapi.testclient import TestClient
    from mcp import Client

    from beatneat.automation.api import create_api_app
    from beatneat.automation.mcp_server import create_mcp_server
    from beatneat.cli import main
    from beatneat.config import AppPaths

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-refresh-scope")
    folder = tmp_path / "Music" / "Jazz"
    selected = str(folder / "Blue.mp3"), "modified"
    outside = str(folder.with_name("Jazzed") / "Blue.mp3"), "modified"
    refresh = FakeRefresh()
    operations = MediaServerOperations(refresh, lambda _receipt: (selected, outside))
    monkeypatch.setattr(
        MediaServerOperations, "for_session", classmethod(lambda _cls, *_args: operations)
    )
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: seed.app_paths))
    payload = {"operation_ids": [FIRST], "folder": str(folder)}
    fixture_auth = "fixture-media-refresh-access"

    with closing(AutomationService.open(seed.app_paths)) as service:
        with TestClient(create_api_app(service, api_token=fixture_auth)) as client:
            headers = {"Authorization": f"Bearer {fixture_auth}"}
            for route in ("/v1/media-servers/refresh/preview", "/v1/media-servers/refresh"):
                result = client.post(route, json=payload, headers=headers)
                assert result.status_code == 200
                assert result.json()["change_count"] == 1
                invalid = client.post(route, json={**payload, "folder": "Jazz"}, headers=headers)
                assert invalid.status_code == 400
        assert refresh.batches == [(selected,)]

        async def mcp_scope() -> None:
            async with Client(create_mcp_server(service)) as mcp:
                for tool in ("media_servers_refresh_preview", "media_servers_refresh"):
                    reply = await mcp.call_tool(tool, payload)
                    assert reply.is_error is False
                    assert json.loads(getattr(reply.content[0], "text", ""))["change_count"] == 1

        asyncio.run(mcp_scope())
        assert refresh.batches == [(selected,)] * 2

    capsys.readouterr()
    for operation in ("media_servers.refresh.preview", "media_servers.refresh"):
        assert main(["automation", "call", operation, "--input", json.dumps(payload)]) == 0
        assert json.loads(capsys.readouterr().out)["change_count"] == 1
    assert refresh.batches == [(selected,)] * 3
