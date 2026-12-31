"""The optional Kodi scan is scoped to confirmed, still-current new cover receipts."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from shutil import copyfile
from types import SimpleNamespace
from typing import Any

import pytest
from tests.unit.application.test_album_cover_plan import _IMAGE, picture, saved_album
from tests.unit.application.test_v0743_folder_art import inventory
from tests.unit.automation.test_v0861_repair_on_apply import _candidate

from beatneat.application.kodi_follow_up import KodiSettings, ScanTiming
from beatneat.application.saved_covers import save_approved_cover
from beatneat.automation.runs import RUN_SPECS
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.providers.artwork import validate_artwork_bytes
from beatneat.providers.media_server_kodi import KodiClient

PREFIX = "media_servers.kodi.album_covers."
PREVIEW = PREFIX + "scan.preview"
SCAN = PREFIX + "scan"
REMOTE = "smb://player.invalid/Music"


@dataclass
class Albums:
    service: AutomationService
    device: str
    track: Path
    connections: list[str] = field(default_factory=list)
    scans: list[str] = field(default_factory=list)
    changes: bool = True
    busy: bool = False

    def connect(self, view: KodiSettings) -> tuple[Albums, SimpleNamespace]:
        self.connections.append(view.label)
        return self, SimpleNamespace(changes=self.changes, state="untested", document=dict)

    def scan(self, folder: str, support: SimpleNamespace) -> None:
        assert not self.busy and support.changes
        self.scans.append(folder)

    def is_scanning(self) -> bool:
        return self.busy

    def song_by_path(self, path: str, separator: str) -> None:
        return None

    def textures(self, url: str) -> list[object]:
        return []

    def save(self, track: Path | None = None, *, replace: bool = False) -> str:
        preview = self.service.invoke(
            PREFIX + "preview",
            {"device": self.device, "path": str(track or self.track), "replace_existing": replace},
        )
        result = self.service.invoke(
            PREFIX + "execute", {"confirmation_id": preview["confirmation_id"]}
        )
        return result["operation_id"]

    def preview(self, *receipts: str) -> dict[str, Any]:
        return self.service.invoke(
            PREVIEW, {"device": self.device, "operation_ids": list(receipts)}
        )

    def send(self, preview: dict[str, Any]) -> dict[str, Any]:
        return self.service.invoke(SCAN, {"confirmation_id": preview["confirmation_id"]})


@pytest.fixture
def albums(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Albums]:
    def unexpected(*_args: Any, **_kwargs: Any) -> None:
        pytest.fail("This test uses only an in-memory Kodi recorder.")

    monkeypatch.setattr(KodiClient, "call", unexpected)
    service, track, device, _ = saved_album(tmp_path)
    with closing(service):
        connection = service._settings().media_server_kodi[0].model_dump(mode="json")
        connection.update(url="http://kodi.invalid:8080", username="synthetic")
        service.update_settings({"media_server_kodi": [connection]})
        world = Albums(service, device, track)
        follow = service._kodi().follow_up
        monkeypatch.setattr(follow, "connect", world.connect)
        monkeypatch.setattr(follow, "timing", ScanTiming(idle=0, start=0))
        yield world


@pytest.mark.parametrize("observed", [False, True])
def test_scan_distinguishes_idle_from_a_confirmed_finish(
    albums: Albums, monkeypatch: pytest.MonkeyPatch, observed: bool
) -> None:
    states = iter([False, True, False] if observed else [False, False])
    monkeypatch.setattr(Albums, "is_scanning", lambda self: next(states))
    steps = []
    controls = SimpleNamespace(
        hooks=lambda _: {"progress": lambda done, total, text: steps.append((done, total, text))}
    )
    preview = albums.preview(albums.save())
    result = albums.service.invoke(
        SCAN, {"confirmation_id": preview["confirmation_id"]}, controls=controls
    )
    assert (0, 1, "Waiting for Kodi to scan the folders") in steps
    assert ((0, 1, "Kodi is scanning a folder") in steps) is observed
    assert result["scan_status"] == ("finished" if observed else "requested")
    assert len(albums.scans) == 1


@pytest.mark.parametrize("pause", [False, True])
def test_scan_all_saved_folders_only_once_after_separate_confirmation(
    albums: Albums, monkeypatch: pytest.MonkeyPatch, pause: bool
) -> None:
    from beatneat.application import kodi_album_scan

    if pause:
        # Cross a journal batch boundary with only two synthetic albums.
        monkeypatch.setattr(kodi_album_scan, "CHANGES_PER_FOLLOW_UP", 1)
    service = albums.service
    second = albums.track.parent / "B" / "Two.mp3"
    second.parent.mkdir()
    copyfile(albums.track, second)
    service.scan(selected_files=[second])
    candidate = _candidate(service, second, "Two")
    payload = validate_artwork_bytes(
        url=_IMAGE.image_url, data=picture(), content_type="image/jpeg"
    )
    with service.session_factory.begin() as session:
        save_approved_cover(
            session, path=second, candidate_id=candidate, image=_IMAGE, payload=payload
        )
    receipts = [albums.save(), albums.save(second)]
    preview = albums.preview(*receipts)
    assert preview["folders"] == [str(albums.track.parent), str(second.parent)]
    assert preview["operation_ids"] == receipts
    assert preview["device"] == albums.device and preview["expires_at"]
    assert not albums.connections
    follow = service._kodi().follow_up
    assert not follow.waiting()["items"]
    assert not follow.has_confirmation(preview["confirmation_id"])
    if pause:
        progress = []
        controls = SimpleNamespace(
            hooks=lambda _kind: {
                "is_cancelled": lambda: len(albums.scans) == 1,
                "progress": lambda done, total, text: progress.append((done, total)),
            }
        )
        stopped = service.invoke(
            SCAN, {"confirmation_id": preview["confirmation_id"]}, controls=controls
        )
        assert stopped["status"] == "stopped" and progress[-1] == (1, 2)
        assert albums.scans == [REMOTE]
        albums.connections.clear()
    result = albums.send(preview)
    assert result["status"] == "completed" and result["done_count"] == 2
    assert "undo" not in result
    assert albums.connections == [albums.device]
    assert albums.scans == [REMOTE, REMOTE + "/B"]
    with pytest.raises(ValueError):
        albums.send(preview)
    assert len(albums.scans) == 2


@pytest.mark.parametrize("rename", [None, "before_preview", "after_preview"])
def test_scan_checks_ignored_cover_names(albums: Albums, rename: str | None) -> None:
    """The receipt binds the ignored names, including after the plan is deserialized."""
    ignored = albums.track.with_name("COVER.JPG")
    ignored.write_bytes(picture("blue"))
    receipt = albums.save()
    if rename == "before_preview":
        ignored = ignored.rename(ignored.with_name("front.jpg"))
        with pytest.raises(ValueError):
            albums.preview(receipt)
    else:
        preview = albums.preview(receipt)
        assert not albums.connections
        if rename == "after_preview":
            ignored = ignored.rename(ignored.with_name("front.jpg"))
            with pytest.raises(ValueError):
                albums.send(preview)
        else:
            assert albums.send(preview)["status"] == "completed"
    assert albums.connections == ([albums.device] if rename is None else [])
    assert albums.scans == ([REMOTE] if rename is None else [])
    assert ignored.read_bytes() == picture("blue")
    assert albums.track.with_name("folder.jpg").read_bytes() == picture()


@pytest.mark.parametrize("fault", ["changed", "undone", "device", "mapping", "expired"])
def test_scan_refuses_stale_receipts_before_connecting(
    albums: Albums, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    service = albums.service
    receipt = albums.save()
    preview = albums.preview(receipt)
    if fault == "changed":
        albums.track.with_name("folder.jpg").write_bytes(picture("red"))
    elif fault == "undone":
        result = service.invoke(PREFIX + "undo", {"operation_id": receipt})
        assert "refresh" in result["message"].lower() and "scan" in result["message"].lower()
    elif fault == "expired":
        later = datetime.now(UTC) + timedelta(days=1)
        monkeypatch.setattr(service._kodi().follow_up, "_clock", lambda: later)
    else:
        connection = service._settings().media_server_kodi[0].model_dump(mode="json")
        if fault == "device":
            connection.update(url="http://other.invalid:8080")
        else:
            connection["mappings"][0]["server_root"] = "smb://other.invalid/Music"
        service.update_settings({"media_server_kodi": [connection]})
    with pytest.raises(ValueError):
        albums.send(preview)
    assert not albums.connections and not albums.scans


def test_scan_rejects_wrong_device_duplicates_paths_and_wrong_confirmation(albums: Albums) -> None:
    service = albums.service
    receipt = albums.save()
    for invalid in ([], [receipt, receipt], [str(albums.track.parent)], [None], receipt):
        with pytest.raises(ValueError):
            service.invoke(PREVIEW, {"device": albums.device, "operation_ids": invalid})
    with pytest.raises(ValueError):
        service.invoke(PREVIEW, {"device": "Other", "operation_ids": [receipt]})
    with pytest.raises(ValueError):
        service.invoke(SCAN, {"confirmation_id": receipt})
    assert not albums.connections


def test_replacement_explains_refresh_and_cannot_authorise_a_new_cover_scan(albums: Albums) -> None:
    albums.track.with_name("folder.jpg").write_bytes(picture("blue"))
    service = albums.service
    receipt = albums.save(replace=True)
    with pytest.raises(ValueError, match="refresh"):
        albums.preview(receipt)
    undo = service.invoke(PREFIX + "undo", {"operation_id": receipt})
    assert "refresh" in undo["message"].lower()
    assert not albums.connections


def test_busy_or_unverified_kodi_leaves_the_file_in_place(albums: Albums) -> None:
    preview = albums.preview(albums.save())
    albums.changes = False
    assert albums.send(preview)["status"] == "waiting"
    albums.changes = albums.busy = True
    assert albums.send(preview)["status"] == "stopped"
    assert not albums.scans and albums.track.with_name("folder.jpg").read_bytes() == picture()
    albums.busy = False
    assert albums.send(preview)["status"] == "completed"
    assert albums.scans == [REMOTE]


@pytest.mark.parametrize("earlier_available", [False, True])
def test_scan_never_redirects_to_an_earlier_device_or_bypasses_a_shared_library(
    albums: Albums, monkeypatch: pytest.MonkeyPatch, earlier_available: bool
) -> None:
    service = albums.service
    connection = service._settings().media_server_kodi[0].model_dump(mode="json")
    first = {**connection, "name": "First", "url": "http://first.invalid:8080"}
    service.update_settings({"media_server_kodi": [first, connection]})
    follow = service._kodi().follow_up

    def sharing(devices: list[KodiSettings]) -> dict[str, KodiSettings | None]:
        assert [view.label for view in devices] == ["First", albums.device]
        return {devices[1].scope: devices[0]} if earlier_available else {}

    monkeypatch.setattr(follow, "shared_library", sharing)
    preview = albums.preview(albums.save())
    result = albums.send(preview)
    assert result["status"] == ("refused" if earlier_available else "waiting")
    assert not albums.connections and not albums.scans


def test_cover_follow_up_distinguishes_replacements_and_new_art() -> None:
    from beatneat.application.kodi_follow_up import summarize
    from beatneat.ui.kodi_settings import line_text

    row = {"action": "cover", "file": "Cover.jpg", "textures": [{}]}
    for words in (line_text(row)[3], summarize([row])["headline"]):
        assert "replac" in words.lower() and "scan" in words.lower() and "new" in words.lower()


def test_no_cached_picture_explains_how_to_make_a_new_picture_appear(albums: Albums) -> None:
    albums.save()
    result = albums.service.invoke(
        "media_servers.kodi.covers.preview",
        {"device": albums.device, "folder": str(albums.track.parent)},
    )
    assert result["status"] == "nothing_cached"
    assert "scan" in result["message"].lower() and "new" in result["message"].lower()
    assert "replac" in result["message"].lower()
    assert not albums.scans


def test_two_albums_explain_why_no_single_picture_can_be_saved(albums: Albums) -> None:
    other = albums.track.with_name("Other.mp3")
    copyfile(albums.track, other)
    inventory(albums.service.session_factory, other, album="Another Album", cover=False)
    item = albums.service.invoke(PREFIX + "check", {"device": albums.device})["items"][0]
    assert item["state"] == "held"
    assert "two albums" in item["reason"] and "one picture" in item["reason"].lower()
    assert not albums.connections and not other.with_name("folder.jpg").exists()


def test_only_the_separately_confirmed_scan_uses_the_network() -> None:
    catalog = {item.name: item for item in _CAPABILITIES}
    assert not catalog[PREVIEW].uses_network
    assert catalog[SCAN].uses_network and catalog[SCAN].confirmation == "preview_id"
    for operation in (PREVIEW, SCAN):
        assert catalog[operation].mutates_database and not catalog[operation].mutates_media
    assert RUN_SPECS[SCAN].stop == "between_items" and RUN_SPECS[SCAN].resume_after_stop


@pytest.mark.allow_loopback
def test_http_preview_and_typed_mcp_scan_share_one_confirmation(albums: Albums) -> None:
    import asyncio

    from fastapi.testclient import TestClient
    from mcp import Client

    from beatneat.automation.api import create_api_app
    from beatneat.automation.mcp_server import create_mcp_server

    route = "/v1/media-servers/kodi/album-covers/scan"
    tool = "media_servers_kodi_album_covers_scan"
    service = albums.service
    choice = {"device": albums.device, "operation_ids": [albums.save()]}

    async def exercise(confirmation_id: str) -> None:
        async with Client(create_mcp_server(service)) as client:
            result = await client.call_tool(tool, {"confirmation_id": confirmation_id})
            assert not result.is_error
            assert result.structured_content["status"] == "completed"
            other = await client.call_tool(tool + "_preview", choice)
            assert not other.is_error
            assert other.structured_content["folders"] == [str(albums.track.parent)]

    with TestClient(create_api_app(service, api_token="synthetic")) as client:
        assert client.post(route + "/preview", json=choice).status_code in (401, 403)
        client.headers["Authorization"] = "Bearer synthetic"
        for extra in ({"folder": str(albums.track.parent)}, {"operation_ids": []}):
            assert client.post(route + "/preview", json=choice | extra).status_code == 422
        preview = client.post(route + "/preview", json=choice)
        assert preview.status_code == 200
        confirmation = preview.json()["confirmation_id"]
        assert not albums.connections
        asyncio.run(exercise(confirmation))
        assert client.post(route, json={"confirmation_id": confirmation}).status_code == 400
    assert albums.scans == [REMOTE]


def test_cli_reopens_a_scan_preview_with_the_same_folders(
    albums: Albums, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import json

    from beatneat.application.kodi_follow_up import KodiFollowUp
    from beatneat.cli import main
    from beatneat.config import AppPaths

    service = albums.service
    choice = {"device": albums.device, "operation_ids": [albums.save()]}
    paths = service.paths
    service.close()
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    monkeypatch.setattr(KodiFollowUp, "connect", staticmethod(albums.connect))
    monkeypatch.setattr(KodiFollowUp, "wait_for_job", lambda *_args, **_kwargs: None)

    def call(operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        code = main(["automation", "call", operation, "--input", json.dumps(arguments)])
        captured = capsys.readouterr()
        assert code == 0, captured.err
        return json.loads(captured.out)

    preview = call(PREVIEW, choice)
    assert preview["folders"] == [str(albums.track.parent)] and not albums.connections
    assert call(SCAN, {"confirmation_id": preview["confirmation_id"]})["status"] == "completed"
    assert albums.scans == [REMOTE]
